"""Marks and attendance lookups for the WEBSITE bot (typed chat and website voice), added 2026-12-13.

Same rules as the inbound phone agent: the visitor gives the student's register number and date of birth,
the erp-lookup service checks them (two factors; three wrong tries on one register number lock it for an
hour) and returns a ready-to-speak `speech`, which the model says as it is. There is no caller ID on the
website, so every visitor is treated like an unrecognised caller.

How it is wired (main.py): `get_student_report` is a tool this backend runs itself, like `capture_lead`.
Code, not the model, decides the facts that matter:
  * the register number and date of birth are taken from the VISITOR'S OWN WORDS, not from what the model
    passes (a made-up date counted as a failed try on the phone, and the model swaps day and month);
  * the tool is refused until the visitor has actually said both;
  * a per-conversation cap and a per-address cap slow down guessing (erp-lookup also locks a register
    number after three wrong tries).

Off unless ERP_URL and ERP_API_KEY are set in rag-backend/.env (erp-lookup lives in the Calling Agent repo).
The phone agent does not use this: it declares its own get_student_report and runs it itself (the tool
is then the caller's, see main._owned_tool_names).

date_the_caller_said / missing_detail are copies of the helpers in the Calling Agent's phone-agent/tools.py;
keep them in step.
"""
import contextvars
import logging
import os
import re
from collections import OrderedDict

import httpx

from public_limits import RateLimiter
from spoken_numbers import normalize_spoken_numbers

logger = logging.getLogger("rag_backend.records")

TOOL_NAME = "get_student_report"
ERP_URL = os.environ.get("ERP_URL", "").strip().rstrip("/")
ERP_API_KEY = os.environ.get("ERP_API_KEY", "").strip()


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, "").strip() or default))
    except ValueError:
        return default


# Lookups one conversation may make (a wrong date of birth is a lookup too), and per visitor address on
# typed chat. 0 turns a limit off.
MAX_LOOKUPS_PER_SESSION = _env_int("RECORDS_MAX_LOOKUPS_PER_SESSION", 6)
_address_limiter = RateLimiter(_env_int("RECORDS_LOOKUPS_PER_ADDRESS_PER_MINUTE", 4), _env_int("RECORDS_LOOKUPS_PER_ADDRESS_PER_HOUR", 20))
visitor_address: contextvars.ContextVar[str | None] = contextvars.ContextVar("records_visitor_address", default=None)
_session_lookups: OrderedDict[str, int] = OrderedDict()

LOCKED = {"status": "locked", "speech": "I can't verify this right now. Please contact the department office."}
ERROR = {"status": "error", "speech": "I can't look that up right now. Please contact the department office."}

STUDENT_REPORT_TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_NAME,
        "description": (
            "Marks or attendance of a student, for a visitor who has given the student's register number "
            "and date of birth. Only call it after the visitor has actually said both."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "reg_no": {"type": "string", "description": "The student's register number, digits only."},
                "date_of_birth": {"type": "string", "description": "The student's date of birth as DD-MM-YYYY, day first: April 12, 2005 is 12-04-2005."},
                "topic": {"type": "string", "enum": ["marks", "attendance", "both"]},
                "subject": {"type": "string", "description": "One subject if the visitor asked about one, else empty."},
            },
            "required": ["reg_no", "date_of_birth", "topic"],
        },
    },
}


def enabled() -> bool:
    return bool(ERP_URL and ERP_API_KEY)


def web_enabled(client_tools: list[dict] | None) -> bool:
    """True when this backend runs the records tool itself: configured, and the caller (the phone agent)
    is not declaring a tool of the same name."""
    if not enabled():
        return False
    return not any((t.get("function") or {}).get("name") == TOOL_NAME for t in client_tools or [])


WEB_RECORDS_BLOCK = """

MARKS AND ATTENDANCE (students and parents on the website): if the visitor asks for a student's marks or attendance percentage, do not answer with college rules or the attendance policy; go straight to these steps.
- Ask for the student's register number first, one question at a time.{voice_readback} Then, if you do not yet know whether they want marks, attendance or both, ask that. Ask for the student's date of birth LAST, then call get_student_report with it as DD-MM-YYYY, day first ("April 12, 2005" is 12-04-2005, never 04-12-2005). Never call get_student_report before the visitor has actually said both the register number and the date of birth, and never make either up.
- Say the tool's `speech` in the visitor's language, but keep every name, subject and number exactly as it is. Never add, change, round or guess any number or subject name.
- Only the tool decides whether the details are right. Every time the visitor gives a register number or date of birth, call get_student_report again, even right after a failure; never say details could not be verified unless the tool has just returned that. If the status is verification_failed, say so once and let them try again; after a second failure suggest contacting the department office. Never say which detail was wrong and never say whether a register number exists. If the status is locked or error, say the speech and suggest the department office.
- Never say a register number, date of birth or marks to anyone the tool has not verified, and never discuss another person's record."""

_VOICE_READBACK = (" When they give it, read it back digit by digit with single spaces and ask if it is right "
                   "(speech recognition can mishear a digit); if not, take the new number and read it back again.")


def prompt_block(voice: bool) -> str:
    return WEB_RECORDS_BLOCK.format(voice_readback=_VOICE_READBACK if voice else "")


# ---------------------------------------------------------------- what the visitor actually said
_DATE_LIKE = re.compile(
    r"january|february|march|april|may|june|july|august|september|october|november|december"
    r"|ஜனவரி|பிப்ரவரி|மார்ச்|ஏப்ரல்|மே|ஜூன்|ஜூலை|ஆகஸ்ட்|செப்டம்பர்|அக்டோபர்|நவம்பர்|டிசம்பர்"
    r"|\b\d{1,2}\s*[-/.]\s*\d{1,2}\s*[-/.]\s*\d{2,4}\b", re.I)
# Register numbers are 12 digits starting 31 (312826999001); a phone number with +91 is not one.
_REG = re.compile(r"(?<!\d)3\s?1\s?(?:\d\s?){9}\d(?!\d)")
_MONTHS = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
           "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
           "ஜனவரி": 1, "பிப்ரவரி": 2, "மார்ச்": 3, "ஏப்ரல்": 4, "மே": 5, "ஜூன்": 6, "ஜூலை": 7,
           "ஆகஸ்ட்": 8, "செப்டம்பர்": 9, "அக்டோபர்": 10, "நவம்பர்": 11, "டிசம்பர்": 12}
_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))
_TAIL = r"[^\s\d,.]*"
_DMY_NUMERIC = re.compile(r"\b(\d{1,2})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{4})\b")
_D_MONTH_Y = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?({_MONTH_ALT}){_TAIL}\.?,?\s*(\d{{4}})", re.I)
_MONTH_D_Y = re.compile(rf"({_MONTH_ALT}){_TAIL}\.?\s*(\d{{1,2}})(?:st|nd|rd|th)?,?\s*(\d{{4}})", re.I)


def _visitor_turns(messages: list[dict]) -> list[str]:
    return [normalize_spoken_numbers(m["content"]) for m in messages
            if m.get("role") == "user" and isinstance(m.get("content"), str)]


def register_number_said(messages: list[dict]) -> str | None:
    """The newest 12-digit run in the visitor's own words (spaces allowed between digits), or None."""
    for text in reversed(_visitor_turns(messages)):
        runs = _REG.findall(text)
        if runs:
            return re.sub(r"\D", "", runs[-1])
    return None


def date_the_caller_said(messages: list[dict]) -> str | None:
    """The date of birth in the visitor's own words as DD-MM-YYYY (day first, the Indian way), or None."""
    for text in reversed(_visitor_turns(messages)):
        for rx, order in ((_D_MONTH_Y, "dmy"), (_MONTH_D_Y, "mdy"), (_DMY_NUMERIC, "num")):
            hit = rx.search(text)
            if not hit:
                continue
            a, b, year = hit.groups()
            if order == "num":
                day, month = int(a), int(b)
            elif order == "dmy":
                day, month = int(a), _MONTHS[b.lower()]
            else:
                day, month = int(b), _MONTHS[a.lower()]
            if 1 <= day <= 31 and 1 <= month <= 12:
                return f"{day:02d}-{month:02d}-{year}"
    return None


def missing_detail(messages: list[dict]) -> str | None:
    """What the visitor has not actually said yet ("register number" or "date of birth"), or None."""
    if not register_number_said(messages):
        return "register number"
    said = " ".join(_visitor_turns(messages))
    if not _DATE_LIKE.search(said):
        return "date of birth"
    return None


# ---------------------------------------------------------------- the lookup
def _over_limit(session_id: str | None) -> bool:
    address = visitor_address.get()
    if address and not _address_limiter.allow(address):
        return True
    if session_id and MAX_LOOKUPS_PER_SESSION:
        n = _session_lookups.get(session_id, 0) + 1
        _session_lookups[session_id] = n
        _session_lookups.move_to_end(session_id)
        while len(_session_lookups) > 5000:
            _session_lookups.popitem(last=False)
        if n > MAX_LOOKUPS_PER_SESSION:
            return True
    return False


async def _post(path: str, body: dict) -> dict | None:
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=4.0)) as http:
            r = await http.post(f"{ERP_URL}{path}", json=body, headers={"Authorization": f"Bearer {ERP_API_KEY}"})
        if r.status_code != 200:
            logger.error("erp-lookup %s answered %s", path, r.status_code)
            return None
        return r.json()
    except Exception as e:  # never let a records problem break the conversation
        logger.error("erp-lookup %s failed: %s", path, e)
        return None


async def lookup(messages: list[dict], args: dict, session_id: str | None) -> dict:
    """Run get_student_report for the website. `messages` is the conversation; `args` what the model passed."""
    missing = missing_detail(messages)
    if missing:
        logger.warning("[records] refused: the visitor has not said the %s", missing)
        return {"status": "need_details", "speech": f"Ask the visitor for the student's {missing}. Do not guess it."}
    if _over_limit(session_id):
        logger.warning("[records] lookup cap reached (session %s)", (session_id or "-")[:8])
        return dict(LOCKED)
    reg_no = register_number_said(messages) or ""
    dob = date_the_caller_said(messages) or str(args.get("date_of_birth", ""))
    topic = args.get("topic") if args.get("topic") in ("marks", "attendance", "both") else "both"
    logger.info("[records] lookup topic=%s subject=%r", topic, args.get("subject"))  # no register number or date of birth in logs
    result = await _post("/student", {"caller_number": "", "reg_no": reg_no, "date_of_birth": dob,
                                      "topic": topic, "subject": str(args.get("subject") or "")})
    return result if isinstance(result, dict) and "status" in result else dict(ERROR)
