"""Unit tests for menu matching of submitted order items (no DB, no network)."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import business.notifications as notifications
import business.order_items as order_items
import business.orders as orders

MENU = {"chicken biryani", "mango lassi", "garlic naan"}
SHOP = {"id": 7, "name": "Test Shop"}


class TestMatching(unittest.TestCase):
    def test_case_and_spacing_ignored(self):
        self.assertTrue(order_items.is_on_menu("  Chicken   BIRYANI ", MENU))

    def test_small_misspelling_accepted(self):
        self.assertTrue(order_items.is_on_menu("Chicken Biriyani", MENU))

    def test_unknown_item_rejected(self):
        self.assertFalse(order_items.is_on_menu("Sushi Roll", MENU))

    def test_find_unmatched(self):
        items = [{"name": "Mango Lassi"}, {"name": "Sushi Roll"}]
        self.assertEqual(order_items.find_unmatched_items(items, MENU), ["Sushi Roll"])

    def test_no_menu_means_no_check(self):
        self.assertEqual(order_items.find_unmatched_items([{"name": "x"}], set()), [])

    def test_sms_flags_unmatched(self):
        items = [{"name": "Mango Lassi", "quantity": 1}, {"name": "Sushi Roll", "quantity": 2}]
        text = order_items.format_message("Shop", "Ann", "+1", "pickup", items, None, ["Sushi Roll"])
        self.assertIn("CHECK:", text)
        self.assertIn("2 x Sushi Roll [NOT ON YOUR MENU]", text)
        self.assertNotIn("Mango Lassi [NOT", text)

    def test_sms_unchanged_when_all_match(self):
        text = order_items.format_message("Shop", "Ann", "+1", "pickup", [{"name": "Mango Lassi"}], None)
        self.assertNotIn("CHECK", text)


class TestSaveOrderMenuCheck(unittest.IsolatedAsyncioTestCase):
    async def _save(self, items, names=MENU):
        insert = AsyncMock(return_value=("ok", SHOP, 99))
        with patch.object(orders, "_insert_order", insert), \
             patch.object(notifications, "get_shop_communications", AsyncMock(return_value=[])):
            result = await orders.save_order("+1000", "+1555", "c1", {"items": items}, names)
            while notifications.BACKGROUND_TASKS:      # let the background alert finish while patched
                await asyncio.gather(*list(notifications.BACKGROUND_TASKS))
        return result, insert

    async def test_nothing_matches_is_refused_and_not_saved(self):
        result, insert = await self._save([{"name": "Sushi Roll", "quantity": 1}])
        insert.assert_not_awaited()
        self.assertIn("Sushi Roll", result)
        self.assertFalse(result.startswith("Order saved"))

    async def test_empty_items_refused(self):
        result, insert = await self._save([])
        insert.assert_not_awaited()
        self.assertFalse(result.startswith("Order saved"))

    async def test_bad_quantity_refused_even_without_menu(self):
        for qty in (0, -2, None, "two", float("nan"), True):
            result, insert = await self._save([{"name": "Mango Lassi", "quantity": qty}], names=None)
            insert.assert_not_awaited()
            self.assertIn("Mango Lassi", result)
            self.assertFalse(result.startswith("Order saved"))

    async def test_numeric_string_quantity_ok(self):
        result, _ = await self._save([{"name": "Mango Lassi", "quantity": "2"}])
        self.assertTrue(result.startswith("Order saved"))

    async def test_fractional_quantity_ok(self):
        for qty in (0.5, 1.5, "0.25"):
            result, _ = await self._save([{"name": "Mango Lassi", "quantity": qty}])
            self.assertTrue(result.startswith("Order saved"), qty)

    def test_sms_quantity_format(self):
        items = [{"name": "A", "quantity": 2.0}, {"name": "B", "quantity": 1.5}]
        text = order_items.format_message("Shop", "Ann", "+1", "pickup", items, None)
        self.assertIn("- 2 x A", text)
        self.assertIn("- 1.5 x B", text)

    async def test_partial_match_is_saved(self):
        result, insert = await self._save([{"name": "Mango Lassi", "quantity": 1},
                                           {"name": "Sushi Roll", "quantity": 1}])
        insert.assert_awaited_once()
        self.assertTrue(result.startswith("Order saved"))


if __name__ == "__main__":
    unittest.main()
