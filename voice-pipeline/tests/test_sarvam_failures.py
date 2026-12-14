"""Sarvam refusing the voice pipeline: the language check retries once on 429/503 and never
raises; the streaming speech-to-text retries a connection it could not open and reports when
it finally cannot (so the call can end with a clear message instead of staying deaf)."""
import asyncio
import os
import sys
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("SARVAM_API_KEY", "test")
import language_detection as LD  # noqa: E402
import resilient_stt as RS  # noqa: E402

PCM = b"\x00\x01" * 8000


def _detect_against(statuses, monkeypatch):
    """Run detect_language_and_transcript against a local server that answers `statuses` in order."""
    calls = []

    async def handler(request):
        calls.append(request.headers.get("api-subscription-key"))
        status = statuses[min(len(calls) - 1, len(statuses) - 1)]
        if status == 200:
            return web.json_response({"language_code": "ta-IN", "language_probability": 0.99,
                                      "transcript": "வணக்கம்"})
        return web.Response(status=status, headers={"Retry-After": "0"})

    async def run():
        app = web.Application()
        app.router.add_post("/speech-to-text", handler)
        server = TestServer(app)
        await server.start_server()
        try:
            monkeypatch.setattr(LD, "SARVAM_STT_URL", str(server.make_url("/speech-to-text")))
            return await LD.detect_language_and_transcript(PCM)
        finally:
            await server.close()

    return asyncio.run(run()), calls


def test_language_check_retries_once_after_a_429(monkeypatch):
    result, calls = _detect_against([429, 200], monkeypatch)
    assert result == ("ta", "வணக்கம்")
    assert len(calls) == 2


def test_language_check_gives_up_after_one_retry(monkeypatch):
    result, calls = _detect_against([503, 503, 200], monkeypatch)
    assert result == (None, None)             # "could not tell": the call stays on its language
    assert len(calls) == 2


def test_language_check_does_not_retry_when_credits_are_gone(monkeypatch):
    result, calls = _detect_against([402, 200], monkeypatch)
    assert result == (None, None)
    assert len(calls) == 1                    # a retry cannot clear a 402


# ---- streaming speech-to-text ----

def _service(monkeypatch, outcomes):
    """A service whose underlying connect succeeds or fails per `outcomes` (True = opens)."""
    monkeypatch.setattr(RS, "CONNECT_JITTER_S", 0.0)
    monkeypatch.setattr(RS, "RETRY_DELAYS_S", (0.0, 0.0))
    svc = RS.ResilientSarvamRealtimeSTTService(api_key="test")
    attempts = []
    failures = []

    async def fake_connect(self):
        ok = outcomes[min(len(attempts), len(outcomes) - 1)]
        attempts.append(ok)
        self._websocket = object() if ok else None

    monkeypatch.setattr(RS.SarvamRealtimeSTTService, "_connect_websocket", fake_connect)

    @svc.event_handler("on_stt_failed")
    async def _failed(service, reason):
        failures.append(reason)

    return svc, attempts, failures


def test_stt_connects_on_a_later_attempt(monkeypatch):
    svc, attempts, failures = _service(monkeypatch, [False, False, True])
    asyncio.run(svc._connect_websocket())
    assert attempts == [False, False, True]
    assert failures == []


def test_stt_reports_failure_after_all_attempts(monkeypatch):
    svc, attempts, failures = _service(monkeypatch, [False])
    asyncio.run(svc._connect_websocket())
    assert len(attempts) == RS.CONNECT_ATTEMPTS
    assert failures == ["connect"]


def test_stt_stream_closed_right_after_opening_is_reported(monkeypatch):
    svc, _, failures = _service(monkeypatch, [True])

    async def parent_receive(self, report_error):
        return None                                    # the receive loop ends at once

    monkeypatch.setattr(RS.SarvamRealtimeSTTService, "_receive_task_handler", parent_receive)

    async def run():
        await svc._connect_websocket()
        await svc._receive_task_handler(lambda *a, **k: None)

    asyncio.run(run())
    assert failures == ["closed_early"]


def test_a_normal_hang_up_is_not_reported(monkeypatch):
    svc, _, failures = _service(monkeypatch, [True])

    async def parent_receive(self, report_error):
        return None

    monkeypatch.setattr(RS.SarvamRealtimeSTTService, "_receive_task_handler", parent_receive)

    async def run():
        await svc._connect_websocket()
        svc._connected_at -= RS.EARLY_CLOSE_S + 1      # the call had been going a while
        await svc._receive_task_handler(lambda *a, **k: None)

    asyncio.run(run())
    assert failures == []
