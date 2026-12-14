"""What the website and phone get when Sarvam's chat API refuses or breaks: a rate limit (429),
overload (503), used-up credits (402), a dropped connection. The SDK has already retried by the
time these errors reach our code; what matters is that a voice caller hears an apology (not
silence), typed chat shows one (not a raw error), and the stream always ends properly."""
import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import openai
import pytest
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("SARVAM_API_KEY", "test")
os.environ.setdefault("RAG_BACKEND_AUTH_KEY", "")
import main as M  # noqa: E402

_REQ = httpx.Request("POST", "https://api.sarvam.ai/v1/chat/completions")


def _status_error(code: int, cls=openai.APIStatusError):
    return cls(f"error {code}", response=httpx.Response(code, request=_REQ), body=None)


def _rate_limit():
    return _status_error(429, openai.RateLimitError)


async def _no_retrieval(messages, **kwargs):
    return list(messages)


@pytest.fixture(autouse=True)
def _plain_prompt(monkeypatch):
    monkeypatch.setattr(M, "_build_full_messages", _no_retrieval)


def _fail_create(monkeypatch, exc):
    async def create(**kwargs):
        raise exc
    monkeypatch.setattr(M.chat_client.chat.completions, "create", create)


def _collect(messages):
    async def run():
        return [c async for c in M._stream_reply_sse(messages)]
    return asyncio.run(run())


def _spoken_text(sse_lines):
    text = ""
    for line in sse_lines:
        body = line.removeprefix("data: ").strip()
        if body and body != "[DONE]":
            for ch in json.loads(body)["choices"]:
                text += ch["delta"].get("content") or ""
    return text


def test_rate_limit_gives_english_apology_and_closes_the_stream(monkeypatch):
    _fail_create(monkeypatch, _rate_limit())
    out = _collect([{"role": "user", "content": "What courses do you offer?"}])
    assert out[-1] == "data: [DONE]\n\n"
    assert _spoken_text(out) == M._LLM_DOWN_REPLY["en"]


def test_apology_follows_the_visitors_language(monkeypatch):
    _fail_create(monkeypatch, _status_error(503))
    out = _collect([{"role": "user", "content": "உங்க கல்லூரியில் என்ன படிப்புகள் இருக்கு?"}])
    assert _spoken_text(out) == M._LLM_DOWN_REPLY["ta"]
    assert out[-1] == "data: [DONE]\n\n"


def test_credits_used_up_is_logged_clearly(monkeypatch, caplog):
    _fail_create(monkeypatch, _status_error(402))
    with caplog.at_level("ERROR"):
        out = _collect([{"role": "user", "content": "hi"}])
    assert _spoken_text(out) == M._LLM_DOWN_REPLY["en"]
    assert any("credit" in r.getMessage().lower() for r in caplog.records)


def test_connection_error_is_covered_too(monkeypatch):
    _fail_create(monkeypatch, openai.APIConnectionError(request=_REQ))
    out = _collect([{"role": "user", "content": "hi"}])
    assert _spoken_text(out) == M._LLM_DOWN_REPLY["en"]


def _chunk(text):
    delta = SimpleNamespace(content=text, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)],
                           model_dump_json=lambda: json.dumps({"choices": [{"delta": {"content": text}}]}))


def test_stream_that_breaks_midway_keeps_the_words_already_sent(monkeypatch):
    class Broken:
        def __aiter__(self):
            return self._gen()

        async def _gen(self):
            yield _chunk("Our B.E. courses are")
            raise _rate_limit()

    async def create(**kwargs):
        return Broken()
    monkeypatch.setattr(M.chat_client.chat.completions, "create", create)
    out = _collect([{"role": "user", "content": "courses?"}])
    assert out[-1] == "data: [DONE]\n\n"
    assert _spoken_text(out) == "Our B.E. courses are"          # no apology stuck on a half answer


def test_typed_chat_shows_the_apology_not_an_error(monkeypatch):
    async def boom(*a, **k):
        raise _rate_limit()
    monkeypatch.setattr(M, "_generate_reply", boom)
    request = Request({"type": "http", "headers": [], "client": ("203.0.113.9", 5000)})
    payload = M.WidgetChatRequest(messages=[{"role": "user", "content": "hello"}], session_id=None)
    result = asyncio.run(M.widget_chat(payload, request))
    assert result == {"reply": M._LLM_DOWN_REPLY["en"]}
