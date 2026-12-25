# Dellivery NDR Rescue

AI-powered NDR (Non-Delivery Report) rescue system built for the Dellivery Forward Deployed Engineer 5-day challenge.

Reaches customers after failed COD deliveries across **English, Hinglish, Hindi, and Tamil**, validates every action deterministically in Python, writes outcomes back to Dellivery's TMS **idempotently** (with lost-response reconciliation), and gives the operations desk a live dashboard with human takeover and full shipment timelines.

---

## Live Demo

- **Frontend (Ops Console & Simulated Chat):** https://delivery-ndr-rescue-1.onrender.com/
- **Backend API:** https://delivery-ndr-rescue-z555.onrender.com
- **Backend Health Check:** https://delivery-ndr-rescue-z555.onrender.com/health

*(Render free tier may take ~30–60s to wake up on the first request after inactivity.)*

---

## Architecture

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full Mermaid architecture diagram, 9-table PostgreSQL data model, state machine, and engineering trade-offs.

```text
TMS Sandbox (paginated polling, 30 req/min, retries + backoff)
        ↓
Neon PostgreSQL via SQLAlchemy 2.0 (SQLite used for local tests/eval)
        ↓
Conversation Orchestrator + Deterministic State Machine
  ├── Privacy/Safety Guards (PII masking, STOP opt-out, no-promise guard, injection guard)
  ├── Multilingual Extractor (LLM JSON mode w/ rule-based fallback)
  └── Rule Validators (IST today..+3 days, no Sundays, TMS pincode serviceability)
        ↓
Idempotent TMS Write-Back (Idempotency-Key + read-back reconciliation on timeout/5xx)
        ↓
FastAPI API  →  React Ops Console & Simulated WhatsApp Customer Chat
```

- **Backend:** Python 3.13, FastAPI, Pydantic, SQLAlchemy 2.0, `psycopg` v3, HTTPX, Pytest
- **Database:** Neon PostgreSQL (serverless Postgres for deployment; SQLite fallback for offline tests/eval)
- **Frontend:** React, Vite, Tailwind CSS, Axios, Lucide React, Recharts
- **Discovery Doc:** [docs/discovery.md](docs/discovery.md)
- **Beginner's Guide & Demo Script:** [docs/EXPLAINED.md](docs/EXPLAINED.md) *(plain-English walkthrough, buzzwords, Q&A, 2-minute demo script)*

---

## Feature Status & Requirements Covered

| ID | Feature | Status | Notes / Where |
| --- | --- | --- | --- |
| **M1** | Discovery note (max 2 pages, grounded in brief & kickoff) | Done | [docs/discovery.md](docs/discovery.md) |
| **M2** | TMS client: per-key 30/min limiter, `429 Retry-After`, `5xx` backoff, pagination, `Idempotency-Key`, lost-response reconciliation | Done | [backend/app/services/tms.py](backend/app/services/tms.py) |
| **M3** | All 5 NDR flows, 4 languages, confirmation turn, pincode check, IST/Sunday rules, 1 reminder then ops, polite abuse/off-topic/no-promise | Done | `backend/app/services/{agent,conversation,validators,scheduler}.py` |
| **M4** | Idempotent TMS write-back + per-shipment event timeline | Done | [backend/app/services/conversation.py](backend/app/services/conversation.py), [backend/app/models/database.py](backend/app/models/database.py) |
| **M5** | Live Ops console (filters, metrics, Recharts, timeline, human takeover) + customer chat | Done / Simulated | Ops console is live; Customer Chat tab is a **simulated WhatsApp UI** (not live Meta API). `frontend/src/pages/{Dashboard,Conversations,CustomerChat}.jsx` |
| **M6** | PII masking in LLM prompts & logs, no discount/refund promises, `STOP` opt-out enforcement | Done | [backend/app/services/privacy.py](backend/app/services/privacy.py) |
| **G1** | Evaluation harness for 300 sample conversations + INR cost per rescued shipment | Done | [backend/eval_harness.py](backend/eval_harness.py) |
| **G2** | Per-brand configuration (`GET/PUT /api/brands`) | Done | [backend/app/api/shipments.py](backend/app/api/shipments.py) |
| — | Persistent hosted database (Neon PostgreSQL) | Done | Linked via `neon.ts`; URL normalization & `pool_pre_ping` in [backend/app/models/database.py](backend/app/models/database.py) |
| — | Operator authentication / RBAC | Out of scope (pilot) | No login flow is enforced on ops routes (`OPS_API_KEY` env var is reserved for future auth). |
| — | Live WhatsApp Business API & payment gateway webhooks | Simulated | Chat UI simulates WhatsApp; prepaid flow uses TMS-returned payment links. |

---

## Test Logins & Access

- **Ops Console & Customer Chat:** **No login required** for the pilot demo (open the frontend directly; operator takeover accepts any display name such as `Fatima` or `Ops Desk`).
- **Evaluation Endpoints:** Controlled by `ENABLE_EVAL_ENDPOINTS=true`. If `EVAL_API_TOKEN` is set, pass it via the `X-Eval-Token` header; otherwise no token is required.
- **TMS Sandbox Tenant Key:** Create your own isolated sandbox key via:
  ```powershell
  Invoke-RestMethod -Method Post -Uri "https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants" `
    -ContentType "application/json" -Body '{"name":"my-pilot"}'
  ```

---

## Required Evaluation Endpoints

- **`POST /api/eval/conversations`**
  - Request: `{"awb": "...", "tms_api_key": "..."}`
  - Response: `{"conversation_id": "...", "messages": [{"text": "..."}]}`
- **`POST /api/eval/conversations/{conversation_id}/messages`**
  - Request: `{"text": "..."}`
  - Response: `{"messages": [{"text": "..."}]}`

*(See [backend/app/api/evaluation.py](backend/app/api/evaluation.py). Note: the LLM extractor uses structured JSON mode rather than OpenAI function-calling `tools=[]`.)*

---

## Environment Files

- **Backend:** [backend/.env.example](backend/.env.example) — `TMS_API_KEY`, `DATABASE_URL` (Neon Postgres or SQLite fallback), `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, `ENABLE_EVAL_ENDPOINTS`, `EVAL_API_TOKEN`, `OPS_API_KEY`, worker timings.
- **Frontend:** [frontend/.env.example](frontend/.env.example) — `VITE_API_URL` (point to your deployed backend URL; leave empty locally to use Vite's `/api` proxy).

Never commit real `.env` or `.env.local` files — both are gitignored.

---

## Local Setup

### 1. Backend
```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env   # fill TMS_API_KEY, DATABASE_URL (Neon or SQLite), and optional LLM_API_KEY
uvicorn app.main:app --reload --port 8000
```

Tables are created automatically on startup (`Base.metadata.create_all`).

### 2. Frontend
```powershell
cd frontend
npm install
copy .env.example .env   # optional locally; Vite proxies /api to http://127.0.0.1:8000
npm run dev
```
Open `http://localhost:5173`. The Customer Chat tab is a **simulation** of a WhatsApp-style chat experience, not a live WhatsApp Business integration.

---

## Running Tests & Eval Harness

```powershell
cd backend
.venv\Scripts\python.exe -m pytest -v
.venv\Scripts\python.exe eval_harness.py <path-to-sample_conversations.jsonl>
```

---

## Deployment (Render + Neon)

[render.yaml](render.yaml) is a Blueprint defining both:
1. **`dellivery-ndr-rescue-api`** (Python web service, `rootDir: backend`, health check `/health`)
   - Required env vars in Render dashboard: `DATABASE_URL` (your Neon connection string), `TMS_API_KEY`, `LLM_API_KEY` (optional — rule fallback works without it), `ENABLE_EVAL_ENDPOINTS=true`
2. **`dellivery-ndr-rescue-ui`** (static site, `rootDir: frontend`, publishes `dist`)
   - Required env var in Render dashboard: `VITE_API_URL` set to the deployed backend URL

After deploying, update the **Live Demo** section at the top of this README and test in an incognito window.

---

## AI Usage Log

| Stage | AI Tool / Assistant | How It Was Used | Human Review / Verification |
| --- | --- | --- | --- |
| Discovery & planning | Antigravity (Gemini) | Structured problem discovery, pilot scope, metrics, and risks in [docs/discovery.md](docs/discovery.md) | Grounded against brief & stakeholder requirements; scope cuts reviewed |
| Backend implementation | Antigravity (Gemini) | Scaffolded FastAPI routes, SQLAlchemy models, TMS client with rate limiting & reconciliation, state machine, multilingual rule/LLM extractor, and privacy guards | Validated with `pytest` suite (`test_tms`, `test_conversation`, `test_privacy_and_state`, `test_api_e2e`) and manual edge-case fixes (e.g., Tamil landmark boundary, clean eval DB teardown) |
| Frontend implementation | Antigravity (Gemini) | Built React ops console, Recharts visuals, timeline view, human takeover controls, and simulated WhatsApp chat | Polished charts, IST timestamps, and opt-out UI behavior; verified build with Vite |
| Database & docs | Antigravity (Gemini) | Configured Neon PostgreSQL link (`neon init`), added `psycopg` driver & URL normalization/pooler safety, drafted `ARCHITECTURE.md`, updated `README.md`, and audited repo for secrets | Verified zero secrets in git history, ran test suite, and confirmed Neon table creation |
| Runtime app LLM | OpenAI-compatible API (configurable via `LLM_BASE_URL` / `LLM_MODEL`, e.g., Groq / OpenAI) | Extracts intent, language, date/slot, and address entities from PII-masked customer messages | Never allowed to call TMS directly; Python enforces all rules, opt-out, injection blocking, no-promise checks, and confirmation turns |
