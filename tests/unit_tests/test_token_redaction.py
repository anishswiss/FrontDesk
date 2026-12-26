"""The Telegram token is part of the request URL; it must never reach our logs."""
import logging
import unittest

import httpx

import business.notifications as notifications


class TestTokenRedaction(unittest.TestCase):

    def _status_error(self):
        url = f"https://api.telegram.org/bot{notifications.TELEGRAM_BOT_TOKEN}/sendMessage"
        req = httpx.Request("POST", url)
        return httpx.HTTPStatusError(f"Client error '404 Not Found' for url '{url}'",
                                     request=req, response=httpx.Response(404, request=req))

    def test_token_masked_in_message_and_traceback(self):
        with self.assertLogs("orderbot", level="DEBUG") as cm:
            try:
                raise self._status_error()
            except httpx.HTTPStatusError as e:
                notifications.log.warning("attempt failed: %r", e)
                notifications.log.exception("alert failed")
        # assertLogs captures the records after filters; format them like a handler would
        out = "\n".join(logging.Formatter().format(r) for r in cm.records)
        self.assertNotIn(notifications.TELEGRAM_BOT_TOKEN, out)
        self.assertIn("***", out)

    def test_httpx_loggers_are_quiet(self):
        self.assertGreaterEqual(logging.getLogger("httpx").getEffectiveLevel(), logging.WARNING)
        self.assertGreaterEqual(logging.getLogger("httpcore").getEffectiveLevel(), logging.WARNING)


if __name__ == "__main__":
    unittest.main()
