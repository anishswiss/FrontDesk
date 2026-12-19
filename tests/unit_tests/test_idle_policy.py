"""Unit tests for the silence policy (reprompt once, then hang up)."""
import unittest

from business.call_log import CallTracker
from business.idle_policy import HANG_UP, HANG_UP_SILENT, REPROMPT, IdlePolicy


class TestIdlePolicy(unittest.TestCase):

    def test_reprompt_then_hang_up(self):
        p = IdlePolicy()
        self.assertEqual(p.on_idle(), REPROMPT)
        self.assertEqual(p.on_idle(), HANG_UP)

    def test_speech_resets_the_count(self):
        p = IdlePolicy()
        p.on_idle()
        p.caller_spoke()
        self.assertEqual(p.on_idle(), REPROMPT)

    def test_after_a_saved_order_just_hang_up(self):
        p = IdlePolicy()
        self.assertEqual(p.on_idle(order_saved=True), HANG_UP_SILENT)


class TestIdleOutcome(unittest.TestCase):

    def test_silent_caller_is_idle(self):
        t = CallTracker("c1")
        t.idle_hangup()
        self.assertEqual(t.finish()["outcome"], "idle")

    def test_spoke_then_went_silent_is_idle(self):
        t = CallTracker("c1")
        t.caller_started_speaking()
        t.idle_hangup()
        self.assertEqual(t.finish()["outcome"], "idle")

    def test_idle_after_saved_order_stays_ordered(self):
        t = CallTracker("c1")
        t.record_submit("Order saved. ...")
        t.idle_hangup()
        self.assertEqual(t.finish()["outcome"], "ordered")


if __name__ == "__main__":
    unittest.main()
