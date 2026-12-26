"""
Order-saving logic, independent of the voice layer. Pipecat's submit_order tool calls
save_order(). The pieces it uses live in their own modules:
  db.py             connection pool and conn()
  schema.py         table definitions and init_db()
  shops.py          shop row, owner alert channels, custom prompts
  menu.py           menu rows / prompt text / import
  order_items.py    item matching, quantity checks, owner message text (pure functions)
  order_repo.py     SQL for the orders table
  notifications.py  Telegram / SMS alerts and the background dispatch

Set DATABASE_URL in .env, e.g. postgresql://user:password@host:5432/dbname
"""
import logging

from business.notifications import notify_owner_in_background, notify_customer_in_background
from business.order_items import find_bad_quantities, find_unmatched_items, format_message
from business.order_repo import _insert_order

log = logging.getLogger("orderbot")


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
    notify_owner_in_background(rest["id"], message, order_id)
    notify_customer_in_background(customer_number, "Your order (for " + rest["name"] + ") has been received. Thank you!", order_id)

    return "Order saved. Tell the customer the restaurant has received it."