"""Schema creation and test-shop seeding. Not run on import: the tables already exist.
To create the schema or seed a test shop on a fresh database, run it once by hand:
    python -c "import asyncio; from business.schema import init_db; asyncio.run(init_db())"
When you change a table, update SCHEMA here and the matching file under sql/.
"""
import os

from business.db import S, adb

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
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        completed_at TIMESTAMPTZ               -- NULL = still open; set when the owner completes it
    )""",
    f"""CREATE INDEX IF NOT EXISTS orders_open_by_caller
       ON {S}.orders (shop_id, customer_phone, created_at DESC)
       WHERE completed_at IS NULL""",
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
