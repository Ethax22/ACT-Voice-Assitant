"""Marks and attendance lookups on the website bot (typed chat and voice): code decides what the visitor
said, the tool is forced on the turn that can only be one thing, and the phone agent's own tool is left
alone. The Sarvam client, the knowledge base and erp-lookup are faked: nothing here calls a vendor."""
import asyncio
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("SARVAM_API_KEY", "test")
os.environ.setdefault("RAG_BACKEND_AUTH_KEY", "")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient
from openai.types.chat import ChatCompletion

import main
import records_lookup as R

user = lambda text: {"role": "user", "content": text}
bot = lambda text: {"role": "assistant", "content": text}
ASK_DOB = bot("Thanks. And the student's date of birth?")


@pytest.fixture(autouse=True)
def records_on(monkeypatch):
    monkeypatch.setattr(R, "ERP_URL", "http://erp.test")
    monkeypatch.setattr(R, "ERP_API_KEY", "k")
    R._session_lookups.clear()
    R._address_limiter._hits.clear()


def test_it_is_off_without_erp_settings_and_leaves_the_phone_agents_tool_alone(monkeypatch):
    assert R.web_enabled(None) and main._owned_tool_names(None) == {"capture_lead", "get_student_report"}
    phone_tools = [{"type": "function", "function": {"name": "get_student_report"}}]
    assert not R.web_enabled(phone_tools) and main._owned_tool_names(phone_tools) == {"capture_lead"}
    call = {"id": "1", "type": "function", "function": {"name": "get_student_report", "arguments": "{}"}}
    assert main._foreign_tool_calls([call], main._owned_tool_names(phone_tools)) == [call]
    assert main._foreign_tool_calls([call], main._owned_tool_names(None)) == []
    assert [t["function"]["name"] for t in main._our_tools(None)] == ["capture_lead", "get_student_report"]
    assert [t["function"]["name"] for t in main._our_tools(phone_tools)] == ["capture_lead", "get_student_report"]  # the caller's, once
    monkeypatch.setattr(R, "ERP_URL", "")
    assert not R.web_enabled(None) and main._owned_tool_names(None) == {"capture_lead"}


def test_register_number_and_date_come_from_the_visitors_own_words():
    said = [user("I want my marks"), bot("What is the student's register number?"),
            user("three one two eight two six one zero four nine nine nine"), ASK_DOB, user("April 12, 2008")]
    assert R.register_number_said(said) == "312826104999"
    assert R.date_the_caller_said(said) == "12-04-2008"
    assert R.missing_detail(said) is None
    assert R.missing_detail(said[:3]) == "date of birth" and R.missing_detail(said[:1]) == "register number"
    assert R.date_the_caller_said([user("12/04/2008")]) == "12-04-2008"
    assert R.date_the_caller_said([user("12 ஏப்ரல் 2008")]) == "12-04-2008"
    assert R.register_number_said([user("my number is +91 98765 43210")]) is None     # a phone number is not one
    assert R.register_number_said([user("312826104999 is mine, sorry, 312826104998")]) == "312826104998"  # newest wins


def test_lookup_sends_the_visitors_details_not_the_models_and_asks_when_they_are_missing(monkeypatch):
    sent = []

    async def fake_post(path, body):
        sent.append((path, body))
        return {"status": "ok", "speech": "For Test Student. Attendance is 77 percent."}

    monkeypatch.setattr(R, "_post", fake_post)
    said = [user("312826104999"), ASK_DOB, user("12th April 2008")]
    out = asyncio.run(R.lookup(said, {"reg_no": "999", "date_of_birth": "04-12-2008", "topic": "attendance"}, "s1"))
    assert out["status"] == "ok"
    assert sent == [("/student", {"caller_number": "", "reg_no": "312826104999", "date_of_birth": "12-04-2008",
                                   "topic": "attendance", "subject": ""})]
    sent.clear()
    out = asyncio.run(R.lookup([user("my marks please")], {"reg_no": "312826104999", "date_of_birth": "12-04-2008", "topic": "marks"}, "s2"))
    assert out["status"] == "need_details" and "register number" in out["speech"] and not sent   # the erp was never asked


def test_lookups_are_capped_per_conversation_and_per_address(monkeypatch):
    async def fake_post(path, body):
        return {"status": "verification_failed", "speech": "Sorry, I couldn't verify those details."}

    monkeypatch.setattr(R, "_post", fake_post)
    monkeypatch.setattr(R, "MAX_LOOKUPS_PER_SESSION", 2)
    said = [user("312826104999"), ASK_DOB, user("01-01-2008")]
    statuses = [asyncio.run(R.lookup(said, {}, "cap-1"))["status"] for _ in range(3)]
    assert statuses == ["verification_failed", "verification_failed", "locked"]
    assert asyncio.run(R.lookup(said, {}, "cap-2"))["status"] == "verification_failed"       # another conversation
    monkeypatch.setattr(R, "MAX_LOOKUPS_PER_SESSION", 0)
    token = R.visitor_address.set("1.2.3.4")
    try:
        got = [asyncio.run(R.lookup(said, {}, None))["status"] for _ in range(6)]
    finally:
        R.visitor_address.reset(token)
    assert got.count("locked") == 2                                                          # 4 a minute per address


def test_erp_down_gives_a_safe_answer(monkeypatch):
    async def down(path, body):
        return None

    monkeypatch.setattr(R, "_post", down)
    said = [user("312826104999"), ASK_DOB, user("12-04-2008")]
    out = asyncio.run(R.lookup(said, {"topic": "marks"}, "s3"))
    assert out["status"] == "error" and "department office" in out["speech"]


def test_the_tool_is_forced_on_the_turn_that_completes_the_request(monkeypatch):
    said = [user("I want to know my marks"), bot("Please tell me the student's register number."),
            user("312826104999"), ASK_DOB, user("12-04-2008")]
    forced = main._forced_tool_choice(said, "f1", None, None)
    assert forced["tool_choice"]["function"]["name"] == "get_student_report"
    assert main._forced_tool_choice(said[:3], "f1", None, None) == {}                         # no date of birth yet
    assert main._forced_tool_choice(said[:3] + [bot("And the date of birth?")], "f1", None, None) == {}
    # a visitor giving a phone number for a callback is not looking up marks
    assert main._forced_tool_choice([user("I'm interested in CSE"), bot("Your name and phone number?"),
                                     user("Ravi, 9876543210")], "f2", None, None).get("tool_choice") != \
        {"type": "function", "function": {"name": "get_student_report"}}
    monkeypatch.setattr(R, "ERP_URL", "")
    assert main._forced_tool_choice(said, "f1", None, None) == {}                             # switched off


def test_the_prompt_asks_for_register_number_and_dob_on_the_website_only(monkeypatch):
    async def fake_search(query):
        return "context"

    monkeypatch.setattr(main.retriever, "search", fake_search)
    msgs = [user("What are my marks?")]

    def system(**kw):
        return asyncio.run(main._build_full_messages(msgs, session_id="p1", **kw))[0]["content"]

    chat, voice, phone = system(), system(voice=True), system(voice=True, phone=True)
    assert "MARKS AND ATTENDANCE" in chat and "register number" in chat and "read it back digit by digit" not in chat
    assert "read it back digit by digit" in voice
    assert "MARKS AND ATTENDANCE" not in phone and "CALLER RECORDS" in phone
    monkeypatch.setattr(R, "ERP_URL", "")
    assert "MARKS AND ATTENDANCE" not in system()


class FakeSarvam:
    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.chat = self
        self.completions = self

    async def create(self, **kw):
        self.calls.append(kw)
        return self.script.pop(0)


def _completion(message, finish="stop"):
    return ChatCompletion.model_validate({"id": "x", "object": "chat.completion", "created": 0, "model": "m",
                                          "choices": [{"index": 0, "finish_reason": finish, "message": message}]})


def test_typed_chat_end_to_end_runs_the_lookup_and_replies_with_its_speech(monkeypatch):
    async def fake_build(messages, voice=False, session_id=None, phone=False, caller=None):
        return [{"role": "system", "content": "persona"}, *messages]

    asked = []

    async def fake_post(path, body):
        asked.append(body)
        return {"status": "ok", "speech": "For Test Student. Internal Assessment Test 2 marks. Tamil: 64 out of 100."}

    monkeypatch.setattr(main, "_build_full_messages", fake_build)
    monkeypatch.setattr(R, "_post", fake_post)
    fake = FakeSarvam([
        _completion({"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {
            "name": "get_student_report", "arguments": json.dumps({"reg_no": "1", "date_of_birth": "04-12-2008", "topic": "marks"})}}]}),
        _completion({"role": "assistant", "content": "Test Student scored 64 out of 100 in Tamil."}),
    ])
    monkeypatch.setattr(main, "chat_client", fake)
    messages = [user("my marks please"), bot("What is the student's register number?"), user("312826104999"), ASK_DOB,
                user("12-04-2008")]
    body = TestClient(main.app).post("/widget/chat", json={"messages": messages, "session_id": "e2e-1"}).json()
    assert body["reply"] == "Test Student scored 64 out of 100 in Tamil."
    assert asked == [{"caller_number": "", "reg_no": "312826104999", "date_of_birth": "12-04-2008", "topic": "marks", "subject": ""}]
    first, second = fake.calls
    assert first["tool_choice"]["function"]["name"] == "get_student_report"                  # forced by code
    assert "get_student_report" in [t["function"]["name"] for t in first["tools"]]
    tool_msg = [m for m in second["messages"] if m.get("role") == "tool"][0]
    assert "64 out of 100" in tool_msg["content"]


def test_the_phone_agents_records_call_is_still_handed_back_to_it(monkeypatch):
    async def fake_build(messages, voice=False, session_id=None, phone=False, caller=None):
        return [{"role": "system", "content": "persona"}, *messages]

    async def must_not_run(*a, **k):
        raise AssertionError("the backend must not run the phone agent's tool")

    monkeypatch.setattr(main, "_build_full_messages", fake_build)
    monkeypatch.setattr(R, "lookup", must_not_run)
    call = {"id": "c9", "type": "function", "function": {"name": "get_student_report", "arguments": "{}"}}
    monkeypatch.setattr(main, "chat_client", FakeSarvam([_completion({"role": "assistant", "content": None, "tool_calls": [call]}, "tool_calls")]))
    phone_tool = {"type": "function", "function": {"name": "get_student_report", "description": "x", "parameters": {"type": "object", "properties": {}}}}
    body = TestClient(main.app).post(
        "/v1/chat/completions", headers={"x-source": "phone", "x-session-id": "ph-1"},
        json={"messages": [user("hi")], "tools": [phone_tool]}).json()
    assert body["choices"][0]["message"]["tool_calls"][0]["function"]["name"] == "get_student_report"
