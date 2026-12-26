"""Menu data: read a shop's catalog (as rows or prompt text) and import/update items."""
from business.db import S, conn
from business.order_items import normalize_name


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
