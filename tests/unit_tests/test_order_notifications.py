"""Unit tests for owner-notification dispatch in business.notifications / save_order (no DB, no network)."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import business.notifications as notifications
import business.orders as orders

SHOP = {"id": 7, "name": "Test Shop"}


async def _drain():
    """Wait for the background notification tasks save_order starts."""
    while notifications.BACKGROUND_TASKS:
        await asyncio.gather(*list(notifications.BACKGROUND_TASKS))


class TestSaveOrderNotifications(unittest.IsolatedAsyncioTestCase):

    async def _save(self, comms, handlers):
        with patch.object(orders, "_insert_order", AsyncMock(return_value=("ok", SHOP, 99))), \
             patch.object(notifications, "get_shop_communications", AsyncMock(return_value=comms)), \
             patch.object(notifications, "_mark_sms_sent", AsyncMock()) as mark, \
             patch.dict(notifications._ORDER_COMMUNICATION_HANDLERS, handlers, clear=True):
            result = await orders.save_order("+1000", "+1555", "call-1", {"items": [{"name": "Tea", "quantity": 1}]})
            await _drain()
        return result, mark

    async def test_sends_to_every_known_channel(self):
        tg, sms = AsyncMock(), AsyncMock()
        comms = [{"channel": "telegram", "address": "111"}, {"channel": "sms", "address": "+1222"}]
        _, mark = await self._save(comms, {"telegram": tg, "sms": sms})
        tg.assert_awaited_once()
        sms.assert_awaited_once()
        self.assertEqual(tg.await_args.args[0], "111")
        self.assertEqual(sms.await_args.args[0], "+1222")
        mark.assert_awaited_with(99)

    async def test_unknown_channel_is_skipped(self):
        tg = AsyncMock()
        comms = [{"channel": "email", "address": "a@b.c"}, {"channel": "telegram", "address": "111"}]
        await self._save(comms, {"telegram": tg})
        tg.assert_awaited_once()

    async def test_no_channels_still_saves_order(self):
        tg = AsyncMock()
        result, mark = await self._save([], {"telegram": tg})
        tg.assert_not_awaited()
        mark.assert_not_awaited()
        self.assertIn("Order saved", result)

    async def test_failed_send_does_not_mark_sent(self):
        tg = AsyncMock(side_effect=RuntimeError("boom"))
        result, mark = await self._save([{"channel": "telegram", "address": "111"}], {"telegram": tg})
        mark.assert_not_awaited()
        self.assertIn("Order saved", result)

    async def test_one_failing_channel_does_not_block_other(self):
        tg = AsyncMock(side_effect=RuntimeError("boom"))
        sms = AsyncMock()
        comms = [{"channel": "telegram", "address": "111"}, {"channel": "sms", "address": "+1222"}]
        _, mark = await self._save(comms, {"telegram": tg, "sms": sms})
        sms.assert_awaited_once()
        mark.assert_awaited_once_with(99)


class TestNotifyOwnerBackground(unittest.IsolatedAsyncioTestCase):

    async def test_unknown_channel_returns_quietly(self):
        with patch.object(notifications, "_mark_sms_sent", AsyncMock()) as mark:
            await notifications._notify_owner_background("fax", "123", "hi", 1)
        mark.assert_not_awaited()


class TestNotifyMissedOrder(unittest.IsolatedAsyncioTestCase):

    async def _notify(self, comms, handlers, phone="+1555"):
        with patch.object(notifications, "get_shop_communications", AsyncMock(return_value=comms)), \
             patch.object(notifications, "_mark_sms_sent", AsyncMock()) as mark, \
             patch.dict(notifications._ORDER_COMMUNICATION_HANDLERS, handlers, clear=True):
            notifications.notify_missed_order(SHOP, phone)
            await _drain()
        return mark

    async def test_alerts_every_channel_without_marking_an_order(self):
        tg, sms = AsyncMock(), AsyncMock()
        comms = [{"channel": "telegram", "address": "111"}, {"channel": "sms", "address": "+1222"}]
        mark = await self._notify(comms, {"telegram": tg, "sms": sms})
        tg.assert_awaited_once()
        sms.assert_awaited_once()
        mark.assert_not_awaited()          # no order row exists for a missed order

    async def test_message_names_shop_and_caller(self):
        tg = AsyncMock()
        await self._notify([{"channel": "telegram", "address": "111"}], {"telegram": tg})
        text = tg.await_args.args[1]
        self.assertIn("Test Shop", text)
        self.assertIn("+1555", text)

    async def test_missing_caller_number(self):
        tg = AsyncMock()
        await self._notify([{"channel": "telegram", "address": "111"}], {"telegram": tg}, phone=None)
        self.assertIn("no number", tg.await_args.args[1])

    async def test_failed_send_does_not_raise(self):
        tg = AsyncMock(side_effect=RuntimeError("boom"))
        await self._notify([{"channel": "telegram", "address": "111"}], {"telegram": tg})


if __name__ == "__main__":
    unittest.main()
