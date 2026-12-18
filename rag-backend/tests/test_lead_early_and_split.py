"""Leads: a phone number said in two parts is saved (real call 2026-12-16), and the details are asked
for early, once, on the website bot (Prakash, 2026-12-18)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("SARVAM_API_KEY", "test")
os.environ.setdefault("RAG_BACKEND_AUTH_KEY", "")
import main as M  # noqa: E402


def _turn(*pairs):
    return [{"role": r, "content": c} for r, c in pairs]


# The exact turns of the 2026-12-16 call.
SPLIT_CALL = _turn(
    ("assistant", "Would you like to share your name and phone number?"),
    ("user", "Yes, my name is. Prakash, my phone number is seven three five eight zero."),
    ("assistant", "Got it, Prakash."),
    ("user", "Triple one nine zero."),
)


def test_a_number_said_in_two_parts_is_found_and_saved():
    assert M._split_phone(SPLIT_CALL) == "7358011190"
    assert M._should_force_lead_capture(SPLIT_CALL, "s1", None)
    assert M._lead_phone(SPLIT_CALL, "") == "7358011190"
    # the model's wrong copy does not win
    assert M._lead_phone(SPLIT_CALL, "7358011900") == "7358011190"


def test_digits_split_across_digit_messages():
    msgs = _turn(("assistant", "What is your phone number?"), ("user", "98765"),
                 ("assistant", "Go on."), ("user", "43210"))
    assert M._split_phone(msgs) == "9876543210"


def test_halves_that_do_not_make_a_mobile_number_save_nothing():
    wrong_start = _turn(("assistant", "What is your phone number?"), ("user", "21234"), ("user", "56789"))
    assert M._split_phone(wrong_start) is None
    too_short = _turn(("user", "my phone number is 73580"), ("assistant", "Got it."), ("user", "1119"))
    assert M._split_phone(too_short) is None
    assert not M._should_force_lead_capture(too_short, "s2", None)


def test_unrelated_digits_are_not_joined():
    msgs = _turn(("user", "I scored 195 in cutoff"), ("assistant", "Nice."), ("user", "CSE 7358011190 is ok"))
    assert M._split_phone(msgs) is None                  # earlier digits are not about a phone number
    registers = _turn(("assistant", "What is your register number?"), ("user", "312823104"), ("user", "123"))
    assert M._split_phone(registers) is None


def test_an_already_saved_split_number_is_not_saved_twice():
    M.mark_lead_captured("s3", "7358011190")
    assert not M._should_force_lead_capture(SPLIT_CALL, "s3", None)


def test_first_real_question_gets_the_early_ask_once():
    first = _turn(("user", "Tell me about Agni College."))
    assert M._should_ask_early(first, None, None)
    assert M._should_ask_early(_turn(("user", "hi"), ("assistant", "Hello!"), ("user", "Where is the campus?")), None, None)
    already = _turn(("user", "Tell me about Agni College."),
                    ("assistant", "...May I have your name and phone number?"), ("user", "Which courses are there?"))
    assert not M._should_ask_early(already, None, None)
    third = _turn(("user", "a b c d"), ("assistant", "x"), ("user", "e f g h"), ("assistant", "y"), ("user", "Which hostel is there?"))
    assert not M._should_ask_early(third, None, None)    # only the first two visitor messages


def test_no_early_ask_for_greetings_records_or_known_callers():
    assert not M._should_ask_early(_turn(("user", "hello")), None, None)
    assert not M._should_ask_early(_turn(("user", "What are my marks this semester?")), None, None)
    assert not M._should_ask_early(_turn(("user", "I want to check attendance please")), None, None)
    assert not M._should_ask_early(_turn(("user", "What are the courses?")), None, "student")
    assert not M._should_ask_early(_turn(("user", "I'm not interested, just checking the courses")), None, None)
    assert not M._should_ask_early(_turn(("user", "My number is 7358011190, tell me about CSE")), None, None)


def test_the_early_ask_is_added_to_website_prompts_but_not_phone_calls():
    import asyncio
    async def build(phone):
        async def fake_search(q): return "ctx"
        M.retriever.search = fake_search
        msgs = await M._build_full_messages(_turn(("user", "Tell me about Agni College.")), phone=phone)
        return msgs[-1]["content"]
    assert M.EARLY_LEAD_ASK_FINAL in asyncio.run(build(False))
    assert M.EARLY_LEAD_ASK_FINAL not in asyncio.run(build(True))
