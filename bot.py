"""
Pipecat voice bot for missed-call ordering (Twilio inbound).

Run locally (uses Pipecat's development runner, which serves the TwiML + WebSocket):
    python bot.py -t twilio -x YOUR-NAME.ngrok.io
Then point your Twilio number's voice webhook at https://YOUR-NAME.ngrok.io/

Written against pipecat-ai 1.15.0. Pipecat's API changes between releases, so keep the
version pinned in requirements.txt. If you upgrade and something breaks, compare with the
official example: github.com/pipecat-ai/pipecat-examples (twilio-chatbot/inbound).
"""
import asyncio
import os
import sys

# psycopg's async mode can't run on Windows' default ProactorEventLoop.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# Trust the Windows certificate store (antivirus / proxy certificates live there, not in certifi).
# Must run before any library creates an SSL context.
import truststore
truststore.inject_into_ssl()

from dotenv import load_dotenv
from loguru import logger
from twilio.rest import Client as TwilioClient

from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.turns.user_stop.turn_analyzer_user_turn_stop_strategy import TurnAnalyzerUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.frames.frames import LLMRunFrame, TTSSpeakFrame, EndFrame, FunctionCallResultProperties
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import UserTurnStoppedMessage
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import parse_telephony_websocket
from pipecat.serializers.twilio import TwilioFrameSerializer
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.websocket.fastapi import (
    FastAPIWebsocketParams,
    FastAPIWebsocketTransport,
)
from pipecat.workers.runner import WorkerRunner

from business.menu import get_shop_with_menu_text
from business.notifications import notify_missed_order
from business.order_repo import _get_orders
from business.orders import save_order
from business.shops import get_active_prompt
from business.shop_config import APOLOGY_LINE, get_voice_profile
from pipecat.transcriptions.language import Language
from business.phrase_cache import audio_to_frames, get_phrase_audio
from business.interruption_log import InterruptionLogger
from business.call_log import CallTracker, save_call
from business.idle_policy import HANG_UP_SILENT, REPROMPT, IdlePolicy
from business.telemetry import call_span, setup_telemetry

def shop_noun(shop) -> str:
    """What to call the business when speaking: its type ('restaurant', 'grocery', ...)."""
    return ((shop or {}).get("type") or "shop").strip().lower()


def closing_line(shop) -> str:
    return f"Your order has been received by the {shop_noun(shop)}. Thank you, goodbye."



# A call that runs this long is stuck or abusive (a normal order takes a few minutes):
# say goodbye and hang up so it stops costing STT, TTS and LLM time. 0 turns the limit off.
MAX_CALL_SECS = int(os.getenv("MAX_CALL_SECS", "600"))
# Silence: after this many seconds with no word from the caller the bot asks if they are still
# there; the same silence again and it says goodbye and hangs up. 0 turns it off.
USER_IDLE_SECS = float(os.getenv("USER_IDLE_SECS", "10"))
IDLE_PROMPT_LINE = "Are you still there?"
IDLE_GOODBYE_LINE = "Sorry, I can't hear you. Goodbye."
TIME_LIMIT_LINE = ("I'm sorry, we have reached the time limit for this call. "
                   "Please call back if you need anything else. Goodbye.")

load_dotenv(override=True)
TRACING_ENABLED = setup_telemetry()   # Azure App Insights / console, or off (see business/telemetry.py)

twilio_client = TwilioClient(
    os.getenv("TWILIO_ACCOUNT_SID") or os.environ["TWILIO_SID"],
    os.getenv("TWILIO_AUTH_TOKEN") or os.environ["TWILIO_TOKEN"],
)

# Analyzers keep per-call audio state, so each call creates its own (see run_bot).
TURN_STOP_SECS = 0.8


# What the AI is allowed to submit once the customer confirms the order.
ORDER_TOOL = FunctionSchema(
    name="submit_order",
    description="Submit the customer's confirmed order to the shop. "
                "Call this only after reading the order back and the customer confirmed.",
    properties={
        "customer_name": {"type": "string"},
        "order_type": {"type": "string", "enum": ["pickup", "delivery"]},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "quantity": {"type": "number"},
                    "notes": {"type": "string"},
                },
                "required": ["name", "quantity"],
            },
        },
        "special_instructions": {"type": "string"},
    },
    required=["customer_name", "order_type", "items"],
)


def build_prompt(shop, menu_text, previous_orders, custom_prompt=None) -> str:
    if menu_text is None and shop["menu"] is None:  # unknown number: fail politely
        return (
            "You are an automated phone assistant. Apologize that you cannot take "
            "orders right now, ask the caller to try again later, and say goodbye."
        )
    menu_text = menu_text or shop["menu"]
    if custom_prompt:  # active prompt from the shop_prompts table
        return (custom_prompt
                .replace("{shop_name}", shop["name"])
                .replace("{menu}", menu_text))
    kind = f"{(shop.get('ethnicity') or '').title()} {shop.get('type') or 'shop'}".strip()
    return f"""You are the automated phone assistant for a {kind} : {shop['name']}.
The shop is busy and cannot answer, so you take orders for them.
Your words are spoken aloud: use short sentences, no lists, no special characters.

The caller has already heard your greeting and has not given their name yet. Do not repeat the greeting.

MENU (Only describe a dish using words from the menu above. Never guess what a dish is.
If the caller asks for something that is not on the menu, say it is not on the menu,
and name the closest items exactly as listed, without calling them something else.):

{menu_text}

Collect: the customer's name, pickup or delivery, and each item with quantity and changes.
If an item is not on the menu, say so and suggest something similar.
Do not acknowledge or repeat details as the caller gives them; just ask the next question.
Exception: if a name or dish was unclear, briefly check it.
When everything is collected, read the full order back ONCE in a compact way
(for example: two masala dosa, one mango lassi, pickup for Ravi) and ask if it is right.
Only after they confirm, call submit_order. Do not say anything after it succeeds.
If asked something you do not know (hours, address, allergies), say the {shop_noun(shop)}
will follow up. Keep every reply to one or two short sentences."""


async def run_bot(transport, shop, menu_text, catalog_names, inbound_number, customer_number, call_sid,
                  tracker):

    get_orders_task = asyncio.create_task(_get_orders(inbound_number, customer_number))
    # shop is None when the shop couldn't be loaded (unknown number or DB down):
    # then we only play the apology below, using the default voice.
    shop = shop or {}
    menu_keyterms = shop.get("speech_hints") or []

    profile = get_voice_profile(shop)   # STT/TTS language and voice from the shop's ethnicity
    voice_id = profile["voice_id"]
    tts_language = profile["tts_language"]

    try:
        custom_prompt = await get_active_prompt(shop["id"]) if shop else None
    except Exception as e:
        logger.error(f"Error fetching active prompt for {inbound_number}: {e}")
        custom_prompt = None
        
    stt = DeepgramSTTService(api_key=os.getenv("DEEPGRAM_API_KEY"),
                              settings=DeepgramSTTService.Settings(
                                 model="nova-3",
                                language=profile["stt_language"],
                                smart_format=True,
                                keyterm=menu_keyterms
                              ))
    tts = CartesiaTTSService(
        api_key=os.getenv("CARTESIA_API_KEY"),
        voice_id=voice_id,
        settings=CartesiaTTSService.Settings(language=Language(tts_language)),
    )

    llm = OpenAILLMService(
        api_key=os.getenv("OPENAI_API_KEY"),
        settings=OpenAILLMService.Settings(model="gpt-4.1-mini"),
    )

    async def submit_order(params: FunctionCallParams):
        logger.info(f"Call {call_sid}: submitting order")
        tracker.stage("confirming")
        result = await save_order(inbound_number, customer_number, call_sid, params.arguments, catalog_names, shop=shop)
        tracker.record_submit(result)
        closing_text = closing_line(shop)
        closing = await get_phrase_audio(closing_text, voice_id, tts_language) if result.startswith("Order saved") else None
        if closing:
            # Play the pre-recorded closing line instead of paying for TTS, and skip the LLM turn.
            await task.queue_frames(audio_to_frames(closing))
            context.add_message({"role": "assistant", "content": closing_text})
            await params.result_callback(
                {"result": result}, properties=FunctionCallResultProperties(run_llm=False)
            )
        else:
            await params.result_callback({"result": result})

    llm.register_function("submit_order", submit_order)

    previous_orders = await get_orders_task
    messages = [
        {"role": "system",
         "content": build_prompt(shop, menu_text, previous_orders, custom_prompt) if shop else ""}
    ]
    context = LLMContext(messages, ToolsSchema(standard_tools=[ORDER_TOOL]))
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
                    vad_analyzer=SileroVADAnalyzer(),
                    user_idle_timeout=USER_IDLE_SECS,
                    user_turn_strategies=UserTurnStrategies(stop=[
                        TurnAnalyzerUserTurnStopStrategy(
                            turn_analyzer=LocalSmartTurnAnalyzerV3(params=SmartTurnParams(stop_secs=TURN_STOP_SECS)))
                    ]),
        ),
    )

    @user_aggregator.event_handler("on_user_turn_started")
    async def on_user_turn_started(aggregator, strategy):
        tracker.caller_started_speaking()
        idle.caller_spoke()

    @user_aggregator.event_handler("on_user_turn_idle")
    async def on_user_turn_idle(aggregator):
        action = idle.on_idle(order_saved=tracker.outcome == "ordered")
        if action == REPROMPT:
            tracker.idle_reprompt()
            await say(IDLE_PROMPT_LINE, hang_up=False)
        elif action == HANG_UP_SILENT:      # order saved and the closing line said goodbye
            tracker.idle_hangup()
            await task.queue_frames([EndFrame()])
        else:
            logger.info(f"Call {call_sid}: caller silent, hanging up")
            tracker.idle_hangup()
            await say(IDLE_GOODBYE_LINE, hang_up=True)

    pipeline = Pipeline([
        transport.input(),
        stt,
        user_aggregator,
        llm,
        #InterruptionLogger(),
        tts,
        transport.output(),
        assistant_aggregator,
    ])    

    task = PipelineWorker(
        pipeline,
        params=PipelineParams(          # phone audio is 8 kHz
            audio_in_sample_rate=8000,
            audio_out_sample_rate=8000,
            enable_metrics=True,
        ),
        enable_tracing=TRACING_ENABLED,
        conversation_id=call_sid,           # lets you search traces by Twilio call id
        additional_span_attributes={"shop.id": shop.get("id"), "call.inbound_number": inbound_number},
    )

    if shop: # number found in your database
        short_name = shop["name"].split("|")[0].strip()
        greeting = (
            f"Hello, this is the automated assistant for {short_name}. "
            f"The {shop_noun(shop)} is busy right now, but I can take your order. "
            "May I have your name, please?"
        )
    else:  # number NOT in your database, or the database could not be reached
        greeting = APOLOGY_LINE

    idle = IdlePolicy()

    async def say(text, hang_up):
        """Speak a fixed line (cached audio if possible), optionally ending the call after it."""
        audio = await get_phrase_audio(text, voice_id, tts_language)
        frames = audio_to_frames(audio) if audio else [TTSSpeakFrame(text)]
        context.add_message({"role": "assistant", "content": text})
        await task.queue_frames(frames + ([EndFrame()] if hang_up else []))

    limit_timer = None

    async def end_call_at_time_limit():
        await asyncio.sleep(MAX_CALL_SECS)
        logger.warning(f"Call {call_sid}: time limit of {MAX_CALL_SECS}s reached, ending the call")
        tracker.timed_out()
        audio = await get_phrase_audio(TIME_LIMIT_LINE, voice_id, tts_language)
        frames = audio_to_frames(audio) if audio else [TTSSpeakFrame(TIME_LIMIT_LINE)]
        await task.queue_frames(frames + [EndFrame()])    # EndFrame lets the goodbye finish first

    @transport.event_handler("on_client_connected")
    async def on_connected(transport, client):
        nonlocal limit_timer
        tracker.stage("greeting")
        if MAX_CALL_SECS > 0 and shop:
            limit_timer = asyncio.create_task(end_call_at_time_limit())
        cached = await get_phrase_audio(greeting, voice_id, tts_language)
        if shop:
            if cached:
                context.add_message({"role": "assistant", "content": greeting})
                await task.queue_frames(audio_to_frames(cached))
            else:
                await task.queue_frames([TTSSpeakFrame(greeting, append_to_context=True)])
        else:
            # unknown number: apologize, then end the call
            if cached:
                await task.queue_frames(audio_to_frames(cached) + [EndFrame()])
            else:
                await task.queue_frames([TTSSpeakFrame(greeting), EndFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_disconnected(transport, client):
        await task.cancel()

    try:
        await WorkerRunner(handle_sigint=False).run(task)
    finally:
        if limit_timer:
            limit_timer.cancel()


async def bot(runner_args: RunnerArguments):
    """Entry point called by Pipecat's runner for each incoming call."""
    transport_type, call_data = await parse_telephony_websocket(runner_args.websocket)
    if transport_type != "twilio":
        logger.error(f"Unexpected transport: {transport_type}")
        return

    call_sid = call_data["call_id"]
    stream_sid = call_data["stream_id"]

    tracker = CallTracker(call_sid)
    shop = customer_number = None   # read in finally even if call setup fails
    try:
        with call_span("call", {"call.sid": call_sid}):
            # Twilio's stream start message has no To/From, so ask Twilio's REST API.
            call_info = await asyncio.to_thread(lambda: twilio_client.calls(call_sid).fetch())
            inbound_number = call_info.to          # the number the call was forwarded to
            customer_number = getattr(call_info, "_from", None) or getattr(call_info, "from_", None)
            tracker.inbound_number, tracker.customer_phone = inbound_number, customer_number
            logger.info(f"Call {call_sid}: to={inbound_number} from={customer_number}")

            try :
                shop, menu_text, catalog_names = await get_shop_with_menu_text(inbound_number)
            except Exception as e:
                logger.error(f"Error fetching shop for {inbound_number}: {e}")
                tracker.error = f"shop lookup failed: {e!r}"[:500]
                shop, menu_text, catalog_names = None, None, set()

            serializer = TwilioFrameSerializer(
                stream_sid=stream_sid,
                call_sid=call_sid,
                account_sid=twilio_client.username,
                auth_token=twilio_client.password,
            )
            transport = FastAPIWebsocketTransport(
                websocket=runner_args.websocket,
                params=FastAPIWebsocketParams(
                    audio_in_enabled=True,
                    audio_out_enabled=True,
                    add_wav_header=False,
                    serializer=serializer,
                ),
            )
            tracker.shop_id = shop["id"] if shop else None
            tracker.unknown_number = shop is None and tracker.error is None
            await run_bot(transport, shop, menu_text, catalog_names, inbound_number, customer_number, call_sid,
                          tracker)
    except Exception as e:
        tracker.fail(e)
        raise
    finally:
        await save_call(tracker)   # never raises; a failed log write must not affect the call
        if shop and tracker.outcome == "hung_up" and tracker.last_stage == "collecting":
            notify_missed_order(shop, customer_number)   # background task, never blocks


if __name__ == "__main__":
    if sys.platform == "win32":
        # uvicorn >= 0.36 hard-codes Proactor on Windows and ignores the policy,
        # so tell uvicorn.run (called by Pipecat's runner) to use the policy's loop.
        import uvicorn

        _uvicorn_run = uvicorn.run
        uvicorn.run = lambda *args, **kwargs: _uvicorn_run(*args, **{**kwargs, "loop": "none"})

    from pipecat.runner.run import main

    main()