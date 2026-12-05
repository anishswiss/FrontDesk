"""
Maps a shop's ethnicity to the STT / TTS settings the bot uses.
A shop can override any of these with its own stt_language / tts_language / tts_voice_id columns.

Voice IDs come from .env so you can pick them in Cartesia without editing code:
    CARTESIA_VOICE_ID_INDIAN=...   CARTESIA_VOICE_ID_MEXICAN=...
If an ethnicity-specific voice is not set, CARTESIA_VOICE_ID (then the built-in default) is used.
"""
import os

DEFAULT_VOICE_ID = "79a125e8-cd45-4c13-8a67-188112f4dd22"

# stt_language: Deepgram language code (tunes recognition of names and dishes).
# tts_language: Cartesia language code. The bot speaks English for every ethnicity.
# NOTE: check these against the current Deepgram / Cartesia docs before relying on them.
ETHNICITY_PROFILES = {
    "indian":  {"stt_language": "en-IN", "tts_language": "en-IN"},
    # multi = English + Spanish, so Spanish names and dishes are recognized; the bot still speaks English
    "mexican": {"stt_language": "multi", "tts_language": "en"},
}
FALLBACK_PROFILE = {"stt_language": "en", "tts_language": "en"}

# Spoken, then the call ends, when no shop can be loaded (unknown number or database down).
# Pre-generate its audio with:  python -m business.phrase_cache
APOLOGY_LINE = "Hello. I'm sorry, I can't take orders right now. Please try again later. Goodbye."


def voice_for(ethnicity: str) -> str:
    return (
        os.getenv(f"CARTESIA_VOICE_ID_{(ethnicity or '').upper()}")
        or os.getenv("CARTESIA_VOICE_ID")
        or DEFAULT_VOICE_ID
    )


def get_voice_profile(shop: dict) -> dict:
    """Resolve STT language, TTS language and voice for a shop (overrides win)."""
    ethnicity = (shop.get("ethnicity") or "").lower()
    base = ETHNICITY_PROFILES.get(ethnicity, FALLBACK_PROFILE)
    return {
        "stt_language": shop.get("stt_language") or base["stt_language"],
        "tts_language": shop.get("tts_language") or base["tts_language"],
        "voice_id": shop.get("tts_voice_id") or voice_for(ethnicity),
    }
