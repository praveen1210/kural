# Kural குரல்

**Your site's voice.** A voice agent for construction site supervisors. A supervisor talks in Tamil, Hindi,
Telugu or English, even over site noise, and Kural turns it into checked site records: deliveries matched
against the PO, work progress with pending work, safety incidents and resource requests. The site engineer
stays in control: only the engineer can approve or reject.

Team **Tamizhan Techies**, Build with Google Gemini Hackathon 2026
(problem statement: Voice-Driven Agentic Workflow Automation).

| | |
|---|---|
| Demo video (2 min) | https://youtu.be/HSDbb4xHaW0 |
| Live prototype, supervisor app | https://kural-2cnpfcyjla-el.a.run.app |
| Engineer dashboard | https://kural-2cnpfcyjla-el.a.run.app/engineer (demo token in the submission) |
| End-of-day report, metrics | `/report`, `/metrics` on the same site |

## What it does

- **Supervisor app (`/`)**: talk or type. Kural asks for anything missing (PO number or supplier, pending
  work) before saving, checks the delivered quantity against the PO, reads delivery challans from a photo,
  corrects mistakes ("actually 65, not 50"), answers "any message from the engineer?", and stops on
  "stop / நிறுத்து / bas / aapu".
- **Engineer dashboard (`/engineer`)**: items sorted by urgency, with an instant alert for critical
  incidents. "Ask Kural" (English) lists pending items, opens one on screen, drafts a rejection reason and
  replies to supervisors, but **can never approve or reject**. A rejection needs a reason, and the
  supervisor hears it in their own language.
- **End-of-day report (`/report`)** in English and Tamil, written by Gemini from the day's records.
- **Pilot metrics (`/metrics`)**: voice latency under site noise, first-time-right records and decision
  times, next to the site's own "before Kural" baseline.

## Answering the judges' feedback

| Feedback | What Kural does |
|---|---|
| Keep site-engineer approval mandatory for safety logs | Every safety incident is saved as `pending_approval`. The voice agents have no approve or reject tool; only the engineer's dashboard can decide, and every decision is audited. Tested in `backend/tests`. |
| Prove sub-second latency under heavy construction noise | Each reply is timed from the end of speech to Kural's first sound and stored with the site's noise level, measured on a separate unprocessed mic track (the browser's noise suppression hides noise from the speech track). First result: **524 ms median under loud noise (−21 dBFS), 75% of replies under 1 second** (small sample; the site pilot will add more). |
| Ground impact metrics in real site-pilot baselines | `/metrics` compares the site's current way (minutes per entry, hours for an incident to reach the engineer, PO checks, sign-offs) with what Kural measures. The baseline is being collected at a real site. |

## How it's built

```
Supervisor phone ──WebSocket──► Cloud Run: FastAPI ──► Gemini 3.8 Live (Vertex AI, native audio)
  browser, mic + camera   PCM      │ function calls ▲
                                   ▼                │
                             Tools (tools.py) ──► Firestore
                                   │
Site engineer ◄── /engineer dashboard + read-only voice agent
                  Gemini 3.8 Flash: translation, challan photos, end-of-day report
```

- **Voice**: `gemini-3.8-live` with function calling (falls back to `gemini-live-2.5-flash-native-audio`).
- **Text and images**: `gemini-3.8-flash` for translating engineer replies, reading challans and the report.
- **Noise**: a noise gate on the phone sends true silence after speech, so Gemini detects the end of a
  sentence quickly under drilling or mixer noise.

## Project layout

| Path | What it is |
|---|---|
| `backend/app/main.py` | FastAPI server: voice WebSockets, approvals, messages, photos, report, metrics |
| `backend/app/live_bridge.py` | Browser ⇄ Gemini Live bridge; runs tool calls; measures latency and noise |
| `backend/app/tools.py` | The only code that writes records. Safety incidents are always `pending_approval` |
| `backend/app/prompts.py` | Kural's instructions for supervisors (4 languages) and for the engineer |
| `backend/app/translate.py`, `genai_text.py` | Translation and a resilient path to Gemini text models |
| `backend/app/photos.py`, `eod.py`, `metrics.py` | Challan photos, end-of-day report, pilot metrics |
| `backend/app/store.py` | Firestore on Cloud Run, in-memory for local runs and tests |
| `backend/app/fake_live.py` | Scripted stand-in for Gemini Live, to run the UI with no credentials |
| `backend/app/agent.py`, `backend/kural_agent/` | Optional ADK agent for Gemini Enterprise (not part of the demo) |
| `frontend/` | Supervisor app, engineer dashboard, report and metrics pages |
| `backend/tests/` | 67 tests, including "the voice agent can never approve a safety incident" |

## Run locally

PowerShell, from the project folder:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements-dev.txt
copy .env.example .env          # set KURAL_FAKE_LIVE=1 to run without Google Cloud

cd backend
python -m pytest -q             # 67 passed
python -m uvicorn app.main:app --port 8080 --reload
```

Open http://localhost:8080 (supervisor) and http://localhost:8080/engineer (engineer).
For real Gemini Live, set `GOOGLE_CLOUD_PROJECT` and `KURAL_FAKE_LIVE=0` in `.env` after
`gcloud auth application-default login`.

## Deploy to Cloud Run

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy.ps1
```

It enables the APIs, creates the Firestore database (Mumbai), grants the service account the roles it needs,
copies the settings from `.env`, and deploys with `--max-instances 1`. It prints the URL and the engineer token.

## Safety rules enforced in code

- `raise_incident` always creates `pending_approval`; the voice agents have no approval tool.
- Only `/api/approvals/{id}/decision` with the engineer token can approve or reject, and a rejection needs a reason.
- Unknown severity is treated as `major`; `critical` tells the supervisor to call 108 first.
- All data in the demo is synthetic.

## Known gaps

- The engineer token is demo-grade auth; a real pilot needs Google sign-in or IAP.
- `search_sop` is keyword search over a few sample SOPs.
- POs are demo data; a pilot would import them from the site's ERP.
