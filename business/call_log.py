"""
Call log: one row in the `calls` table per call that reaches the bot.

A CallTracker follows one call (stage, whether the caller spoke, how submit_order ended) and
save_call() writes it when the call is over. Writing the log must never affect a call, so
save_call() catches and logs its own errors.
"""
import time
from datetime import datetime, timezone

from loguru import logger

from business.db import S, conn
from business.telemetry import add_event

# Results of save_order() that mean the order was refused (not saved); see business/orders.py save_order.
_REFUSED = {
    "None of these items": "no_menu_match",
    "No items": "no_items",
    "The quantity": "bad_quantity",
}


class CallTracker:
    STAGES = ("connecting", "greeting", "collecting", "confirming", "ordered")

    def __init__(self, call_sid, inbound_number=None, customer_phone=None):
        self.call_sid = call_sid
        self.inbound_number = inbound_number
        self.customer_phone = customer_phone
        self.shop_id = None
        self.started_at = datetime.now(timezone.utc)
        self._t0 = time.monotonic()
        self.last_stage = "connecting"
        self.caller_spoke = False
        self.order_attempts = 0
        self.outcome = None            # set by record_submit(), else decided in finish()
        self.refused_reason = None
        self.error = None
        self.unknown_number = False
        self.hit_time_limit = False
        self.hit_idle = False

    def stage(self, name: str) -> None:
        self.last_stage = name
        add_event(f"stage.{name}")

    def caller_started_speaking(self) -> None:
        if not self.caller_spoke:
            self.caller_spoke = True
            add_event("caller_spoke")
            if self.last_stage in ("connecting", "greeting"):
                self.stage("collecting")

    def record_submit(self, result: str) -> None:
        """Note how a submit_order attempt ended, from save_order's return message."""
        self.order_attempts += 1
        if result.startswith(("Order saved", "This order was already submitted")):
            self.outcome, self.refused_reason = "ordered", None
            self.stage("ordered")
            return
        if self.outcome == "ordered":      # a later failed attempt can't undo a saved order
            return
        for prefix, reason in _REFUSED.items():
            if result.startswith(prefix):
                self.outcome, self.refused_reason = "refused", reason
                add_event("order_refused", {"reason": reason})
                return
        self.outcome = "error"
        self.error = result[:200]

    def timed_out(self) -> None:
        """The call hit MAX_CALL_SECS and the bot is hanging up."""
        self.hit_time_limit = True
        add_event("max_call_length")

    def idle_reprompt(self) -> None:
        add_event("idle_reprompt")

    def idle_hangup(self) -> None:
        """The caller stayed silent and the bot is hanging up."""
        self.hit_idle = True
        add_event("idle_hangup")

    def fail(self, exc: BaseException) -> None:
        self.error = repr(exc)[:500]
        if self.outcome != "ordered":
            self.outcome = "error"

    def finish(self) -> dict:
        """The row to store. Decides the outcome if the call ended without a clear one."""
        outcome = self.outcome
        if self.hit_time_limit and outcome in (None, "refused"):
            outcome = "timeout"
        elif self.hit_idle and outcome in (None, "refused"):
            outcome = "idle"
        elif outcome is None:
            if self.error:
                outcome = "error"
            elif self.unknown_number:
                outcome = "unknown_number"
            else:
                outcome = "hung_up" if self.caller_spoke else "no_speech"
        self.outcome = outcome
        ended_at = datetime.now(timezone.utc)
        return {
            "call_sid": self.call_sid, "shop_id": self.shop_id,
            "inbound_number": self.inbound_number, "customer_phone": self.customer_phone,
            "started_at": self.started_at, "ended_at": ended_at,
            "duration_secs": round(time.monotonic() - self._t0, 1),
            "outcome": outcome, "last_stage": self.last_stage,
            "caller_spoke": self.caller_spoke, "order_attempts": self.order_attempts,
            "refused_reason": self.refused_reason, "error": self.error,
        }


async def save_call(tracker: CallTracker) -> None:
    """Write the call's row. Never raises."""
    try:
        row = tracker.finish()
        async with conn() as c:
            await c.execute(
                f"""INSERT INTO {S}.calls
                   (call_sid, shop_id, inbound_number, customer_phone, started_at, ended_at,
                    duration_secs, outcome, last_stage, caller_spoke, order_attempts,
                    refused_reason, error)
                   VALUES (%(call_sid)s, %(shop_id)s, %(inbound_number)s, %(customer_phone)s,
                           %(started_at)s, %(ended_at)s, %(duration_secs)s, %(outcome)s,
                           %(last_stage)s, %(caller_spoke)s, %(order_attempts)s,
                           %(refused_reason)s, %(error)s)
                   ON CONFLICT (call_sid) DO UPDATE SET
                     ended_at = EXCLUDED.ended_at, duration_secs = EXCLUDED.duration_secs,
                     outcome = EXCLUDED.outcome, last_stage = EXCLUDED.last_stage,
                     caller_spoke = EXCLUDED.caller_spoke,
                     order_attempts = EXCLUDED.order_attempts,
                     refused_reason = EXCLUDED.refused_reason, error = EXCLUDED.error""",
                row,
            )
        logger.info(f"Call {tracker.call_sid}: logged outcome={row['outcome']} "
                    f"stage={row['last_stage']} {row['duration_secs']}s")
    except Exception as e:
        logger.error(f"Call {tracker.call_sid}: could not write call log: {e!r}")
