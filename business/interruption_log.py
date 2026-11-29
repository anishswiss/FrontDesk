"""
Logs how much text was sent toward Cartesia for a reply that the caller then interrupted.
Place it in the pipeline between the LLM and the TTS service. It never changes or delays frames.
"""
import time

from loguru import logger

from pipecat.frames.frames import (
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    TextFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor


class InterruptionLogger(FrameProcessor):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._chars = 0          # characters of the current reply forwarded to TTS
        self._active = False     # a reply is currently streaming
        self._started_at = time.monotonic()
        self._user_speaking = False   # voice detector says the caller is talking right now
        self.total_sent_while_speaking = 0
        self.total_interrupted_chars = 0

    async def process_frame(self, frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, (VADUserStartedSpeakingFrame, UserStartedSpeakingFrame)):
            self._user_speaking = True
        elif isinstance(frame, (VADUserStoppedSpeakingFrame, UserStoppedSpeakingFrame)):
            # the VAD stop frame may not reach this point, so the turn-end frame clears the flag too
            self._user_speaking = False
        elif isinstance(frame, LLMFullResponseStartFrame):
            self._chars, self._active = 0, True
            self._started_at = time.monotonic()
        elif isinstance(frame, TextFrame) and self._active:
            self._chars += len(frame.text)
            if self._user_speaking:
                # The question this logger exists to answer: text going to Cartesia while the caller talks.
                self.total_sent_while_speaking += len(frame.text)
                logger.warning(
                    f"[SENT WHILE CALLER SPEAKING] {frame.text!r} ({len(frame.text)} chars) "
                    f"{time.monotonic() - self._started_at:.1f}s into the reply "
                    f"(call total: {self.total_sent_while_speaking})"
                )
        elif isinstance(frame, LLMFullResponseEndFrame):
            self._active = False
        elif isinstance(frame, InterruptionFrame) and self._chars > 0:
            # The LLM usually finishes streaming before the bot finishes speaking, so log on
            # every interruption that follows a reply. If the caller spoke long after the reply
            # started (compare with how long it takes to say that many chars), it had finished.
            age = time.monotonic() - self._started_at
            self.total_interrupted_chars += self._chars
            logger.info(
                f"[interrupt] {self._chars} chars were forwarded to TTS, "
                f"{age:.1f}s after the reply started, LLM still streaming: {self._active} "
                f"(call total: {self.total_interrupted_chars})"
            )
            self._chars, self._active = 0, False

        await self.push_frame(frame, direction)
