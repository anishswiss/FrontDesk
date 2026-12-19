"""Unit tests for the call log tracker and its database write (no real DB)."""
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import business.call_log as call_log
from business.call_log import CallTracker


class TestTracker(unittest.TestCase):

    def test_silent_call(self):
        row = CallTracker("c1").finish()
        self.assertEqual((row["outcome"], row["last_stage"], row["caller_spoke"]),
                         ("no_speech", "connecting", False))

    def test_spoke_then_hung_up(self):
        t = CallTracker("c1")
        t.stage("greeting")
        t.caller_started_speaking()
        row = t.finish()
        self.assertEqual((row["outcome"], row["last_stage"]), ("hung_up", "collecting"))

    def test_speaking_does_not_move_stage_backwards(self):
        t = CallTracker("c1")
        t.stage("confirming")
        t.caller_started_speaking()
        self.assertEqual(t.last_stage, "confirming")

    def test_ordered(self):
        t = CallTracker("c1")
        t.record_submit("Order saved. Tell the customer the restaurant has received it.")
        row = t.finish()
        self.assertEqual((row["outcome"], row["last_stage"], row["order_attempts"]),
                         ("ordered", "ordered", 1))

    def test_refused_then_ordered(self):
        t = CallTracker("c1")
        t.record_submit("None of these items are on the menu: X. Tell the caller ...")
        self.assertEqual((t.outcome, t.refused_reason), ("refused", "no_menu_match"))
        t.record_submit("Order saved. Tell the customer ...")
        row = t.finish()
        self.assertEqual((row["outcome"], row["refused_reason"], row["order_attempts"]),
                         ("ordered", None, 2))

    def test_refused_only(self):
        t = CallTracker("c1")
        t.record_submit("The quantity is missing or invalid for: X. Ask the caller ...")
        row = t.finish()
        self.assertEqual((row["outcome"], row["refused_reason"]), ("refused", "bad_quantity"))

    def test_later_failure_cannot_undo_saved_order(self):
        t = CallTracker("c1")
        t.record_submit("Order saved. ...")
        t.record_submit("Sorry, I could not save the order. Please call back later.")
        t.fail(RuntimeError("boom"))
        self.assertEqual(t.finish()["outcome"], "ordered")

    def test_duplicate_submit_counts_as_ordered(self):
        t = CallTracker("c1")
        t.record_submit("This order was already submitted.")
        self.assertEqual(t.finish()["outcome"], "ordered")

    def test_unknown_number(self):
        t = CallTracker("c1")
        t.unknown_number = True
        self.assertEqual(t.finish()["outcome"], "unknown_number")

    def test_shop_lookup_error_is_error_not_unknown_number(self):
        t = CallTracker("c1")
        t.unknown_number = True
        t.error = "shop lookup failed"
        self.assertEqual(t.finish()["outcome"], "error")

    def test_time_limit_with_no_order(self):
        t = CallTracker("c1")
        t.caller_started_speaking()
        t.timed_out()
        self.assertEqual(t.finish()["outcome"], "timeout")

    def test_time_limit_after_refusal_is_timeout(self):
        t = CallTracker("c1")
        t.record_submit("None of these items are on the menu: X. ...")
        t.timed_out()
        self.assertEqual(t.finish()["outcome"], "timeout")

    def test_time_limit_does_not_hide_a_saved_order(self):
        t = CallTracker("c1")
        t.record_submit("Order saved. ...")
        t.timed_out()
        self.assertEqual(t.finish()["outcome"], "ordered")

    def test_exception_is_error(self):
        t = CallTracker("c1")
        t.fail(RuntimeError("boom"))
        row = t.finish()
        self.assertEqual(row["outcome"], "error")
        self.assertIn("boom", row["error"])


class TestSaveCall(unittest.IsolatedAsyncioTestCase):

    async def test_writes_one_row(self):
        c = MagicMock()
        c.execute = AsyncMock()

        @asynccontextmanager
        async def fake_conn():
            yield c

        t = CallTracker("c1", "+1000", "+1555")
        t.shop_id = 7
        with patch.object(call_log, "conn", fake_conn):
            await call_log.save_call(t)
        c.execute.assert_awaited_once()
        params = c.execute.await_args.args[1]
        self.assertEqual((params["call_sid"], params["shop_id"], params["outcome"]),
                         ("c1", 7, "no_speech"))

    async def test_db_failure_is_swallowed(self):
        @asynccontextmanager
        async def broken_conn():
            raise RuntimeError("db down")
            yield

        with patch.object(call_log, "conn", broken_conn):
            await call_log.save_call(CallTracker("c1"))   # must not raise


if __name__ == "__main__":
    unittest.main()
