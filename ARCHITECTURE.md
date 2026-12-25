# Architecture — Dellivery NDR Rescue

> **The short version:** When a Cash-on-Delivery (COD) package fails to deliver, this app messages the customer in their own language, figures out what they want (new time, new address, pay online, or cancel), **double-checks every business rule in normal Python code**, and **safely updates Dellivery's shipping system (TMS)** so the order is rescued instead of returned. Operations staff can watch everything and jump in anytime on the dashboard.

---

## 1. How It Works (Big Picture)

```mermaid
flowchart LR
    TMS["Dellivery TMS\n(Shipping System)"]
    Worker["Background Worker\n(Checks for failed deliveries\n& sends reminders)"]
    Chat["Customer Chat &\nOps Dashboard\n(React Web App)"]
    API["FastAPI Backend\n(The Traffic Controller)"]
    Brain["Safety Guards +\nAI Language Helper\n(Understands EN/HI/Hinglish/TA)"]
    Rules["Rule Checker\n(Dates, Sundays, Pincodes)"]
    DB[("Neon PostgreSQL\n(Memory / Database)")]

    TMS <-->|"1. Fetch failed orders\n5. Save updates safely"| Worker
    Chat <-->|"2. Customer messages\n& ops actions"| API
    API --> Brain
    Brain --> Rules
    Rules -->|"3. Ask customer to confirm"| API
    Rules -->|"4. After YES, update TMS"| TMS
    Worker <--> DB
    API <--> DB
```

### Step-by-step: what happens to one failed package?
1. **Find the failed delivery (NDR):** The background worker checks the TMS every minute (polling) and saves new failed deliveries into our database.
2. **Talk to the customer:** Our backend sends an opening message in the shipment's preferred language (or English if none is set), then switches to English, Hinglish, Hindi, or Tamil based on the customer's reply.
3. **Understand safely:**
   - First, simple Python safety checks run (`privacy.py`): hide phone/address before calling any AI, handle `STOP` opt-outs immediately, block trick/injection messages, and block refund/discount promises.
   - Next, the AI helper (`agent.py`) reads the message and extracts structured info (intent, date, time slot, address, pincode). If no AI key is set or the AI API is down, built-in Python rules handle it automatically.
4. **Check the rules & ask to confirm:** Plain Python code (`validators.py`) verifies:
   - Re-delivery date must be **today to +3 days (IST)** and **not a Sunday**.
   - Updated pincode must be **6 digits** and **serviceable** according to the TMS (`GET /v1/pincodes/{pincode}`).
   - We **never** save changes until the customer explicitly says **Yes / Confirm**.
5. **Save safely to the TMS (no duplicates!):**
   - Every save sends a unique `Idempotency-Key` header so retrying never reschedules twice.
   - If the internet drops or the TMS returns `5xx`, we **do not assume it failed**. We read `GET /v1/shipments/{awb}` first to check if the update already went through!
6. **Keep Ops in the loop:** Every message and system event is recorded in the shipment timeline and shows up live on the React Ops Dashboard, where a human agent can take over anytime.

### Which file does what?
- **TMS connector:** [backend/app/services/tms.py](backend/app/services/tms.py) — talks to Dellivery's TMS with rate limiting (30/min), retries, and lost-response checks.
- **Conversation manager:** [backend/app/services/conversation.py](backend/app/services/conversation.py) — runs the chat flow from start to confirmed save.
- **Status rules:** [backend/app/services/state_machine.py](backend/app/services/state_machine.py) — prevents illegal jumps (e.g., reopening an opted-out customer).
- **Safety checks:** [backend/app/services/privacy.py](backend/app/services/privacy.py) — hides PII, enforces `STOP`, blocks fake promises & prompt injection.
- **Language helper:** [backend/app/services/agent.py](backend/app/services/agent.py) — LLM JSON extraction with a safe rule-based fallback.
- **Business rule checker:** [backend/app/services/validators.py](backend/app/services/validators.py) — IST dates, no Sundays, pincode format & serviceability.
- **Background worker:** [backend/app/services/scheduler.py](backend/app/services/scheduler.py) — polls NDRs, sends 1 reminder on silence (then hands to ops), retries uncertain saves.
- **Database tables:** [backend/app/models/database.py](backend/app/models/database.py) — connects to **Neon PostgreSQL** when deployed and **SQLite** for fast offline tests.

---

## 2. Database Design (The 9 Tables)

Think of the database as 9 neat spreadsheets that stay linked together by AWB (tracking number) and conversation ID:

| Table | What it stores (plain English) | Why we need it |
| --- | --- | --- |
| `shipments` | One row per package (AWB, brand, city, pincode, COD amount, masked phone, current status, opted-out flag) | Main snapshot shown on the Ops Dashboard |
| `ndr_events` | Each failed delivery attempt reported by the courier | Avoids saving the same failure twice (`ndr_id` is unique) |
| `conversations` | One chat session per package (language, status, collected details, AI cost in ₹, human takeover flag) | Tracks where each customer conversation stands |
| `messages` | Every individual message sent by customer, AI, or human operator | Powers the chat window and full transcript history |
| `idempotency_records` | Every TMS update we tried to make + its unique key and result | Stops double-rescheduling when retrying after timeouts |
| `timeline_events` | Step-by-step audit log (started, validated, write confirmed, takeover, etc.) | Lets ops see *exactly* what happened and when |
| `sync_checkpoints` | The last TMS page number our poller finished reading | Lets polling resume cleanly without starting over |
| `background_jobs` | Scheduled tasks: reminders and save-reconciliations | Prevents sending duplicate reminders (`dedupe_key` is unique) |
| `brand_configs` | Per-brand tone, allowed actions, and languages | `tone` and `allowed_actions` are enforced at runtime; `languages` is stored but not yet enforced |

### How the tables connect (ER Diagram)

```mermaid
erDiagram
    shipments ||--o{ ndr_events : "has failed attempts"
    shipments ||--o{ conversations : "has chats"
    shipments ||--o{ idempotency_records : "tracks TMS saves"
    shipments ||--o{ timeline_events : "logs history"
    conversations ||--o{ messages : "contains"

    shipments {
        varchar awb PK
        varchar brand IX
        varchar latest_reason_code IX
        varchar state IX
        bool opted_out IX
        varchar pincode
        int cod_amount
        varchar next_attempt_date
        varchar next_attempt_slot
    }

    ndr_events {
        int id PK
        varchar ndr_id UK
        varchar awb FK
        varchar reason_code IX
        int attempt_no
    }

    conversations {
        varchar id PK
        varchar awb FK
        varchar language IX
        varchar state IX
        varchar outcome IX
        bool reminder_sent
        bool human_takeover
        float llm_cost_inr
    }

    messages {
        int id PK
        varchar conversation_id FK
        varchar sender
        text text
        timestamptz created_at
    }

    idempotency_records {
        int id PK
        varchar operation_key UK
        varchar awb FK
        varchar action
        varchar status IX
        int attempts
    }

    timeline_events {
        int id PK
        varchar awb FK
        varchar event_type IX
        text detail
    }

    sync_checkpoints {
        varchar key PK
        int last_page
    }

    background_jobs {
        int id PK
        varchar job_type
        varchar dedupe_key UK
        varchar status
        timestamptz run_at
    }

    brand_configs {
        varchar brand_name PK
        varchar tone
        text allowed_actions_json
        text languages_json
    }
```

### Important safety constraints
- **`ndr_events.ndr_id` is unique** — same courier event can never be imported twice.
- **`idempotency_records.operation_key` is unique** — retries always reuse the same key.
- **`background_jobs.dedupe_key` is unique** — a conversation never receives more than one reminder.
- **`ON DELETE CASCADE` foreign keys** — keeps child records clean across both PostgreSQL and SQLite.
- **Neon PostgreSQL handling:** [database.py](backend/app/models/database.py) auto-converts `postgres://` / `postgresql://` → `postgresql+psycopg://`, turns on `pool_pre_ping=True` (so idle wake-ups don't crash), and disables prepared statements automatically when using a PgBouncer pooled URL (`-pooler.`).

---

## 3. Conversation Status Flow (State Machine)

A conversation is always in one clear status. Our code blocks accidental backwards jumps (for example, once a customer says `STOP`, they **stay** `OPTED_OUT` forever).

```mermaid
stateDiagram-v2
    [*] --> NEW
    NEW --> AWAITING_CUSTOMER
    AWAITING_CUSTOMER --> ACTIVE
    ACTIVE --> VALIDATING
    VALIDATING --> AWAITING_CUSTOMER: "Needs info / fix"
    VALIDATING --> WRITE_PENDING: "Customer confirmed"
    WRITE_PENDING --> RESCUED: "TMS confirmed save"
    WRITE_PENDING --> RTO_CONFIRMED: "Customer refused/cancelled"
    WRITE_PENDING --> OPTED_OUT: "Customer sent STOP"
    WRITE_PENDING --> HUMAN_HANDOFF: "Still uncertain"
    AWAITING_CUSTOMER --> HUMAN_HANDOFF: "No reply / ops takeover"
    AWAITING_CUSTOMER --> CLOSED: "Abuse (polite close)"
    HUMAN_HANDOFF --> AWAITING_CUSTOMER: "Resume AI"
    HUMAN_HANDOFF --> CLOSED
    RESCUED --> OPTED_OUT
    RTO_CONFIRMED --> OPTED_OUT
    CLOSED --> OPTED_OUT
    OPTED_OUT --> [*]
```

| Status | Meaning (plain English) |
| --- | --- |
| `NEW` / `CONTACT_PENDING` | Failed order found; chat hasn't started yet |
| `AWAITING_CUSTOMER` | Waiting for the customer to reply |
| `ACTIVE` / `VALIDATING` | Reading the reply and checking dates/pincodes/rules |
| `WRITE_PENDING` | Waiting to confirm our update actually saved in the TMS |
| `RESCUED` | Saved! Package will be re-attempted, address updated, or paid online |
| `RTO_CONFIRMED` | Customer confirmed they don't want the package; return initiated |
| `OPTED_OUT` | Customer texted `STOP` — never message again (permanent) |
| `HUMAN_HANDOFF` | Paused for a human agent (no reply after 1 reminder, ops takeover, or write failure/exhausted reconciliation) |
| `CLOSED` / `FAILED` | Finished without rescue (including polite close on abuse), or technical error escalated |

---

## 4. Key Trade-Offs (And How to Explain Them)

| Topic | What we chose | Simple explanation (why?) |
| --- | --- | --- |
| **Finding failed deliveries** | Polling (`GET /v1/ndr`) every 60s + optional webhook | Webhooks can drop messages silently. Checking the TMS page-by-page with a saved bookmark (`sync_checkpoints`) helps avoid missing orders, at the cost of up to 60s delay. |
| **Using AI safely** | AI only extracts info; Python makes every decision | AI is great at messy human typing ("kal shaam bhej do"), bad at obeying strict rules 100% of the time. Keeping the AI away from TMS writes prevents hallucinations, fake discounts, and bad dates. |
| **JSON mode vs tool calling** | JSON output with rule-based fallback | Simple, cheaper, works with Groq/OpenAI/any OpenAI-compatible API, and keeps working even with **no** AI key thanks to built-in rules. |
| **Handling flaky network saves** | `Idempotency-Key` + read-back check (`WRITE_PENDING`) | If a save times out, the TMS might have *already* saved it. Checking `GET /v1/shipments/{awb}` first prevents calling the courier twice for the same order. |
| **Database choice** | Neon PostgreSQL (live) + SQLite (local tests) | Render deletes local SQLite files whenever the server restarts. Neon keeps data safe for free in the cloud, while SQLite keeps automated tests fast and offline. |
| **Background jobs** | Simple in-process Python worker + `background_jobs` table | No need for extra servers like Redis or Celery for a pilot. If we ever scale to many servers, we'd move the worker into its own service. |
| **Chat channel & login** | Simulated WhatsApp web chat; no login for pilot | Lets us demo and test the full flow in 5 days without waiting on Meta WhatsApp approval. In production, we'd add Meta WhatsApp API, real payment webhooks, and operator login. |

> Need a simpler study guide and interview script? Read [docs/EXPLAINED.md](docs/EXPLAINED.md).
