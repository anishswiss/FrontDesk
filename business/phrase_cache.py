"""
Disk cache for fixed phrases (greeting, closing line) so Cartesia is billed once per
phrase instead of once per call.

The first time a phrase is needed it is synthesized through Cartesia's HTTP API as raw
8 kHz PCM and saved under .tts_cache/. Every later call reads the file from disk.
The cache key includes the text, voice, model and sample rate, so editing a phrase or
changing the voice automatically produces a new file.
"""
import hashlib
import os
from pathlib import Path
import asyncio

import httpx
from loguru import logger

from pipecat.frames.frames import TTSAudioRawFrame
from pipecat.services.cartesia.tts import _CARTESIA_API_VERSION

CACHE_DIR = Path(__file__).resolve().parent.parent / ".tts_cache"
SAMPLE_RATE = 8000
MODEL_ID = "sonic-3.6"          # keep in step with the model CartesiaTTSService uses
CHUNK_SECS = 0.2                # frame size pushed to the transport

_memory: dict[Path, bytes] = {}


def _path(text: str, voice_id: str, language: str) -> Path:
    key = hashlib.sha256(
        f"{text}|{voice_id}|{language}|{MODEL_ID}|{SAMPLE_RATE}".encode()
    ).hexdigest()[:24]
    return CACHE_DIR / f"{key}.pcm"


async def _synthesize(text: str, voice_id: str, language: str) -> bytes:
    async with httpx.AsyncClient(timeout=5) as client:
        resp = await client.post(
            "https://api.cartesia.ai/tts/bytes",
            headers={
                "X-API-Key": os.environ["CARTESIA_API_KEY"],
                "Cartesia-Version": _CARTESIA_API_VERSION,
            },
            json={
                "model_id": MODEL_ID,
                "transcript": text,
                "voice": {"mode": "id", "id": voice_id},
                "language": language,
                "output_format": {
                    "container": "raw",
                    "encoding": "pcm_s16le",
                    "sample_rate": SAMPLE_RATE,
                },
            },
        )
        resp.raise_for_status()
        return resp.content


async def get_phrase_audio(text: str, voice_id: str, language: str = "en") -> bytes | None:
    """Return raw PCM for `text`, synthesizing and saving it on first use.
    Returns None on failure so the caller can fall back to normal TTS."""
    path = _path(text, voice_id, language)
    if path in _memory:
        return _memory[path]
    try:
        if path.exists():
            audio = path.read_bytes()
        else:
            for attempt in range(1, 4):
                try:
                    audio = await _synthesize(text, voice_id, language)
                    break
                except Exception:
                    if attempt == 3:
                        raise
                    logger.warning(f"Failed to synthesize phrase audio, retrying ({attempt}/3)")     
                    await asyncio.sleep(.5)  # back off a bit               
            
            CACHE_DIR.mkdir(exist_ok=True)
            path.write_bytes(audio)
            logger.info(f"Cached phrase audio ({len(text)} chars): {text[:40]!r}")
        _memory[path] = audio
        return audio
    except Exception:
        logger.exception("Phrase cache failed; falling back to live TTS")
        return None


async def prewarm_apology() -> bool:
    """Generate and cache the apology line (default voice) so it is a disk read at call time."""
    from business.shop_config import APOLOGY_LINE, get_voice_profile

    profile = get_voice_profile({})      # same default voice the bot uses when there is no shop
    audio = await get_phrase_audio(APOLOGY_LINE, profile["voice_id"], profile["tts_language"])
    return audio is not None


if __name__ == "__main__":
    # Run once (and again if you change APOLOGY_LINE or the voice):  python -m business.phrase_cache
    from dotenv import load_dotenv

    load_dotenv(override=True)
    ok = asyncio.run(prewarm_apology())
    print("Apology audio cached in .tts_cache/" if ok else "FAILED - see the log above")


def audio_to_frames(audio: bytes) -> list[TTSAudioRawFrame]:
    """Split PCM into short frames so interruptions cut playback quickly."""
    step = int(SAMPLE_RATE * CHUNK_SECS) * 2        # 16-bit mono
    return [
        TTSAudioRawFrame(audio=audio[i:i + step], sample_rate=SAMPLE_RATE, num_channels=1)
        for i in range(0, len(audio), step)
    ]
