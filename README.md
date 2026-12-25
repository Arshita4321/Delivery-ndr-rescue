# Dellivery NDR Rescue

A system that follows up with customers after failed COD deliveries, understands their reply in English, Hinglish, Hindi, or Tamil, checks delivery rules in Python before making changes, and updates Dellivery's TMS safely without duplicate writes. It also includes an ops dashboard where staff can track shipments and take over a chat anytime.

Built for the Dellivery Forward Deployed Engineer 5-day challenge.

## Live Demo

- Frontend: https://delivery-ndr-rescue-1.onrender.com/
- Backend: https://delivery-ndr-rescue-z555.onrender.com
- Health check: https://delivery-ndr-rescue-z555.onrender.com/health

Note: The backend runs on Render's free tier, so the first request after it goes to sleep can take 30-60 seconds.

## Tech Stack & Docs

- Backend: Python 3.13, FastAPI, SQLAlchemy 2.0, `psycopg` v3, HTTPX, Pytest
- Database: Neon PostgreSQL in deployment (SQLite for local tests and evals)
- Frontend: React, Vite, Tailwind CSS, Axios, Lucide React, Recharts
- Docs: [ARCHITECTURE.md](ARCHITECTURE.md) (diagram, database tables, trade-offs), [docs/discovery.md](docs/discovery.md) (discovery note), [docs/EXPLAINED.md](docs/EXPLAINED.md) (plain-English walkthrough)

## Local Setup

### Backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload --port 8000
```

Tables are created automatically when the app starts. Update `backend/.env` with your `TMS_API_KEY`, `DATABASE_URL` (Neon Postgres or SQLite fallback), and optional `LLM_API_KEY`.

### Frontend

```powershell
cd frontend
npm install
copy .env.example .env
npm run dev
```

Open `http://localhost:5173`. Leave `VITE_API_URL` empty locally so Vite proxies `/api` requests to the backend on port 8000.

## Environment Files

- [backend/.env.example](backend/.env.example): `TMS_BASE_URL`, `TMS_API_KEY`, `DATABASE_URL`, `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, `ENABLE_EVAL_ENDPOINTS`, `EVAL_API_TOKEN`, `OPS_API_KEY`, and worker settings.
- [frontend/.env.example](frontend/.env.example): `VITE_API_URL` (set to your deployed backend URL in production).

Real `.env`, `.env.local`, and `.neon` files are gitignored.

## Test Logins & Access

There is no login screen in this pilot. Open the ops console or customer chat directly. For human takeover in the dashboard, enter any display name (for example, `Fatima`).

- Eval endpoints are enabled when `ENABLE_EVAL_ENDPOINTS=true`. If `EVAL_API_TOKEN` is set, send it in the `X-Eval-Token` header.
- To create your own TMS sandbox API key:

```powershell
Invoke-RestMethod -Method Post -Uri "https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants" `
  -ContentType "application/json" -Body '{"name":"my-pilot"}'
```

## Feature Status

| Area | Status | Notes |
| --- | --- | --- |
| Discovery note (M1) | Done | [docs/discovery.md](docs/discovery.md) |
| TMS client (M2) | Done | Rate limit (30/min per key), `429 Retry-After`, `5xx` backoff, pagination, `Idempotency-Key`, read-back reconciliation |
| NDR chat flows (M3) | Done | 5 flows, 4 languages, confirmation turn, IST date and no-Sunday checks, pincode serviceability, 1 reminder then ops handoff |
| Idempotent write-back & timeline (M4) | Done | Every action is logged per shipment; uncertain writes stay pending until reconciled |
| Ops console & customer chat (M5) | Done / Simulated | Dashboard, filters, charts, timeline, and human takeover are live. The customer chat tab simulates WhatsApp in the browser |
| Privacy & safety guards (M6) | Done | Masks PII before LLM calls/logs, handles `STOP` opt-out, blocks prompt injection and discount/refund promises |
| Eval harness (G1) | Done | 300-conversation run in [Tests & Eval Harness](#tests--eval-harness): 83.33% raw (250/250 on non-Sunday days), 0 policy violations, ₹0.00/rescue in fallback mode |
| Per-brand config (G2) | Partial | `GET /api/brands` and `PUT /api/brands` save tone, allowed actions, and languages; runtime enforces tone and allowed actions (not languages yet) |
| Hosted Postgres database | Done | Connected to Neon PostgreSQL; URL normalization and `pool_pre_ping` in [backend/app/models/database.py](backend/app/models/database.py) |
| Operator auth / login | Not built | Left out of scope for the pilot (`OPS_API_KEY` is kept in config for later) |
| Live WhatsApp & payments | Simulated | No Meta WhatsApp API or live checkout gateway; prepaid links come from the TMS |

## Required Eval Endpoints

Implemented in [backend/app/api/evaluation.py](backend/app/api/evaluation.py):

- `POST /api/eval/conversations`
  - Request: `{"awb": "...", "tms_api_key": "..."}`
  - Response: `{"conversation_id": "...", "messages": [{"text": "..."}]}`
- `POST /api/eval/conversations/{conversation_id}/messages`
  - Request: `{"text": "..."}`
  - Response: `{"messages": [{"text": "..."}]}`

Note: the extractor uses JSON mode (`response_format={"type": "json_object"}`) with a rule-based fallback rather than OpenAI function-calling tools.

## Tests & Eval Harness

```powershell
cd backend
.venv\Scripts\python.exe -m pytest -v
.venv\Scripts\python.exe eval_harness.py <path-to-sample_conversations.jsonl>
```

All 18 backend tests pass (`test_tms`, `test_conversation`, `test_privacy_and_state`, `test_api_e2e`).

### Eval Results (300 sample conversations, rule-based fallback mode)

Run on Friday, Dec 25, 2026 (`LLM_API_KEY` not set, so the fallback rules handled extraction at ₹0.00 LLM cost):

| Metric | Result |
| --- | --- |
| Outcome accuracy (raw) | 83.33% (250/300) |
| Non-Sunday outcome accuracy | 100% (250/250) |
| Field accuracy | 67.11% |
| Language accuracy | 92.33% |
| Pincode rejection accuracy | 11/11 |
| Policy violations | 0 |
| Rescued shipments | 133 |
| LLM cost per rescued shipment | ₹0.00 (fallback mode; live LLM cost is tracked per conversation via token usage when `LLM_API_KEY` is set) |

Note on the 50 misses: all 50 were `reattempt` samples with `day_offset: 2` ("day after tomorrow"). Because the eval ran on a Friday (Dec 25, 2026), +2 days landed on Sunday (Dec 27, 2026), and the no-Sunday rule intentionally rejected them. Every other action scored 100% (`address_update` 55/55, `prepaid` 31/31, `rto` 26/26, `no_reply` 21/21, `close_politely` 20/20, `redirect` 18/18, `no_promise` 17/17, `opt_out` 15/15, and `reattempt` 47/47 for +1 day).

## Deployment

Deployed on Render (free tier) using Neon PostgreSQL:

- Backend web service (`rootDir: backend`): Python `3.13.4` (pinned in `backend/.python-version`), build `pip install -r requirements.txt`, start `uvicorn app.main:app --host 0.0.0.0 --port $PORT`. Set `DATABASE_URL`, `TMS_API_KEY`, `LLM_API_KEY`, `LLM_BASE_URL` (e.g. `https://api.groq.com/openai/v1`), `LLM_MODEL`, and `ENABLE_EVAL_ENDPOINTS=true`.
- Frontend static site (`rootDir: frontend`): build `npm install && npm run build`, publish `dist`, with `VITE_API_URL` set to the backend URL and a `/* -> /index.html` rewrite rule.

`render.yaml` is also included as a reference Blueprint. Note that Render may ask for payment details if a Blueprint defaults to a paid plan, so the live app was deployed directly as free services.

## AI Usage Log

I used an AI coding assistant (Antigravity / Gemini) during development alongside manual testing and edits:

- Used it to draft parts of the FastAPI backend, React dashboard UI, SQLAlchemy models, docs, and Neon Postgres setup.
- Reviewed the generated code, fixed edge cases (like Tamil landmark parsing, clean test DB teardown, and Python 3.13 pinning for Render), and checked the repo for leaked secrets before pushing.
- Verified core flows with `pytest`, live Render deploys, and incognito/private browser testing.
- At runtime, the app calls an OpenAI-compatible LLM (Groq/OpenAI, configurable via env vars) only to extract intent, language, and slot details from PII-masked messages. Python code handles all validation, safety rules, confirmations, and TMS writes.
