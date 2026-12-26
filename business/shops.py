"""Shop lookups: the shop row, how to reach its owner, and its custom prompt."""
from business.db import S, conn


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
