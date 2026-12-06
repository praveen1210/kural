# Kural குரல்

A voice agent for construction site supervisors, in Tamil, English, Hindi and Telugu. One spoken update
becomes verified records: material receipts checked against the PO, progress with pending work, safety
incidents and resource requests, with mandatory site-engineer approval for safety logs.

What it does:

- **Supervisor app (`/`)**: talk or type; Kural asks for missing details (PO number, supplier, pending work)
  before saving, corrects mistakes ("actually 65, not 50"), reads challan and hazard photos with Gemini,
  answers "what happened to my request?", and stops on "stop / நிறுத்து / bas / aapu".
- **Engineer desk (`/engineer`)**: decisions sorted by urgency with a critical-incident alert; Approve and
  Reject are the engineer's taps only (a rejection needs a reason, translated into the supervisor's
  language). "Ask Kural" reads items, opens them on screen, drafts a rejection reason and replies to
  supervisors, but can never approve or reject.
- **End-of-day report (`/report`)** in English and Tamil, and **pilot metrics (`/metrics`)**: latency under
  site noise, first-time-right records and decision times next to the site's own "before Kural" baseline.
- **Noise handling**: a noise gate on the phone sends true silence after speech, so Gemini detects the end of
  a sentence at once even under drilling or mixer noise.
- **Models**: `gemini-3.8-live` for voice (falls back to `gemini-live-2.5-flash-native-audio`), `gemini-3.8-flash`
  for translation, photos and the report (falls back through newer models and the global region).

Team **Tamizhan Techies** · Build with Google Gemini Hackathon 2026

```
Supervisor phone ──WebSocket──► Cloud Run (FastAPI) ──► Gemini Live API (native audio, Vertex AI)
   (PWA, mic)       PCM audio        │  function calls ▲
                                     ▼                 │
                               Tools (tools.py) ──► Firestore
                                     │
Site engineer ◄── /engineer approvals page      Gemini Enterprise ◄── ADK agent (agent.py)
```

## Project layout

| Path | What it is |
|---|---|
| `backend/app/main.py` | FastAPI server: voice WebSocket, approvals API, serves the frontend |
| `backend/app/live_bridge.py` | Browser ⇄ Gemini Live API bridge, runs tool calls, measures latency |
| `backend/app/tools.py` | The only code that writes records. Safety incidents are always `pending_approval` |
| `backend/app/prompts.py` | Kural's voice instructions (Tamil / Tanglish behaviour) |
| `backend/app/store.py` | In-memory store (local, eval) or Firestore (Cloud Run) |
| `backend/app/agent.py` | ADK agent for engineers and PMs, to register in Gemini Enterprise |
| `backend/app/fake_live.py` | Scripted stand-in for Gemini Live, to rehearse with no credits |
| `frontend/` | Supervisor app (`/`), engineer desk (`/engineer`), report (`/report`), metrics (`/metrics`) |
| `eval/` | Eval harness: clips + site noise → intent, action accuracy, latency |
| `backend/app/metrics.py` | Pilot metrics: latency under noise, accuracy, decision times, site baseline |
| `backend/app/translate.py`, `genai_text.py` | Engineer → supervisor translation; one resilient path to Gemini text models |
| `backend/tests/` | 67 tests, including "voice can never approve a safety incident" |

## 1. Run locally with no credits (fake mode)

PowerShell, from `P:\Development\Kural`:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements-dev.txt
copy .env.example .env          # then edit: KURAL_FAKE_LIVE=1, ENGINEER_TOKEN=<anything>

cd backend
python -m pytest -q             # should print: 16 passed
python -m uvicorn app.main:app --port 8080 --reload
```

Open http://localhost:8080 (supervisor) and http://localhost:8080/engineer (engineer).
In fake mode, speak or type anything: Kural replays the demo sentence, saves three records and
puts two items in the engineer's queue.

## 2. Run with real Gemini Live

1. Redeem the hackathon credit and set a **budget alert at about $80** in Billing.
2. Enable the APIs and sign in:

```powershell
gcloud auth login
gcloud auth application-default login
gcloud config set project <PROJECT_ID>
gcloud services enable aiplatform.googleapis.com run.googleapis.com firestore.googleapis.com cloudbuild.googleapis.com
```

3. In `.env`: `GOOGLE_CLOUD_PROJECT=<PROJECT_ID>`, `KURAL_FAKE_LIVE=0`. Restart uvicorn.
4. The browser needs microphone access: `localhost` works over http; a phone needs the https Cloud Run URL.

**Model note:** `gemini-live-2.5-flash-native-audio` is GA, but Google lists its discontinuation for
13 Dec 2026, before the 18–19 Dec finale. Check the Vertex AI model list and update `GEMINI_LIVE_MODEL`.

## 3. Deploy to Cloud Run

One command, from `P:\Development\Kural` (safe to re-run; re-running ships a new version):

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy.ps1
```

It enables the APIs, creates the Firestore database (Mumbai), grants the service account the roles it
needs (Vertex AI, Firestore, Cloud Build), copies your Gemini/voice settings from `.env`, and deploys with
`--max-instances 1` (live approval notices always arrive; spending stays inside the credit). It prints the
public https URL and the engineer token. A short local token (`demo123`) is replaced by a random one.

Latency tip: the Live model runs in US/EU regions, so audio crosses from India once either way.
Measure with the eval harness before choosing; if it is too slow, try `$REGION = "us-central1"` in the script.

## 4. Gemini Enterprise (the second front door)

`backend/kural_agent` wraps `app/agent.py` for ADK. Install it in a **separate venv**
(`pip install -r backend\requirements-agent.txt`), because google-adk pins its own google-genai
version. Then test it locally with `adk web` from `backend/`.
Then deploy it to Vertex AI Agent Engine and register it in your Gemini Enterprise app, so engineers
can ask "show pending approvals" or "cement stock across blocks" in chat. Follow Google's current
guide for registering an ADK agent hosted on Agent Engine; the steps change often.

## 5. Eval harness

See `eval/README.md`. Record the clips and real site noise, then run with `--noise --ptt` to get
the sub-second-under-noise numbers the judges asked for.

## Safety rules enforced in code

- `raise_incident` always creates `pending_approval`; the voice model has no approval tool.
- Only `/api/approvals/{id}/decision` with the engineer token can approve, and every decision is audited.
- Unknown severity is treated as `major`; `critical` returns an instruction to call 108 first.
- All data is synthetic. No real company data.

## Before the demo: known gaps

- The engineer token is demo-grade auth. A real pilot needs Google sign-in or IAP.
- `search_sop` is keyword search over 4 sample SOPs; swap in a Gemini Enterprise / Vertex AI Search data store.
- Google Chat approval cards are not wired yet; the `/engineer` page covers approvals for the demo.
