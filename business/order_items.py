"""Pure helpers for submitted order items: name matching, quantities and the owner message.
No database and no network."""
import difflib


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
