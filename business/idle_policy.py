"""
What the bot does when the caller goes quiet (Pipecat's on_user_turn_idle event).

The event fires after USER_IDLE_SECS of silence once the bot stops speaking, and fires again
after the same time if the bot's reprompt is also met with silence. So: first idle -> ask
"Are you still there?", second idle -> say goodbye and hang up. Any speech from the caller
resets the count.
"""

REPROMPT = "reprompt"
HANG_UP = "hang_up"                  # say goodbye, then end the call
HANG_UP_SILENT = "hang_up_silent"    # an order is already saved and goodbye was said: just end


class IdlePolicy:
    def __init__(self):
        self.idle_count = 0

    def caller_spoke(self) -> None:
        self.idle_count = 0

    def on_idle(self, order_saved: bool = False) -> str:
        """The action for this idle event."""
        self.idle_count += 1
        if order_saved:
            return HANG_UP_SILENT    # the closing line already said goodbye
        return REPROMPT if self.idle_count == 1 else HANG_UP
