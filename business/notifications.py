"""Owner alerts: Telegram and SMS senders (with retry) and the background dispatch."""
import asyncio
import logging
import os
import traceback

import httpx
from dotenv import load_dotenv
from twilio.rest import Client as TwilioClient

from business.order_repo import _mark_sms_sent
from business.shops import get_shop_communications

load_dotenv()
log = logging.getLogger("orderbot")

SMS_FROM = os.environ["TWILIO_SMS_FROM"]
# Accept either naming scheme for the Twilio credentials
TWILIO_SID = os.getenv("TWILIO_ACCOUNT_SID") or os.environ["TWILIO_SID"]
TWILIO_TOKEN = os.getenv("TWILIO_AUTH_TOKEN") or os.environ["TWILIO_TOKEN"]
twilio = TwilioClient(TWILIO_SID, TWILIO_TOKEN)

# Store your BotFather token in an environment variable or paste it here for testing
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]

# The token is part of Telegram's request URL, and httpx puts the URL in its INFO request
# lines and in HTTPStatusError messages. Keep it out of the logs two ways:
# 1) httpx/httpcore stay quiet below WARNING;
# 2) a filter on our logger masks the token in any message or traceback we log.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


class _RedactTelegramToken(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if not TELEGRAM_BOT_TOKEN:
            return True
        msg = record.getMessage()
        if TELEGRAM_BOT_TOKEN in msg:
            record.msg, record.args = msg.replace(TELEGRAM_BOT_TOKEN, "***"), ()
        if record.exc_info:
            text = "".join(traceback.format_exception(*record.exc_info))
            record.exc_text = text.replace(TELEGRAM_BOT_TOKEN, "***").rstrip("\n")
            record.exc_info = None
        return True


log.addFilter(_RedactTelegramToken())

# Keeps background tasks alive even if the caller hangs up right away
BACKGROUND_TASKS = set()


async def send_telegram_message(chat_id: str, message_text: str) -> None:
    """Sends an order alert to Telegram asynchronously."""
    url = "https://" + "api.telegram.org" + f"/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": str(chat_id),
        "text": message_text,
    }
    timeout = httpx.Timeout(10.0, connect=15.0)
    attempts = 3
    for attempt in range(1, attempts + 1):
        try:
            async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
                response = await client.post(url, json=payload)
                response.raise_for_status()
            return
        except (httpx.RequestError, httpx.HTTPStatusError) as e:
            # Retry network errors and 5xx/429; give up immediately on other 4xx.
            if isinstance(e, httpx.HTTPStatusError):
                code = e.response.status_code
                if code < 500 and code != 429:
                    raise
            if attempt == attempts:
                raise
            log.warning("Telegram send attempt %d/%d failed: %r; retrying",
                        attempt, attempts, e)
            await asyncio.sleep(1.5 * attempt)

async def send_sms_message(to: str, body: str) -> None:
    """Sends an order alert by SMS via Twilio (blocking client, so run in a thread)."""
    await asyncio.to_thread(twilio.messages.create, from_=SMS_FROM, to=to, body=body)


_ORDER_COMMUNICATION_FOR_OWNER_HANDLERS = {
    "telegram": send_telegram_message,
    "sms": send_sms_message,
}

_ORDER_COMMUNICATION_FOR_CUSTOMER_HANDLERS = {
    "sms": send_sms_message,
}

async def _notify_owner_background(channel: str, address: str, sms_text: str, order_id=None) -> None:
    """Runs in the background so the AI voice agent replies immediately.
    order_id is None for alerts that have no order row (missed-order alerts)."""
    handler = _ORDER_COMMUNICATION_FOR_OWNER_HANDLERS.get(channel)
    if handler is None:
        log.warning("No handler for channel %r (order %s)", channel, order_id)
        return
    try:
        await handler(address, sms_text)
        if order_id is not None:
            await _mark_sms_sent(order_id)
        log.info("%s alert sent for order %s", channel, order_id)
    except httpx.HTTPStatusError as e:
        log.error("%s alert failed for order %s: HTTP %s: %s",
                  channel, order_id, e.response.status_code, e.response.text)
    except httpx.RequestError as e:
        # Timeouts/connection errors often have an empty str(e), so log the type too.
        log.error("%s alert network error for order %s: %r", channel, order_id, e)
    except Exception:
        log.exception("%s alert failed for order %s", channel, order_id)

async def _notify_customer_background(channel: str, address: str, sms_text: str, order_id=None) -> None:
    """Runs in the background so the AI voice agent replies immediately.
    order_id is None for alerts that have no order row (missed-order alerts)."""
    handler = _ORDER_COMMUNICATION_FOR_CUSTOMER_HANDLERS.get(channel)
    if handler is None:
        log.warning("No handler for channel %r (order %s)", channel, order_id)
        return
    try:
        await handler(address, sms_text)       
        log.info("%s alert sent for customer %s", channel, address)
    except httpx.HTTPStatusError as e:
        log.error("%s alert failed for order %s: HTTP %s: %s",
                  channel, order_id, e.response.status_code, e.response.text)
    except httpx.RequestError as e:
        # Timeouts/connection errors often have an empty str(e), so log the type too.
        log.error("%s alert network error for order %s: %r", channel, order_id, e)
    except Exception:
        log.exception("%s alert failed for order %s", channel, order_id)

async def _notify_owner(shop_id: int, message_text: str, order_id=None) -> None:
    """Background: look up the shop's channels, then alert each one in its own task."""
    try:
        communications = await get_shop_communications(shop_id)
    except Exception:
        log.exception("Could not load alert channels for order %s", order_id)  # TODO: alert yourself
        return
    targets = [c for c in communications if c["channel"] in _ORDER_COMMUNICATION_FOR_OWNER_HANDLERS]
    if not targets:
        log.warning("No usable communication channel for shop %s (order %s)", shop_id, order_id)
        return
    await asyncio.gather(*(
        _notify_owner_background(c["channel"], c["address"], message_text, order_id)
        for c in targets
    ))


def notify_owner_in_background(shop_id: int, message_text: str, order_id=None) -> None:
    """Alert the shop's owner without waiting: the caller's reply must not be delayed."""
    task = asyncio.create_task(_notify_owner(shop_id, message_text, order_id))
    BACKGROUND_TASKS.add(task)
    task.add_done_callback(BACKGROUND_TASKS.discard)

def notify_customer_in_background(customer_phone: str, message_text: str, order_id=None) -> None:
    """Alert the customer without waiting: the caller's reply must not be delayed."""
    task = asyncio.create_task(_notify_customer_background("sms", customer_phone, message_text, order_id))
    BACKGROUND_TASKS.add(task)
    task.add_done_callback(BACKGROUND_TASKS.discard)


def notify_missed_order(shop: dict, customer_phone) -> None:
    """The caller spoke but hung up before ordering: tell the owner, in the background."""
    text = (f"Missed order attempt for {shop['name']}\n"
            f"Caller: {customer_phone or 'no number'} hung up before placing an order.")
    notify_owner_in_background(shop["id"], text)
