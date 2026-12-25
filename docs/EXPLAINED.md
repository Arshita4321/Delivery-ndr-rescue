# Beginner's Guide & Demo Script — Dellivery NDR Rescue

Use this guide to understand the whole project quickly and explain it clearly in an interview, demo, or presentation.

---

## 1. The 30-Second Explanation (Say This First!)

> *"When a Cash-on-Delivery order fails to deliver, Dellivery calls that an NDR — Non-Delivery Report. Previously, a team had to call customers manually, reaching only ~35% of them, often too late.*
>
> *I built an automated assistant that talks to customers in English, Hinglish, Hindi, or Tamil, figures out how to rescue the order (new time slot, fixed address, online payment, or cancel), double-checks every business rule in Python, asks the customer to confirm, and updates Dellivery's TMS safely without creating duplicates. Human agents watch everything live on a React dashboard and can take over anytime."*

---

## 2. One Real Story (From Start to Finish)

Imagine **Rohan** ordered a ₹699 shirt (COD). The courier tried delivering it, nobody picked up the phone → **NDR created**.

1. **System notices:** Our background worker polls the TMS and saves Rohan's failed order into Neon PostgreSQL.
2. **Bot starts chat:** It sends a polite opening message on the simulated WhatsApp chat.
3. **Rohan replies:** *"kal shaam bhej do"* (send it tomorrow evening — Hinglish!).
4. **Safety first:** Before anything else, Python hides Rohan's phone number and checks he didn't type `STOP`, abuse, or a trick prompt.
5. **AI + Rules:** The AI helper extracts `intent = reattempt`, `day = tomorrow`, `slot = evening`, `language = hinglish`. Python checks: *"Is tomorrow within 3 days? Is it NOT a Sunday?"* ✅
6. **Confirm turn:** Bot replies in Hinglish asking Rohan to confirm the exact date & evening slot. **Nothing is saved yet!**
7. **Rohan says:** *"haan, confirm"*.
8. **Safe save:** Backend sends `POST /v1/shipments/{awb}/reattempt` with a unique `Idempotency-Key`. Even if the internet cuts out, it checks `GET /v1/shipments/{awb}` before retrying — **never double-books!**
9. **Dashboard updates:** Status becomes `RESCUED`, and the full timeline appears on the Ops Console.

---

## 3. Folder Map (What Lives Where)

| Folder / File | Think of it as... | What it does |
| --- | --- | --- |
| `backend/app/main.py` | **Front door** | Starts the FastAPI server, connects the DB, and launches the background worker |
| `backend/app/config.py` | **Settings panel** | Reads `.env` values (API keys, DB URL, timings) |
| `backend/app/models/database.py` | **Memory (9 tables)** | Defines the database tables for Neon PostgreSQL (and SQLite for tests) |
| `backend/app/services/tms.py` | **Phone line to TMS** | Talks to Dellivery's shipping API with rate limiting, retries, and safety checks |
| `backend/app/services/privacy.py` | **Security guard** | Masks PII, handles `STOP` opt-out, blocks prompt injections & fake discount promises |
| `backend/app/services/agent.py` | **Translator** | Uses AI (or built-in rules) to understand English, Hinglish, Hindi, and Tamil |
| `backend/app/services/validators.py` | **Rulebook** | Checks IST dates (today..+3 days), blocks Sundays, validates pincodes |
| `backend/app/services/state_machine.py` | **Traffic lights** | Controls allowed status changes so a closed/opted-out chat can't reopen |
| `backend/app/services/conversation.py` | **Conductor** | Ties chat, safety guards, rules, confirmation, and TMS saves together |
| `backend/app/services/scheduler.py` | **Alarm clock** | Polls new NDRs, sends 1 reminder if customer is silent, retries uncertain saves |
| `backend/app/api/*.py` | **URL routes** | Exposes `/api/shipments`, `/api/conversations`, `/api/metrics`, `/api/eval/...` |
| `backend/tests/` | **Quality check** | 18 automated tests checking privacy, dates, pincodes, lost writes, and API endpoints |
| `frontend/src/pages/Dashboard.jsx` | **Control tower** | Shows stats, charts, filters, and all failed shipments |
| `frontend/src/pages/Conversations.jsx` | **Agent desk** | Lets ops read transcripts, see the timeline, take over a chat, or resume AI |
| `frontend/src/pages/CustomerChat.jsx` | **Demo phone** | Simulates what the customer sees in a WhatsApp-style chat |
| `docs/discovery.md` | **Research note** | Users, pain points, goals, scope, risks, and 4-week rollout plan |
| `ARCHITECTURE.md` | **Blueprint** | Diagrams, database tables, state flow, and trade-offs |

---

## 4. Key Terms Explained Simply

- **NDR (Non-Delivery Report):** A courier note saying *"I tried delivering this package and failed (customer unreachable / wrong address / no cash / refused / asked for another day)."*
- **RTO (Return to Origin):** When a failed package gets sent all the way back to the brand. Costs brands ₹150–₹200 every time!
- **Rescued shipment:** A failed COD order we saved by rescheduling, fixing the address, or switching to prepaid.
- **`Idempotency-Key`:** Like a receipt number for a save request. If you send the same request twice because the Wi-Fi blinked, the server says *"Already did receipt #123 — I won't do it twice!"*
- **Lost-response reconciliation:** When a save request times out, we don't guess. We call `GET /v1/shipments/{awb}` to ask the TMS *"Did that save actually go through?"*
- **PII masking:** Hiding personal info (phone number, name, full address) *before* sending a customer's text to an outside AI provider.
- **Polling vs Webhooks:** A **webhook** waits for the TMS to tap us on the shoulder (can get missed if dropped). **Polling** checks the TMS inbox every minute with a bookmark so nothing is missed.
- **Neon PostgreSQL vs SQLite:** SQLite is a single file on your computer (great for tests, wiped on Render restarts). Neon is a real cloud database that keeps data permanently.

---

## 5. Questions People Will Ask You (And Simple Answers)

**Q1: Why didn't you just let the AI update the shipping system directly?**
> *"Because AI can make mistakes or get tricked by prompt injection. In our app, the AI only reads messy text and suggests structured fields. Normal Python code checks every rule, asks the customer to confirm, and only then updates the TMS."*

**Q2: What happens if the TMS goes down or a write times out?**
> *"We never assume it failed and blind-retry. We mark it `WRITE_PENDING`, read `GET /v1/shipments/{awb}` to see if the change actually landed, and reuse the exact same `Idempotency-Key` if we need to retry. If it's still unclear, we hand it to a human operator."*

**Q3: What if the customer gets angry, asks for a discount, or texts `STOP`?**
> *"Hard Python rules handle all three: `STOP` immediately opts them out permanently (both locally and in the TMS). Discount/refund requests get a polite refusal with no unauthorized promises. Abuse closes politely and hands off to ops."*

**Q4: Why do you have both an LLM and rule-based fallback?**
> *"If the LLM key isn't set or the provider slows down/fails, the app doesn't crash — built-in multilingual rules keep core flows working reliably and cheaply."*

**Q5: How do you control AI cost?**
> *"We keep prompts tiny, use structured JSON output with `max_tokens=280`, track token usage and ₹ cost per conversation, and compare it against the finance guardrail (≤ ₹10 per rescued shipment) on the dashboard."*

**Q6: What is real vs simulated in this pilot?**
> *"Real: TMS sandbox integration, idempotent writes with reconciliation, multilingual chat logic, Neon PostgreSQL storage, ops dashboard, metrics, human takeover, and 18 passing tests. Simulated: the WhatsApp UI (web chat, not Meta API), payment links (returned by TMS, no live gateway checkout), and no login screen for the pilot demo."*

**Q7: How do you know it works?**
> *"We have 18 automated pytest tests covering TMS pagination/429/500/lost-writes, date/Sunday/pincode rules, privacy guards, state transitions, and the exact `/api/eval/...` contract — plus an evaluation harness (`backend/eval_harness.py`) for 300 sample conversations."*

---

## 6. 2-Minute Live Demo Script

1. **Ops Dashboard (`~25s`):** Show the metrics cards, charts, and shipment list with filters (reason, state, language). Click **Sync** if you want fresh TMS data.
2. **Customer Chat (`~45s`):** Start a chat for a shipment.
   - Try typing `"kal shaam"` (Hinglish) → show it understands and asks for confirmation.
   - Reply `"haan"` → show the shipment updates to `RESCUED`.
   - Bonus quick test: try `"give me 20% discount"` (blocked politely!) or `"Sunday"` (rejected — no Sunday delivery!) or `"STOP"` (permanent opt-out!).
3. **Conversations & Human Takeover (`~30s`):** Open the same conversation in **Conversations**, show the **event timeline**, click **Take over**, type an operator reply, and show **Resume AI**.
4. **Wrap up (`~20s`):** Mention Neon PostgreSQL persistence, `Idempotency-Key` safety, PII masking, and 18 passing automated tests.
