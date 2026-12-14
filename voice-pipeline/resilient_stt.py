"""Sarvam realtime speech-to-text that copes with Sarvam refusing a new connection.

Sarvam's streaming limiter reacts to how FAST new connections open, not how many are held
open (docs.sarvam.ai, "WebSocket connection limits"): a burst of calls starting together can
be refused well below the per-minute limit, with a rejected connection closed (code 1003,
"Rate limit exceeded"), not queued. Pipecat's own service never retries (it is built with
reconnect_on_error=False), so a refused call stayed open but deaf: the visitor talked and
nothing answered.

This subclass changes three things:
  1. each new connection waits a random 0 to SARVAM_STT_CONNECT_JITTER_S (default 0.3 s) first,
     so calls that start in the same moment do not open together;
  2. a connection that cannot be opened is tried again (SARVAM_STT_CONNECT_ATTEMPTS, default 3,
     0.5 s then 1.5 s apart);
  3. if it still cannot open, or Sarvam closes it within a few seconds of opening (the usual
     look of a rejection), it raises the "on_stt_failed" event so the pipeline can end the call
     with a clear message instead of leaving the visitor talking to nobody.
Set SARVAM_STT_CONNECT_JITTER_S=0 and SARVAM_STT_CONNECT_ATTEMPTS=1 for the old behaviour.
"""
import asyncio
import os
import random
import time

from loguru import logger
from pipecat.services.sarvam.stt import SarvamRealtimeSTTService

CONNECT_ATTEMPTS = max(1, int(os.environ.get("SARVAM_STT_CONNECT_ATTEMPTS", "3") or 3))
CONNECT_JITTER_S = max(0.0, float(os.environ.get("SARVAM_STT_CONNECT_JITTER_S", "0.3") or 0))
RETRY_DELAYS_S = (0.5, 1.5)
# A stream that closes sooner than this after opening was refused, not ended by the call.
EARLY_CLOSE_S = 3.0


class ResilientSarvamRealtimeSTTService(SarvamRealtimeSTTService):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._register_event_handler("on_stt_failed")
        self._connected_at: float | None = None

    async def _connect_websocket(self):
        if CONNECT_JITTER_S:
            await asyncio.sleep(random.uniform(0, CONNECT_JITTER_S))
        for attempt in range(1, CONNECT_ATTEMPTS + 1):
            await super()._connect_websocket()
            if self._websocket is not None:
                self._connected_at = time.monotonic()
                return
            if attempt < CONNECT_ATTEMPTS:
                delay = RETRY_DELAYS_S[min(attempt - 1, len(RETRY_DELAYS_S) - 1)]
                logger.warning(f"Sarvam STT did not connect (attempt {attempt}/{CONNECT_ATTEMPTS}); "
                               f"trying again in {delay} s")
                await asyncio.sleep(delay)
        logger.error(f"Sarvam STT did not connect after {CONNECT_ATTEMPTS} attempts")
        await self._call_event_handler("on_stt_failed", "connect")

    async def _receive_task_handler(self, report_error):
        await super()._receive_task_handler(report_error)
        # The receive loop has ended. During a normal hang-up that is expected; a loop that
        # ended seconds after the connection opened was Sarvam refusing it.
        if (not self._disconnecting and self._connected_at is not None
                and time.monotonic() - self._connected_at < EARLY_CLOSE_S):
            logger.error("Sarvam STT closed the stream right after opening (likely a rate-limit "
                         "rejection, close code 1003)")
            await self._call_event_handler("on_stt_failed", "closed_early")
