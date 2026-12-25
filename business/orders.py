"""
Business logic, independent of the voice layer (Postgres version).
Pipecat's submit_order tool calls save_order(); database setup, shop lookup,
menu items and owner SMS live here too.

Set DATABASE_URL in .env, e.g. postgresql://user:password@host:5432/dbname
"""
import asyncio
import difflib
import logging
import os
import traceback
from contextlib import asynccontextmanager
import httpx

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from twilio.rest import Client as TwilioClient

load_dotenv()
log = logging.getLogger("orderbot")

DATABASE_URL = os.environ["DATABASE_URL"]
# The tables live in this Postgres schema, not "public". Every query below qualifies its
# tables with it, because Neon's pooler won't accept a search_path connection option.
DB_SCHEMA = os.getenv("DB_SCHEMA", "FrontDesk")
S = f'"{DB_SCHEMA}"'                     # quoted, because the name is mixed-case
DB_CONNECT_TIMEOUT = int(os.getenv("DB_CONNECT_TIMEOUT", "10"))   # seconds to open a new DB connection
DB_ACQUIRE_TIMEOUT = float(os.getenv("DB_ACQUIRE_TIMEOUT", "3"))  # seconds to wait for a free pooled connection
DB_ACQUIRE_ATTEMPTS = int(os.getenv("DB_ACQUIRE_ATTEMPTS", "3"))  # tries before giving up
SMS_FROM = os.environ["TWILIO_SMS_FROM"]
# Accept either naming scheme for the Twilio credentials
TWILIO_SID = os.getenv("TWILIO_ACCOUNT_SID") or os.environ["TWILIO_SID"]
TWILIO_TOKEN = os.getenv("TWILIO_AUTH_TOKEN") or os.environ["TWILIO_TOKEN"]
twilio = TwilioClient(TWILIO_SID, TWILIO_TOKEN)

SAMPLE_MENU = """\
Chicken Biryani - $14
Veg Biryani - $12
Butter Chicken - $15
Paneer Tikka Masala - $13
Garlic Naan - $3
Mango Lassi - $4
"""

SCHEMA = [
    f'CREATE SCHEMA IF NOT EXISTS {S}',
    f"""CREATE TABLE IF NOT EXISTS {S}.shops (
        id SERIAL PRIMARY KEY,
        name TEXT NOT NULL,
        type TEXT NOT NULL DEFAULT 'restaurant',   -- restaurant, grocery, salon, ...
        ethnicity TEXT NOT NULL DEFAULT 'indian',  -- picks STT / TTS defaults (shop_config.py)
        inbound_number TEXT UNIQUE NOT NULL,   -- Twilio number calls are forwarded to
        menu TEXT,                             -- old plain-text menu (fallback)
        speech_hints TEXT[] NOT NULL DEFAULT '{{}}',  -- Deepgram keyterms (menu words, names)
        stt_language TEXT,                     -- optional overrides of the ethnicity defaults
        tts_language TEXT,
        tts_voice_id TEXT
    )""",
    f"""CREATE TABLE IF NOT EXISTS {S}.shop_prompts (
        id SERIAL PRIMARY KEY,
        shop_id INTEGER NOT NULL REFERENCES {S}.shops(id),
        kind TEXT NOT NULL DEFAULT 'system',   -- 'system' or 'greeting'
        content TEXT NOT NULL,
        active BOOLEAN NOT NULL DEFAULT FALSE, -- one active row per shop + kind
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    f"""CREATE UNIQUE INDEX IF NOT EXISTS one_active_prompt_per_shop_kind
       ON {S}.shop_prompts (shop_id, kind) WHERE active""",
    f"""CREATE TABLE IF NOT EXISTS {S}.orders (
        id SERIAL PRIMARY KEY,
        call_id TEXT UNIQUE,                   -- prevents duplicate orders
        shop_id INTEGER NOT NULL REFERENCES {S}.shops(id),
        customer_phone TEXT,
        customer_name TEXT,
        order_type TEXT,
        items_json JSONB NOT NULL,
        notes TEXT,
        sms_sent BOOLEAN NOT NULL DEFAULT FALSE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    f"""CREATE TABLE IF NOT EXISTS {S}.catalog_items (
        id SERIAL PRIMARY KEY,
        shop_id INTEGER NOT NULL REFERENCES {S}.shops(id),
        category TEXT NOT NULL DEFAULT '',
        name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        price_cents INTEGER NOT NULL,
        available BOOLEAN NOT NULL DEFAULT TRUE,   -- FALSE = sold out / hidden from the bot
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (shop_id, category, name)
    )""",
    f"""CREATE TABLE IF NOT EXISTS {S}.shop_communications (
        id SERIAL PRIMARY KEY,
        shop_id INTEGER NOT NULL REFERENCES {S}.shops(id),
        channel TEXT NOT NULL,                 -- 'telegram', 'sms', ...
        address TEXT NOT NULL,                 -- telegram chat id, phone number, email, ...
        active BOOLEAN NOT NULL DEFAULT TRUE,  -- FALSE = keep the row but don't send
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (shop_id, channel, address)
    )""",
    f"""CREATE TABLE IF NOT EXISTS {S}.calls (
        id SERIAL PRIMARY KEY,
        call_sid TEXT UNIQUE NOT NULL,         -- Twilio call id (same value as orders.call_id)
        shop_id INTEGER REFERENCES {S}.shops(id),   -- NULL for an unknown number
        inbound_number TEXT,
        customer_phone TEXT,
        started_at TIMESTAMPTZ NOT NULL,
        ended_at TIMESTAMPTZ NOT NULL,
        duration_secs NUMERIC(8,1) NOT NULL,
        outcome TEXT NOT NULL,                 -- ordered, refused, hung_up, no_speech, idle, timeout, unknown_number, error
        last_stage TEXT NOT NULL,              -- connecting, greeting, collecting, confirming, ordered
        caller_spoke BOOLEAN NOT NULL DEFAULT FALSE,
        order_attempts INTEGER NOT NULL DEFAULT 0,
        refused_reason TEXT,
        error TEXT
    )""",
    f"""CREATE INDEX IF NOT EXISTS calls_shop_started
       ON {S}.calls (shop_id, started_at DESC)""",
]

def adb():
    """One-off async connection: `async with await adb() as c:`. Used only by init_db,
    which runs in its own short-lived event loop (a pool can't be shared across loops)."""
    return psycopg.AsyncConnection.connect(
        DATABASE_URL, row_factory=dict_row, connect_timeout=DB_CONNECT_TIMEOUT
    )


# ---------- connection pool ----------
# Opened lazily on first use, inside whichever event loop is running (the bot's, the admin
# script's, or a test's). A pool belongs to one loop, so if the loop changes (e.g. each
# IsolatedAsyncioTestCase test gets a new one) a fresh pool is created.
_pool: AsyncConnectionPool | None = None
_pool_loop: asyncio.AbstractEventLoop | None = None


async def get_pool() -> AsyncConnectionPool:
    global _pool, _pool_loop
    loop = asyncio.get_running_loop()
    if _pool is None or _pool_loop is not loop:
        _pool = AsyncConnectionPool(
            DATABASE_URL,
            kwargs={"row_factory": dict_row, "connect_timeout": DB_CONNECT_TIMEOUT},
            min_size=1,
            max_size=int(os.getenv("DB_POOL_MAX", "5")),
            timeout=10,                              # max wait for a free connection
            max_idle=300,                            # close extra idle connections after 5 min
            check=AsyncConnectionPool.check_connection,  # replace connections the server dropped
            open=False,
        )
        _pool_loop = loop
    await _pool.open()                               # no-op if already open
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


@asynccontextmanager
async def conn():
    """`async with conn() as c:` borrows a pooled connection (dict rows). It commits on a
    normal exit, rolls back on an exception, and returns the connection to the pool.

    Only *getting* the connection is retried (a few short attempts), which is always safe,
    even for writes, because nothing has run yet. The caller's block runs exactly once."""
    pool = await get_pool()
    for attempt in range(1, DB_ACQUIRE_ATTEMPTS + 1):
        cm = pool.connection(timeout=DB_ACQUIRE_TIMEOUT)
        try:
            c = await cm.__aenter__()
            break
        except psycopg.OperationalError as e:       # includes PoolTimeout
            if attempt == DB_ACQUIRE_ATTEMPTS:
                log.error("No DB connection after %d attempts: %r", attempt, e)
                raise
            log.warning("No DB connection (attempt %d/%d): %r; retrying",
                        attempt, DB_ACQUIRE_ATTEMPTS, e)
            await asyncio.sleep(0.5 * attempt)
    try:
        yield c
    except BaseException as e:
        await cm.__aexit__(type(e), e, e.__traceback__)   # rolls back, returns it to the pool
        raise
    else:
        await cm.__aexit__(None, None, None)              # commits, returns it to the pool


async def init_db():
    async with await adb() as c:
        for stmt in SCHEMA:
            await c.execute(stmt)
        num = os.getenv("SEED_INBOUND_NUMBER")
        if num:  # seed one test shop from env
            await c.execute(
                f"""INSERT INTO {S}.shops (name, type, ethnicity, inbound_number, menu)
                   VALUES (%s, 'restaurant', %s, %s, %s) ON CONFLICT (inbound_number) DO NOTHING""",
                (os.getenv("SEED_NAME", "Test Restaurant"), os.getenv("SEED_ETHNICITY", "indian"),
                 num, SAMPLE_MENU),
            )
            owner = os.getenv("SEED_OWNER_PHONE")
            if owner:  # SMS contact for the seeded shop
                await c.execute(
                    f"""INSERT INTO {S}.shop_communications (shop_id, channel, address)
                       SELECT id, 'sms', %s FROM {S}.shops WHERE inbound_number = %s
                       ON CONFLICT (shop_id, channel, address) DO NOTHING""",
                    (owner, num),
                )


# init_db() is no longer run on import (the tables already exist). To create the schema
# or seed a test shop on a fresh database, run it once by hand:
#     python -c "import asyncio; from business.orders import init_db; asyncio.run(init_db())"

# ---------- reads ----------
async def get_shop(inbound_number: str):
    async with conn() as c:
        cursor = await c.execute(
            f"SELECT * FROM {S}.shops WHERE inbound_number = %s", (inbound_number,)
        )
        return await cursor.fetchone()


async def get_shop_communications(shop_id: int):
    """The active ways to reach a shop's owner: rows with `channel` and `address`."""
    async with conn() as c:
        cursor = await c.execute(
            f"SELECT channel, address FROM {S}.shop_communications "
            "WHERE shop_id = %s AND active ORDER BY id",
            (shop_id,),
        )
        return await cursor.fetchall()


async def get_active_prompt(shop_id: int, kind: str = "system"):
    """The active prompt text for a shop, or None (caller then uses the built-in default)."""
    async with conn() as c:
        cursor = await c.execute(
            f"SELECT content FROM {S}.shop_prompts WHERE shop_id = %s AND kind = %s AND active",
            (shop_id, kind),
        )
        row = await cursor.fetchone()
    return row["content"] if row else None


async def set_active_prompt(shop_id: int, content: str, kind: str = "system") -> int:
    """Save a new prompt version and make it the active one (old versions are kept)."""
    async with conn() as c:
        await c.execute(
            f"UPDATE {S}.shop_prompts SET active = FALSE WHERE shop_id = %s AND kind = %s AND active",
            (shop_id, kind),
        )
        cursor = await c.execute(
            f"""INSERT INTO {S}.shop_prompts (shop_id, kind, content, active)
               VALUES (%s, %s, %s, TRUE) RETURNING id""",
            (shop_id, kind, content),
        )
        row = await cursor.fetchone()
        await c.commit()
    return row["id"]


async def get_menu_rows(shop_id: int):
    async with conn() as c:
        cursor = await c.execute(
            f"SELECT * FROM {S}.catalog_items WHERE shop_id = %s ORDER BY id", (shop_id,)
        )
        return await cursor.fetchall()


def _format_menu(rows, name_key: str = "name"):
    """Available rows -> (menu text for the AI prompt, set of normalized item names).
    name_key is the column holding the item name ('name', or 'menu_item_name' in the
    shop+menu join)."""
    groups = {}
    for r in rows:
        if r["available"]:
            groups.setdefault(r["category"] or "Menu", []).append(r)
    lines = []
    names = set()
    for cat, group in groups.items():
        lines.append(f"{cat}:")
        for r in group:
            names.add(normalize_name(r[name_key]))
            line = f"- {r[name_key]} - ${r['price_cents'] / 100:.2f}"
            if r["description"]:
                line += f" ({r['description'][:100]})"
            lines.append(line)
        lines.append("")
    return "\n".join(lines).strip(), names


async def get_menu_text(shop_id: int) -> str:
    """Available items as plain text for the AI prompt ('' if the shop has none)."""
    text, _ = _format_menu(await get_menu_rows(shop_id))
    return text


async def get_shop_with_menu_rows(inbound_number: str):
    async with conn() as c:
        cursor = await c.execute(
            f'''SELECT s.id, s.name, s.type, s.ethnicity, s.menu, s.speech_hints,
                      s.stt_language, s.tts_language, s.tts_voice_id,
                      m.available, m.category, m.name as "menu_item_name",
                      m.price_cents, m.description
               FROM {S}.shops as s
               INNER JOIN {S}.catalog_items as m ON s.id = m.shop_id
               WHERE s.inbound_number = %s''', (inbound_number,)
        )
        return await cursor.fetchall()

async def get_shop_with_menu_text(inbound_number: str):
    shop_with_menu_texts = await get_shop_with_menu_rows(inbound_number)

    # Cleaned up Python conditional expression
    if not shop_with_menu_texts:
        return None, "", set()   # no such shop: the bot apologizes and hangs up

    # Fixed item access: changed dot notation (.id) to standard dictionary keys
    first_row = shop_with_menu_texts[0]
    restaurant = {
        k: first_row[k]
        for k in ("id", "name", "type", "ethnicity", "menu", "speech_hints",
                  "stt_language", "tts_language", "tts_voice_id")
    }

    menu_text, catalog_names = _format_menu(shop_with_menu_texts, "menu_item_name")
    return restaurant, menu_text, catalog_names


get_restaurant_with_menu_text = get_shop_with_menu_text   # old name, kept for compatibility


# ---------- menu writes ----------
async def save_menu_items(shop_id: int, items: list, deactivate_missing: bool = False) -> dict:
    """
    Upsert items: {category, name, description, price_cents, available(optional)}.
    Existing rows keep their 'available' flag unless the item sets it explicitly.
    deactivate_missing=True hides items that are not in this import (instead of deleting).
    """
    added = updated = hidden = 0
    seen = set()
    async with conn() as c:
        for it in items:
            key = (it.get("category") or "", it["name"])
            seen.add(key)
            cursor = await c.execute(
                f"""INSERT INTO {S}.catalog_items
                   (shop_id, category, name, description, price_cents, available)
                   VALUES (%(rid)s, %(cat)s, %(name)s, %(desc)s, %(price)s,
                           COALESCE(%(avail)s::boolean, TRUE))
                   ON CONFLICT (shop_id, category, name) DO UPDATE SET
                     description = EXCLUDED.description,
                     price_cents = EXCLUDED.price_cents,
                     available   = COALESCE(%(avail)s::boolean, catalog_items.available),
                     updated_at  = now()
                   RETURNING (xmax = 0) AS inserted""",
                {"rid": shop_id, "cat": key[0], "name": key[1],
                 "desc": it.get("description") or "", "price": int(it["price_cents"]),
                 "avail": it.get("available")},
            )
            row = await cursor.fetchone()
            if row["inserted"]:
                added += 1
            else:
                updated += 1
        if deactivate_missing:
            cats = [k[0] for k in seen]
            names = [k[1] for k in seen]
            cursor = await c.execute(
                f"""UPDATE {S}.catalog_items SET available = FALSE
                   WHERE shop_id = %s AND available
                     AND (category, name) NOT IN (SELECT * FROM unnest(%s::text[], %s::text[]))""",
                (shop_id, cats, names),
            )
            hidden = cursor.rowcount
    return {"added": added, "updated": updated, "hidden": hidden}


# ---------- orders ----------
def normalize_name(name) -> str:
    """Lowercase, trim and collapse spaces so 'Chicken  Biryani ' matches 'chicken biryani'."""
    return " ".join(str(name or "").lower().split())


def is_on_menu(name, catalog_names, cutoff: float = 0.85) -> bool:
    """True if the item name matches a menu item, allowing small spelling differences."""
    n = normalize_name(name)
    return n in catalog_names or bool(difflib.get_close_matches(n, catalog_names, n=1, cutoff=cutoff))


def find_unmatched_items(items, catalog_names) -> list:
    """Names of submitted items that don't match the menu ([] if there is no menu to check)."""
    if not catalog_names:
        return []
    return [it.get("name", "?") for it in items if not is_on_menu(it.get("name"), catalog_names)]


def _quantity(value):
    """The quantity as a number > 0 (fractions allowed, e.g. 0.5), or None if unusable."""
    if isinstance(value, bool):
        return None
    try:
        q = float(value)
    except (TypeError, ValueError):
        return None
    return q if q > 0 and q != float("inf") else None   # also rejects NaN (NaN > 0 is False)


def find_bad_quantities(items) -> list:
    """Names of items whose quantity is missing, not a number, or not above 0."""
    return [it.get("name", "?") for it in items if _quantity(it.get("quantity")) is None]


def _show_quantity(value) -> str:
    """'2' for 2 or 2.0, '1.5' for 1.5."""
    q = _quantity(value)
    return str(value) if q is None else f"{q:g}"


def format_message(restaurant_name, customer_name, phone, order_type, items, notes, unmatched=()):
    lines = [f"New order for {restaurant_name}"]
    lines.append(f"Customer: {customer_name or 'Unknown'} ({phone or 'no number'})")
    lines.append(f"Type: {order_type or 'not specified'}")
    if unmatched:
        lines.append("CHECK: some items did not match your menu (marked below).")
    for it in items:
        extra = f" ({it['notes']})" if it.get("notes") else ""
        flag = " [NOT ON YOUR MENU]" if it.get("name", "?") in unmatched else ""
        lines.append(f"- {_show_quantity(it.get('quantity', 1))} x {it.get('name', '?')}{extra}{flag}")
    if notes:
        lines.append(f"Notes: {notes}")
    return "\n".join(lines)


async def _insert_order(inbound_number, customer_number, call_id, args, shop=None):
    """Database part of save_order. Returns (status, restaurant, order_id).
    `shop` is the shop row already loaded at call start; it saves a second lookup."""
    rest = shop or await get_shop(inbound_number)
    if not rest:
        return "no_restaurant", None, None
    try:
        async with conn() as c:
            cursor = await c.execute(
                f"""INSERT INTO {S}.orders
                   (call_id, shop_id, customer_phone, customer_name,
                    order_type, items_json, notes)
                   VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (call_id, rest["id"], customer_number, args.get("customer_name"),
                 args.get("order_type"), Jsonb(args.get("items") or []),
                 args.get("special_instructions")),
            )
            row = await cursor.fetchone()
    except psycopg.errors.UniqueViolation:
        return "duplicate", rest, None
    return "ok", rest, row["id"]


async def _mark_sms_sent(order_id):
    async with conn() as c:
        await c.execute(f"UPDATE {S}.orders SET sms_sent = TRUE WHERE id = %s", (order_id,))

# Store your BotFather token in an environment variable or paste it here for testing
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]

# The token is part of Telegram's request URL, and httpx puts the URL in its INFO request
# lines and in HTTPStatusError messages. Keep it out of the logs two ways:
# 1) httpx/httpcore stay quiet below WARNING;
# 2) a filter on our logger masks the token in any message or traceback we log.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


class _RedactTelegramToken(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if not TELEGRAM_BOT_TOKEN:
            return True
        msg = record.getMessage()
        if TELEGRAM_BOT_TOKEN in msg:
            record.msg, record.args = msg.replace(TELEGRAM_BOT_TOKEN, "***"), ()
        if record.exc_info:
            text = "".join(traceback.format_exception(*record.exc_info))
            record.exc_text = text.replace(TELEGRAM_BOT_TOKEN, "***").rstrip("\n")
            record.exc_info = None
        return True


log.addFilter(_RedactTelegramToken())

# Keeps background tasks alive even if the caller hangs up right away
BACKGROUND_TASKS = set()


async def send_telegram_message(chat_id: str, message_text: str) -> None:
    """Sends an order alert to Telegram asynchronously."""
    url = "https://" + "api.telegram.org" + f"/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": str(chat_id),
        "text": message_text,
    }
    timeout = httpx.Timeout(10.0, connect=15.0)
    attempts = 3
    for attempt in range(1, attempts + 1):
        try:
            async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
                response = await client.post(url, json=payload)
                response.raise_for_status()
            return
        except (httpx.RequestError, httpx.HTTPStatusError) as e:
            # Retry network errors and 5xx/429; give up immediately on other 4xx.
            if isinstance(e, httpx.HTTPStatusError):
                code = e.response.status_code
                if code < 500 and code != 429:
                    raise
            if attempt == attempts:
                raise
            log.warning("Telegram send attempt %d/%d failed: %r; retrying",
                        attempt, attempts, e)
            await asyncio.sleep(1.5 * attempt)

async def send_sms_message(to: str, body: str) -> None:
    """Sends an order alert by SMS via Twilio (blocking client, so run in a thread)."""
    await asyncio.to_thread(twilio.messages.create, from_=SMS_FROM, to=to, body=body)


_ORDER_COMMUNICATION_HANDLERS = {
    "telegram": send_telegram_message,
    "sms": send_sms_message,
}

async def _notify_owner_background(channel: str, address: str, sms_text: str, order_id=None) -> None:
    """Runs in the background so the AI voice agent replies immediately.
    order_id is None for alerts that have no order row (missed-order alerts)."""
    handler = _ORDER_COMMUNICATION_HANDLERS.get(channel)
    if handler is None:
        log.warning("No handler for channel %r (order %s)", channel, order_id)
        return
    try:
        await handler(address, sms_text)
        if order_id is not None:
            await _mark_sms_sent(order_id)
        log.info("%s alert sent for order %s", channel, order_id)
    except httpx.HTTPStatusError as e:
        log.error("%s alert failed for order %s: HTTP %s: %s",
                  channel, order_id, e.response.status_code, e.response.text)
    except httpx.RequestError as e:
        # Timeouts/connection errors often have an empty str(e), so log the type too.
        log.error("%s alert network error for order %s: %r", channel, order_id, e)
    except Exception:
        log.exception("%s alert failed for order %s", channel, order_id)

async def _notify_owner(shop_id: int, message_text: str, order_id=None) -> None:
    """Background: look up the shop's channels, then alert each one in its own task."""
    try:
        communications = await get_shop_communications(shop_id)
    except Exception:
        log.exception("Could not load alert channels for order %s", order_id)  # TODO: alert yourself
        return
    targets = [c for c in communications if c["channel"] in _ORDER_COMMUNICATION_HANDLERS]
    if not targets:
        log.warning("No usable communication channel for shop %s (order %s)", shop_id, order_id)
        return
    await asyncio.gather(*(
        _notify_owner_background(c["channel"], c["address"], message_text, order_id)
        for c in targets
    ))


def notify_missed_order(shop: dict, customer_phone) -> None:
    """The caller spoke but hung up before ordering: tell the owner, in the background."""
    text = (f"Missed order attempt for {shop['name']}\n"
            f"Caller: {customer_phone or 'no number'} hung up before placing an order.")
    task = asyncio.create_task(_notify_owner(shop["id"], text))
    BACKGROUND_TASKS.add(task)
    task.add_done_callback(BACKGROUND_TASKS.discard)


async def save_order(inbound_number: str, customer_number: str, call_id: str, args: dict,
                     catalog_names=None, shop=None) -> str:
    """Save the order, then text the owner. Returns a short message for the AI.
    Database work is async so it never blocks live call audio.

    Orders with no items, or an item quantity below 1, are refused.
    catalog_names (normalized menu item names) enables the menu check: an order where no
    item matches is refused, and partly matching orders are saved with the odd items flagged
    in the owner's alert.
    shop (the row loaded at call start, needs 'id' and 'name') avoids a second DB lookup."""
    items = args.get("items") or []
    if not items:
        return "No items in the order. Ask the caller what they would like to order."
    bad_qty = find_bad_quantities(items)
    if bad_qty:
        return ("The quantity is missing or invalid for: " + ", ".join(bad_qty) +
                ". Ask the caller how many of each they want.")
    unmatched = find_unmatched_items(items, catalog_names) if catalog_names else []
    if unmatched and len(unmatched) == len(items):
        return ("None of these items are on the menu: " + ", ".join(unmatched) +
                ". Tell the caller and ask what they would like instead.")
    status, rest, order_id = await _insert_order(
        inbound_number, customer_number, call_id, args, shop
    )
    if status == "no_restaurant":
        log.error("No restaurant for number %s", inbound_number)
        return "Sorry, I could not save the order. Please call back later."
    if status == "duplicate":
        return "This order was already submitted."

    # Saved first, so an SMS failure never loses the order.
    message = format_message(rest["name"], args.get("customer_name"), customer_number,
                             args.get("order_type"), items,
                             args.get("special_instructions"), unmatched)
    # Not awaited: the alerts (and the channel lookup) must not delay the AI's reply.
    task = asyncio.create_task(_notify_owner(rest["id"], message, order_id))
    BACKGROUND_TASKS.add(task)
    task.add_done_callback(BACKGROUND_TASKS.discard)

    return "Order saved. Tell the customer the restaurant has received it."