"""Database access for the orders table."""
import psycopg
from psycopg.types.json import Jsonb

from business.db import S, conn
from business.shops import get_shop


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

async def _get_orders(inbound_number, customer_number):
    """The caller's most recent open (not completed) order at this shop, or None.
    Needs the caller's number: with a hidden caller ID there is nothing safe to match."""
    if not customer_number:
        return None
    async with conn() as c:
        cursor = await c.execute(
            f"""SELECT o.*, s.name AS shop_name
                FROM {S}.orders AS o
                INNER JOIN {S}.shops AS s ON o.shop_id = s.id
                WHERE s.inbound_number = %s AND o.customer_phone = %s
                  AND o.completed_at IS NULL
                ORDER BY o.created_at DESC LIMIT 1""",
            (inbound_number, customer_number),
        )
        return await cursor.fetchall()

async def _mark_sms_sent(order_id):
    async with conn() as c:
        await c.execute(f"UPDATE {S}.orders SET sms_sent = TRUE WHERE id = %s", (order_id,))
