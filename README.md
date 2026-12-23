# Dellivery NDR Rescue

AI-powered NDR (Non-Delivery Report) rescue system built for the Dellivery Forward Deployed Engineer 5-day challenge.

Reaches customers after failed COD deliveries across **English, Hinglish, Hindi, and Tamil**, validates every action deterministically in Python, writes outcomes back to Dellivery's TMS **idempotently** (with lost-response reconciliation), and gives the operations desk a live dashboard with human takeover and full shipment timelines.

---

## Architecture

```text
TMS Sandbox (paginated polling, 30 req/min, retries + backoff)
        ↓
SQLAlchemy DB (Shipments, NDRs, Conversations, Messages, Idempotency, Jobs, Timeline)
        ↓
Conversation Orchestrator + Deterministic State Machine
  ├── Privacy/Safety Guards (PII masking, STOP opt-out, no-promise guard, injection guard)
  ├── Multilingual Extractor (LLM JSON w/ rule-based fallback)
  └── Rule Validators (IST today..+3 days, no Sundays, TMS pincode serviceability)
        ↓
Idempotent TMS Write-Back (Idempotency-Key + read-back reconciliation on timeout/5xx)
        ↓
FastAPI API  →  React Ops Console & Simulated WhatsApp Customer Chat
```

- **Backend:** Python 3.13, FastAPI, Pydantic, SQLAlchemy (SQLite pilot, PostgreSQL-ready), HTTPX, Pytest
- **Frontend:** React, Vite, Tailwind CSS, Axios, Lucide React, Recharts
- **Discovery Doc:** [docs/discovery.md](docs/discovery.md)

---

## Requirements Covered

| ID | Feature | Where |
| --- | --- | --- |
| **M1** | Discovery note (max 2 pages, grounded in brief & kickoff) | `docs/discovery.md` |
| **M2** | TMS client: per-key 30/min limiter, `429 Retry-After`, `5xx` backoff, pagination, `Idempotency-Key`, lost-response reconciliation | `backend/app/services/tms.py` |
| **M3** | All 5 NDR flows, 4 languages, confirmation turn, pincode check, IST/Sunday rules, 1 reminder then ops, polite abuse/off-topic/no-promise | `backend/app/services/{agent,conversation,validators,scheduler}.py` |
| **M4** | Idempotent TMS write-back + per-shipment event timeline | `backend/app/services/conversation.py`, `backend/app/models/database.py` |
| **M5** | Live Ops console (filters, metrics, Recharts, timeline, human takeover) + simulated WhatsApp chat | `frontend/src/pages/{Dashboard,Conversations,CustomerChat}.jsx` |
| **M6** | PII masking in LLM prompts & logs, no discount/refund promises, `STOP` opt-out enforcement | `backend/app/services/privacy.py` |
| **G1** | Evaluation harness for 300 sample conversations + INR cost per rescued shipment | `backend/eval_harness.py` |
| **G2** | Per-brand configuration (`GET/PUT /api/brands`) | `backend/app/api/shipments.py` |

---

## Required Evaluation Endpoints

Enabled via `ENABLE_EVAL_ENDPOINTS=true` (optional token via `X-Eval-Token` if `EVAL_API_TOKEN` is set):

- **`POST /api/eval/conversations`**
  - Request: `{"awb": "...", "tms_api_key": "..."}`
  - Response: `{"conversation_id": "...", "messages": [{"text": "..."}]}`
- **`POST /api/eval/conversations/{id}/messages`**
  - Request: `{"text": "..."}`
  - Response: `{"messages": [{"text": "..."}]}`

---

## Local Setup

### 1. Backend
```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env   # fill TMS_API_KEY (and optional LLM_API_KEY)
uvicorn app.main:app --reload --port 8000
```

Create your own TMS sandbox key:
```powershell
Invoke-RestMethod -Method Post -Uri "https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants" `
  -ContentType "application/json" -Body '{"name":"my-pilot"}'
```

### 2. Frontend
```powershell
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`. Note that the Customer Chat tab is a **simulation** of a WhatsApp-style chat experience, not a live WhatsApp Business integration.

---

## Running Tests & Eval Harness

```powershell
cd backend
.venv\Scripts\python.exe -m pytest -v
.venv\Scripts\python.exe eval_harness.py <path-to-sample_conversations.jsonl>
```

---

## Deployment (Render)

See `render.yaml` for a ready-to-use Blueprint deploying the FastAPI backend and static React frontend. Set `TMS_API_KEY`, `LLM_API_KEY`, and `ENABLE_EVAL_ENDPOINTS=true` in the Render dashboard environment settings.

### Engineering Trade-Offs (Walkthrough Notes)
- **Polling over webhooks:** Karan noted webhooks drop events, so paginated `GET /v1/ndr` polling with a persistent `SyncCheckpoint` is the source of truth (webhook route also exists for fast ingestion).
- **Hybrid LLM + deterministic rules:** The LLM handles noisy natural language (when `LLM_API_KEY` is configured), while Python *always* enforces opt-out, prompt-injection blocking, discount/refund guards, IST date/Sunday rules, TMS pincode checks, and explicit confirmation before any write.
- **Lost-response safety:** Timeouts and 5xx on writes are treated as `UNCERTAIN`, never as proof of failure. We immediately read `GET /v1/shipments/{awb}` to reconcile, reuse the exact same `Idempotency-Key`, and hold the shipment in `WRITE_PENDING` (not `RESCUED`) until confirmed.
- **SQLite → PostgreSQL:** Using SQLAlchemy 2.0 with explicit foreign keys, unique constraints, and indexes makes swapping `DATABASE_URL` to PostgreSQL a config change.
