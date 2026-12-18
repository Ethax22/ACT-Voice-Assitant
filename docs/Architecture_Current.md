# Agni AI — Current Architecture (as built)

**Written 2026-10-08 from a full read of the code** (`rag-backend/`, `voice-pipeline/`,
`widget/`), not from the planning docs. Where this file and
`Implementation_Plan_API_Based.md` disagree, this file describes what the code does.
Items marked *unverified* are claims in code comments that were not re-tested when this was written.

## 1. Overview

```
              widget/index.html  (static page, vanilla JS)
   typed chat │        voice: mic PCM16 16 kHz        │  pre-connect detect (OFF)    
              │                  │                     │
   POST /widget/chat      WS /voice/en | /voice/ta     POST /detect-language
              │                  │                     │
              ▼                  ▼                     ▼
   ┌────────────────────┐   ┌──────────────────────────────────────┐
   │ rag-backend :8000  │◄──┤ voice-pipeline :8001  (Pipecat)      │
   │ FastAPI            │   │ Sarvam STT → router → LLM step →     │
   │ /v1/chat/completions   │ Cartesia TTS (Sonic 3.6)             │
   └─────────┬──────────┘   └──────────────────────────────────────┘
   Sarvam 105B (chat) · Sarvam Saaras (listening) · Cartesia (speaking) · Azure OpenAI (embeddings only) · Google Sheets (leads, knowledge) · local disk (logs)
```

One brain: typed chat, English voice, Tamil voice and the Calling Agent
(`POST /calling-agent/ask`) all run `_build_full_messages` → Sarvam 105B in
`rag-backend/main.py`. The voice pipeline's "LLM" is an `OpenAILLMService`
pointed at rag-backend's `/v1/chat/completions`. No vendor key is ever in browser code.

## 2. rag-backend (FastAPI, Python)

**Stack:** FastAPI + uvicorn; `openai` SDK against `https://api.sarvam.ai/v1`
(model `sarvam-105b`, reasoning disabled via `extra_body={"reasoning_effort": None}`);
numpy cosine search; tiktoken; `AsyncAzureOpenAI` (`text-embedding-3-small`) for
embeddings only; gspread + google-auth; openpyxl + pdfplumber for data files.

| Route | Auth | Notes |
|---|---|---|
| `POST /widget/chat` | none (CORS: POST only) | typed chat, non-streaming, logs transcript |
| `POST /v1/chat/completions` | bearer | OpenAI-compatible; SSE if `stream: true`; voice-pipeline calls this with `X-Session-Id` |
| `POST /calling-agent/ask` | bearer | single-turn; source `phone` |
| `POST /admin/reload-knowledge` | bearer | re-ingest markdown, data files, knowledge sheet |
| `GET /health` | none | |

**Per-turn flow (`_build_full_messages`)**
1. `developer` role → `system` (Sarvam rejects `developer`).
2. Reply style decided in code (`_reply_language`), one of `en` / `ta` / `ta_en`
   (*updated 2026-10-09*): the `reply_language: xx` marker from voice-pipeline's persona
   message if present (then removed), else `language_style.detect_style` on the latest
   user turn that shows a style (Tamil script → `ta`, romanized Tamil words such as
   "evlo", "iruka", "epdi" → `ta_en`, plain English → `en`; a bare "okay" inherits).
   `ta_en` replies are spoken Chennai Tamil/English in English letters (`TANGLISH_STYLE`);
   `ta` replies are spoken Tamil mostly in Tamil script with everyday English words left
   in English (`TAMIL_STYLE`). The old rule that forced pure Tamil script is gone.
3. Query choice: `_retrieval_query` (short turns reuse the last substantive question);
   "ack" turns ("yes", "சரி") search on the assistant's last question; greetings,
   closings and bare acknowledgements skip retrieval entirely.
4. Tamil queries are translated to English first (`_english_search_query`, Sarvam 105B,
   2 s timeout, cached) because the knowledge base is English.
5. `retriever.search` (see below). A retrieval failure answers without context.
6. Prompt = system (persona + rules + context + voice brevity / Tamil style /
   conversation-state block) + full message history + a final system message
   (voice reminder or closing/ack instruction, language rule, facts rule, already-said rule).
7. Generation with the `capture_lead` tool; at most one tool round (`_resolve_tool_calls`:
   phone validated, duplicate-per-session check, row appended to Google Sheets).
   On the streaming path tool-call chunks are swallowed server-side, so Pipecat only
   sees content deltas.

**Retriever (`retriever.py`)** — in-memory numpy index, no vector DB. Markdown under
`knowledge_base/` (curated files + the `website/` mirror of act.edu.in from
`scrape_website.py`), plus `knowledge_base/data/*.csv|xlsx|pdf` and an optional Google
knowledge sheet (`KNOWLEDGE_SHEET_ID`, tabs starting `_` skipped), via `data_loader.py`.
~500-token chunks with 50 overlap; embeddings cached on disk (`.embedding_cache.npz`)
and query embeddings cached in memory; warmed at startup. Search returns the top 4
curated chunks first, then the top 3 website chunks (separate pools so the large
website mirror cannot bury curated answers).

**Other modules:** `conversation_state.py` (derives course/lead-stage facts from the
history; in-memory "lead captured" per session id), `leads.py` (Sheets append, Indian
mobile validation, IST timestamp), `conversation_logger.py` (typed chat transcript to
`logs/<UTC date>/<session>/transcript.json`, overwritten each turn; 90-day prune at
startup), `sentiment_report.py` (manual: `--days` / `--from` / `--to`; Sarvam 105B labels
each saved conversation from both log dirs; HTML + CSV in `reports/`; labels not validated).

## 3. voice-pipeline (Pipecat, Python)

**Stack:** `pipecat-ai[sarvam,openai,websocket]` (1.12.x per code comments), FastAPI +
uvicorn, aiohttp, Silero VAD and smart-turn v3 (local). STT `saaras:v4`
(`SarvamRealtimeSTTService`). TTS *(since 2026-10-18)* Cartesia `sonic-3.6`
(`CartesiaTTSService`, already in the installed Pipecat; no extra package). Sarvam
TTS (`bulbul:v3`, the Sarvam cloned voice) was removed that day.

**Server (`server.py`):** `WS /voice/en`, `WS /voice/ta` (origin-checked; one uuid session
per socket), `POST /detect-language` (raw PCM16 body), `GET /health`. Startup: prune logs,
pre-render greeting clips.

**Pipeline (`pipeline.py`, one `build_pipeline(websocket, language, session_id)`):**
```
transport.input (FastAPIWebsocket + RawPCMSerializer, 16 kHz in / 24 kHz out)
 → SarvamRealtimeSTT
 → ConversationRouter
 → user aggregator (local VAD + turn strategies)
 → OpenAILLMService (base_url = rag-backend /v1, X-Session-Id header)
 → CartesiaTTSService (ONE voice for the whole call: CARTESIA_VOICE_ID)
 → GreetingPlayer → transport.output
 → AudioBufferProcessor → assistant aggregator → TranscriptLogger → LatencyLogger
```

**Turn-taking (`turn_taking.py`, `TURN_MODE=local` default).** Silero VAD runs locally.
Sarvam STT keeps its own segmentation but with a short silence window (300 ms) so the
final transcript is released quickly; it must not be set to manual endpointing (it lost
the first words). Start strategy: when the bot is idle any speech starts the turn; while
the bot is speaking (or a reply is pending, up to 6 s) the visitor must speak ~0.4 s
continuously or say more than a backchannel ("okay", "சரி"…), which is dropped. Stop
strategy: English = smart-turn v3 (max wait 1.5 s); Tamil = plain 0.5 s silence timeout
(smart-turn's language list excludes Tamil; `TURN_STOP_TA=smart` overrides).
`TURN_MODE=sarvam` restores Sarvam server-side turns (silence 700 ms, VAD threshold 0.5).
None of these timings is tuned on a real microphone yet.

**ConversationRouter (`conversation_router.py`)** *(rewritten 2026-10-09)*.
- Never waits. The transcript goes to the LLM as soon as it is final.
- Reply style per turn: `style_classifier.py` (Tamil Unicode, a romanized-Tamil word
  list, English word counts; no network) gives `en` / `ta` / `ta_en`; a bare "okay"
  keeps the call's current style. On a change it pushes the matching persona
  (`PERSONA_PROMPTS` in `pipeline.py`) and the TTS language (`ta_en` speaks with
  `TA_EN_TTS_LANGUAGE`, default `ta-IN`).
- Topic: the keyword classifier (about-us / admissions / courses / placements) only sends
  the browser `{"type":"topic"}` so the avatar tile highlights. It does not change the voice.
- Language switching mid-call: when the local VAD reports end of speech, a background
  batch detection runs on that utterance (≥1 s). The result is applied when it arrives
  (it can still land before the LLM request is built, as it did in the first-turn Tamil
  test) and otherwise from the next turn. Tamil script on an `en` call switches at once
  with no API call. Spoken phrases ("speak Tamil", "in English") also switch. A switch
  sends live STT / persona / TTS-language settings-update frames (no reconnect) and does
  NOT touch the voice. Known cost: Tamil spoken to an English-locked STT can arrive as a
  fluent wrong English sentence, so a Tamil first sentence may be answered from bad text.
- `maybe_auto_switch_language` is unused (no caller).

**Language detection (`language_detection.py`):** Sarvam batch STT `POST /speech-to-text`
(`saaras:v4`, `language_code=unknown`), ~0.6–0.8 s. Realtime STT `auto` was tested and found
unreliable. Used for the widget's start-of-call snippet and for mid-call detection.

**Voice (*2026-10-18*).** Cartesia only, one voice for the whole call: `CARTESIA_VOICE_ID`
(today "Janani - Calm Professional", a Tamil voice from Cartesia's library; a Cartesia clone
is just another voice id on the same websocket). Model `CARTESIA_MODEL` (default `sonic-3.6`).
Language follows the reply style: the router sends `en-IN` / `ta-IN` and the service reduces
them to `en` / `ta`; Tanglish is spoken with `ta` (`TA_EN_TTS_LANGUAGE`). Delivery:
`CARTESIA_SPEED` (0.6-1.5), `CARTESIA_VOLUME` (0.5-2.0), `CARTESIA_EMOTION`; unset = the
voice's defaults. Buffering: by default Pipecat sends one sentence at a time with Cartesia's
own buffer off; `CARTESIA_TEXT_AGGREGATION=token` and `CARTESIA_MAX_BUFFER_DELAY_MS` exist for
A/B tests. Measured on scripted calls (2026-10-13/18): first audio 0.06-0.20 s after the reply
text, against 1.4-2.8 s for the old Sarvam cloned voice; end of speech to first audio median
about 2.1 s, so the 0.7 s target is still missed (turn detection and the answer step). There
is no backup voice: if Cartesia fails for good mid-call (key, credit, outage) the call has
no voice; short network blips are retried by the service. Not yet judged by ear.
`greeting_cache.py` pre-renders each greeting through Cartesia's `/tts/bytes` (keyed by voice,
model, delivery settings, language and text) and plays it instantly through
`GreetingPlayer`; falls back to live TTS and renders for the next call.
`make_cartesia_samples.py` writes a small listening page (`voice_samples/cartesia/`).

**Other:** `speech_text_filter.py` (strips markdown symbols, pronunciation table, applied
as a TTS text transform), `raw_pcm_serializer.py` (binary PCM in/out; JSON for `topic` and
`UserStartedSpeaking` on interruption), `conversation_logger.py` (transcript rewritten
whenever the context grows; one mixed mono `audio.wav`; same layout and 90-day prune),
`latency_metrics.py` (`[latency]` log lines), `scenario_test.py` (its scripted visitor is
still voiced by Sarvam TTS; that is test tooling, not the bot), `make_cartesia_samples.py`.

## 4. widget (`widget/index.html`, single file, vanilla JS)

- **Typed chat:** `fetch` to `/widget/chat` with the full history and a per-tab
  `session_id`. Widget wording is English only; the backend answers in the language of
  the message. No manual language toggle and no client-side language detection.
- **Voice:** "Let's Talk" → `getUserMedia` (echo cancel / noise suppression on) → opens
  `/voice/en` straight away; the in-call `ConversationRouter` switches to Tamil from the
  visitor's turns. *(Updated 2026-10-08)* The pre-connect step (record ~1.5 s, 5 s timeout,
  POST to `/detect-language`, open `/voice/en` or `/voice/ta`, replay the buffered snippet)
  is still in the widget but switched off by `DETECT_LANGUAGE_BEFORE_CONNECT = false`.
  Mic capture: AudioWorklet (~20 ms blocks), ScriptProcessor fallback, downsampled to
  PCM16 16 kHz. Playback: gapless scheduled 24 kHz chunks; `UserStartedSpeaking` stops
  queued audio (barge-in). The `AudioContext` is created synchronously in the click handler.
- **Topic tiles:** typed replies are classified client-side by keywords; during voice the
  server's `topic` message drives the highlight. The `ConversationText` / `AgentThinking`
  branches are dead code from the Deepgram era.
- **Dev wiring:** URLs are hard-coded to `localhost:8000` / `localhost:8001`; they must
  become configurable at deployment (Phase 12).

## 5. Configuration

`rag-backend/.env`: optional `EMBEDDING_PROVIDER` (`sarvam` default since 2026-12-18, or `azure` as fallback; the
Azure settings below are only needed while it is `azure`), `SARVAM_API_KEY`, `RAG_BACKEND_AUTH_KEY`, `AZURE_OPENAI_API_KEY`,
`AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_VERSION`, `AZURE_OPENAI_EMBEDDING_DEPLOYMENT`,
`WIDGET_ALLOWED_ORIGINS`, `GOOGLE_SERVICE_ACCOUNT_JSON`, `LEADS_SHEET_ID`, optional
`KNOWLEDGE_SHEET_ID`. `voice-pipeline/.env`: `SARVAM_API_KEY`, `RAG_BACKEND_PUBLIC_URL`,
`RAG_BACKEND_AUTH_KEY`, `CARTESIA_API_KEY` (the local file spells it `CARTESIAN_API_KEY`;
both are read), `CARTESIA_VOICE_ID`, optional `CARTESIA_MODEL`, `CARTESIA_SPEED`,
`CARTESIA_VOLUME`, `CARTESIA_EMOTION`, `CARTESIA_TEXT_AGGREGATION`,
`CARTESIA_MAX_BUFFER_DELAY_MS`, `TTS_STOP_FRAME_TIMEOUT_SECS`, `TURN_MODE`, `TURN_STOP_TA`,
`BARGE_IN_SUSTAIN_SECS`, `TURN_SILENCE_TIMEOUT_SECS`, `SMART_TURN_MAX_WAIT_SECS`,
`STT_SEGMENT_SILENCE_MS`. No Deepgram key and no `AZURE_OPENAI_DEPLOYMENT` remain.

## 6. Known gaps (not code defects, verification still owed)

- No real-microphone verification of barge-in feel, turn-taking timings, voice choice, or detection accuracy.
- Tamil keywords, style rules and switch phrases are first-pass, not native-speaker checked.
- `sensitive_topics.md` still holds placeholder text pending admissions wording.
- Sentiment labels not validated against hand labels.
- Not deployed; dev uses localhost / ngrok.

## When Sarvam refuses (added 2026-12-14)

Limits checked against Sarvam's docs and the college's Pay As You Go plan: speech-to-text 150 requests a
minute, Sarvam 105B chat 60 a minute (the real ceiling; Pro is 200), and the streaming limiter reacts to how
fast new connections open, not how many are held (burst rejects close with code 1003). Website voice
sessions are capped by `VOICE_MAX_SESSIONS` (10 set on 2026-12-14). What the code does on a refusal:

- **Chat (rag-backend):** the OpenAI SDK retries 429/503/connection errors twice (`max_retries=2`). After
  that the voice stream carries a spoken apology and ends with `[DONE]` (it used to end with nothing, so the
  caller heard silence); typed chat returns the apology as the reply. A 402 (credits used up) is logged as an
  ERROR saying to add credits. A stream that breaks part-way keeps the words already sent. The Tamil and
  Tanglish apology lines are not yet reviewed by a native speaker.
- **Language check (`language_detection.py`):** 8 s timeout, one retry after a 429/503 (honours Retry-After up
  to 2 s), no retry on 402; any failure means "could not tell" and the call stays on its language.
- **Streaming speech-to-text (`resilient_stt.py`):** random 0-0.3 s wait before each new connection, up to 3
  connection attempts, and an `on_stt_failed` event if it cannot open or Sarvam closes it within 3 s. The
  website pipeline then closes the call with code 4429 "busy" (the widget says "Voice chat is busy right
  now"). Settings: `SARVAM_STT_CONNECT_ATTEMPTS`, `SARVAM_STT_CONNECT_JITTER_S`.
- Checked with simulated 429/503/402/connection errors and a local server (tests `test_llm_failures.py`,
  `test_sarvam_failures.py`). **Not checked against a real Sarvam rejection** (1003): that needs a real burst
  of calls.
