# Admin dashboard and production hosting: plan

Written 2026-12-14 for Prakash. Status: **phases 2 and 3 built 2026-12-14 (see section 9); phases 1, 4 (polish), 5 and 6 not started.** It replaces "the `/test` page
behind a shared password on the Azure VM" with something the college's staff can safely use,
and covers moving the services to Railway or Render.

Decisions already made (Prakash, 2026-12-14): Azure stays the test server for now; production
runs on Render or Railway; the Sarvam plan stays Pay As You Go (60 chat requests a minute, so
`VOICE_MAX_SESSIONS=10`); the Cartesia plan is Scale (15 voices at once); no privacy line on the
college site; no low-credit alert; the cloned voice's consent is given.

## 1. What the dashboard is for

College staff (admissions, management) should be able to, without the developer:

| Need | Exists today? |
|---|---|
| Listen to and read phone calls (recordings, transcripts) | Yes: `/test`, from the call folders |
| Read website voice and typed-chat conversations | **No.** Logged to disk, not shown anywhere |
| See leads captured (name, phone, course) | **No.** Only in a Google Sheet |
| Analytics and sentiment (phone and website) | Phone: yes (`/test`). Website: an HTML report file, not in the page |
| Start and stop outbound campaigns, manage the do-not-call list | Yes: `/test` |
| Records lookup answers (marks and attendance) | Behind the bot; no view of what was asked |
| Sign in as a named person, with a role | **No.** One shared password in nginx |

## 2. What exists today (`ACT-Calling-Agent/phone-agent`)

`server.py` serves `/test` and about 20 `/test/api/...` routes: calls (list, detail, audio),
campaigns (create, cancel, cohorts, stops), recipients (parse, validate, sheet, sample), do-not-call
(list, add, remove), attempts, analytics, sentiment (status, update, report), ringing (list,
decline), and `/test/ws` (the browser call). The UI is `static/test.html`, `campaigns.js`,
`analytics.js` (about 2,200 lines). **Its only protection is nginx's password.** On Render or
Railway there is no nginx, so this protection disappears unless the app does it itself.

Where the data lives, and who reads it:

| Data | Written by | Read by |
|---|---|---|
| Call folders (`voice-pipeline/logs/<date>/<id>/`: transcript, `audio.wav`, `call_meta.json`) | voice-pipeline (website and phone) | phone-agent `/test`, rag-backend sentiment report |
| Typed-chat transcripts (`rag-backend/logs/`) | rag-backend | rag-backend sentiment report |
| Sentiment reports (`rag-backend/reports/`) | rag-backend | rag-backend |
| `phone-agent/data/campaigns.db` (SQLite: campaigns, lead numbers, do-not-call) | phone-agent | phone-agent |
| `erp-lookup/erp.db` (SQLite: student records) | erp-lookup | erp-lookup |
| Leads | rag-backend | Google Sheet |

## 3. The problem that shapes everything: a shared disk

Today these services share one filesystem on the VM. **On Railway a volume attaches to one
service only** (each service gets a single volume; Railway docs). Render's disks are also
per service (the sharing rule is from forum and secondary sources, not confirmed in Render's own docs;
check its "Disk limitations" section before relying on either point). So the same layout does not
carry over. Two ways forward:

- **A. One service, one volume (recommended for v1).** One container runs rag-backend,
  voice-pipeline, phone-agent and erp-lookup under a small process supervisor, with one volume
  mounted for logs, reports and the SQLite files. Nothing in the code changes about where files
  live. Cost: the services scale and restart together, and a deploy restarts all of them.
- **B. Separate services and shared storage.** Call recordings and transcripts go to object
  storage (S3 or Cloudflare R2), the databases move to Postgres, and each service becomes its own
  deploy. It scales and deploys independently, and is a real rewrite of how logs, the
  sentiment job and the dashboard read data.

Take **A** for launch. Revisit **B** only if traffic outgrows one machine.

## 4. Render or Railway

Both run always-on services, long websockets, and a volume or disk, and both have a Singapore
region (neither has India; Azure Central India is closer to the college). They are close; the
differences I could verify:

- **Railway:** usage-based billing (Hobby plan listed at $5 a month including $5 of usage); volumes about $0.15 a GB a
  month; one volume per service. Quick to set up multi-service projects.
- **Render:** fixed instance prices, predictable bills; disks attach to paid services only. A
  secondary source says a disk turns off zero-downtime deploys (each deploy restarts the service).

**Start with Railway**, run the single container there for a trial, and keep Render as the fallback.
The deciding checks, which no document answers and only a trial does:

1. A **15-minute voice call survives** (our call cap) without the platform dropping the websocket.
2. **Latency from Singapore:** the `[latency]` lines on real calls against the Azure numbers.
3. **Real monthly cost** with the CPU the voice models use.

Deploy at night: with a volume, a deploy restarts the service and ends any call in progress.

Vercel is not an option for the backend (websocket duration limits, no disk, no always-on worker)
and is only worth considering for a separate dashboard front end (phase 6).

## 5. Dashboard design

**Where it lives.** Serve the dashboard from the same service as its API (same address), at
`/admin`, replacing `/test`. One address means a simple session cookie, no cross-site settings,
and nothing for the browser to be tricked into sending elsewhere. A separate site on Vercel is
an optional later step, not a launch need. The code goes in `ACT-Calling-Agent` next to the
current `/test` UI (decision to confirm: it is the same repo that already serves it).

**Signing in.** Two options; choose with the college:
- *Sign in with the college's Google or Microsoft work account* (OIDC), limited to named
  addresses. No passwords for us to store or reset. **Preferred, if the college has such accounts.**
- *Own accounts:* a username and password per person, passwords stored hashed (argon2 or
  bcrypt), a signed session cookie (HttpOnly, Secure, SameSite=Strict), login attempts limited.

**Roles (to confirm):**
- *Admin:* everything, including starting campaigns and managing accounts and the do-not-call list.
- *Viewer (admissions staff):* leads, transcripts, analytics. No campaigns.
- Calls and recordings where a student's marks or attendance were read out contain student
  records: restrict to Admin, or hide the records turns from Viewers.

**Audit log.** Record who signed in, who played or downloaded a recording, who started or
cancelled a campaign, who changed the do-not-call list. Kept 90 days like the logs.

**Safety.** The `/test` routes are removed from the public server when `/admin` ships
(`ENABLE_TEST_PAGE=0`); every `/admin/api` route checks the session; recording and transcript
URLs need the session too (no guessable public links); the browser test call (`/test/ws`)
becomes an admin-only tool.

## 6. Phases

| Phase | Work | Done when |
|---|---|---|
| 0 | Confirm: who signs in and how, roles, where the code lives, whether student data may sit in a Singapore region | Prakash answers section 8 |
| 1 | Single-container deploy on Railway: supervisor, one volume, secrets, health check, domain and HTTPS, `WIDGET_ALLOWED_ORIGINS`, `VOICE_MAX_SESSIONS=10`, backup of the volume, framing rule and visitor-address header handled in the app | A real website call (15 min) and a typed chat work from the WordPress page through the new host |
| 2 | Sign-in, roles, session, audit log; move `/test` to `/admin`; switch `/test` off | Only a named, signed-in person can reach any call, recording or campaign |
| 3 | Website panels: typed-chat and voice conversations (list, transcript, audio), leads (mirrored from the Google Sheet), sentiment and analytics for the website channels | Staff can answer "what did visitors ask yesterday and who left a number" without the developer |
| 4 | Campaigns and do-not-call polish: roles, confirmation before starting, consent and DLT checks before any real dialling | Gated until the real phone number and DLT registration exist |
| 5 | Operations: nightly backup of the volume (calls, `campaigns.db`, `erp.db`), 90-day pruning check, a usage page linking Sarvam's and Cartesia's own dashboards, a deploy runbook | A restore from backup has been tried once |
| 6 | Optional: a branded front end on Vercel calling the same API | Only if the college asks |

Phases 1 and 2 are the launch blockers. Phase 3 is what makes the dashboard worth having for
the website bot.

## 7. Risks

- **Student records on a new host.** `erp.db` and recordings that include marks move from the
  Azure Central India VM to a Singapore region. The college has accepted Sarvam and Cartesia
  seeing student data, but moving the stored copy abroad is a separate fact to put to them.
- **Deploys end calls** (one service, one volume). Schedule at night; a later split (option B) fixes it.
- **Backups.** A volume is not a backup. Phase 5 must exist before real student data is stored there.
- **15-minute websockets** are unverified on both platforms.
- **The dashboard is the most sensitive page we run.** It exposes recordings with student information
  and can place phone calls. Phase 2 must land before any real data or the phone line.

## 8. Questions for Prakash (answered 2026-12-14)

1. **Who signs in:** college staff, with Google (Gmail) accounts. Built as Google sign-in against a named allow-list.
2. **Roles:** only college staff get in. Built as two roles, *administrator* and *staff*, both on the allow-list;
   everyone else is refused. Staff look at everything; administrators also run campaigns, edit the do-not-call
   list, update sentiment, open the audit log and use the browser test call. **Open:** calls where a student's
   marks or attendance were read out contain that student's private details. As built, every allowed staff
   member can open them and every play is audited; a setting to hide them from plain staff is a small later change.
3. **Student data in Singapore:** acceptable.
4. **Where the code lives:** `ACT-Calling-Agent` (it stays next to the existing `/test` page).
5. **Leads:** both. Each lead goes to the Google Sheet and to a copy on the server (`rag-backend/data/leads.db`).
   Leads captured before 2026-12-14 are only in the Sheet and do not appear in the dashboard.

Also decided: everything runs in one container; Azure for now, Railway after deploying; roles, the audit log and the
website panels are wanted.

## 9. What was built on 2026-12-14 (phases 2 and 3)

All in `ACT-Calling-Agent/phone-agent` unless noted. Checked with automated tests (80 phone-agent, 55 backend) and by
viewing the pages locally with sample data. **Not checked:** the real Google sign-in (needs a Google client id, see
`deploy/AZURE.md`), and anything on the Azure server.

- **Sign-in** (`admin_auth.py`, `admin_accounts.py`): **email and password** (added the same day at Prakash's request) and
  **Google**, either or both. Passwords are salted scrypt hashes; an administrator adds people in the Staff tab with a
  first password they must change at first sign-in; five wrong passwords lock an account for 15 minutes; the first
  administrator is made with `manage_admin.py`. Google ID tokens are verified server-side against `ADMIN_ALLOWED_EMAILS`
  (or a matching password account). Signed session cookie (HttpOnly, SameSite=Strict, 8 hours), access re-checked on
  every request (disabling someone ends their session at once), attempts limited per address, cross-site POSTs refused.
- **Audit log** (`admin_audit.py`): sign-ins and refusals, transcripts and recordings opened, leads viewed or exported,
  every change; 90 days; viewable by administrators.
- **`/admin`** replaces `/test` for staff: the same page and routes, behind sign-in, with the old `/test` kept for the
  test server only (`ENABLE_TEST_PAGE`). Mutating routes are administrator-only.
- **Website panels** (`admin_data.py`, `static/admin.js`): website chats and website voice calls (list, transcript,
  recording) and leads (search, CSV). They reuse the existing call-details drawer.
- **Leads copy** (`rag-backend/leads.py`): every lead is also stored in `leads.db`, even when the Sheet write fails.
- **Config:** `deploy/nginx/*.conf` forward `/admin`; `deploy/AZURE.md` has the set-up steps.

**Still to do:** phase 1 (the Railway container), phase 4 polish (confirm-before-start, DLT checks), phase 5 (backups,
restore test), a website-only analytics view, a view of what visitors asked the records lookup, importing old leads
from the Sheet, and the Tamil/Tanglish apology lines review.
