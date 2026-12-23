# Dellivery NDR Rescue — Discovery & Pilot Scope

**Author:** Forward Deployed Engineer  
**Stakeholders:** Ritu Malhotra (Head of Last-Mile Ops), Karan (TMS Engineer), Fatima (NDR Desk Lead)

## 1. Users
- **End customers (COD buyers):** Need a fast, low-friction way to reschedule, fix an address, switch to prepaid, or cancel in their own language (English, Hindi, Hinglish, Tamil).
- **NDR desk agents (40-person team in Gurugram):** Handle exceptions, abusive/unresponsive customers, and live takeovers instead of dialing every failed COD shipment manually.
- **Operations leadership (Ritu):** Tracks RTO reduction, rescue rate, time to resolve, and cost per rescued shipment.
- **D2C brands (2,000 brands):** Bear ₹150–₹200 per RTO and enforce strict rules against unauthorized discounts or refund promises.

## 2. Existing Workflow & Pain Points
1. First COD delivery attempt fails (~18% of COD volume) across 5 main reasons: `CUSTOMER_NOT_REACHABLE` (38%), `ADDRESS_ISSUE` (23%), `FUTURE_DELIVERY_REQUESTED` (14%), `CUSTOMER_REFUSED` (13%), `COD_NOT_READY` (12%).
2. The Gurugram desk works from spreadsheets and calls customers manually.
3. **Only ~35% of customers are reached**, often *after* the courier has already marked the shipment for RTO.
4. Language mismatch (Hinglish in North India, Hindi script in UP/Bihar, Tamil in Tamil Nadu) slows manual resolution.
5. Legacy TMS limits (30 req/min per API key, intermittent 5xx errors, dropped webhooks) and missing idempotency previously caused duplicate courier reschedules and penalties.
6. Manual errors (e.g., an agent offering an unauthorized 10% discount) have resulted in brands billing Dellivery.

## 3. Success Metrics (4-Week Pilot)
| Metric | Baseline | Target |
| --- | --- | --- |
| Contact speed | Often post-RTO | Within 30 min of NDR event |
| RTO rate (pilot brands) | 31% | < 24% |
| Re-attempt success rate | — | > 70% |
| Median time to resolve | — | < 2 hours |
| Cost per rescued shipment | Manual calling | ≤ ₹10 (finance guardrail) |

## 4. Proposed Solution
An automated, stateful NDR rescue pipeline:
**TMS Polling (+ optional webhook) → Persistent DB & State Machine → Multilingual AI Agent (PII-masked) → Deterministic Rule Validator → Idempotent TMS Write-Back → Shipment Timeline & Ops Console.**

- **Customer channel (pilot):** WhatsApp-style web chat UI simulating customer conversations.
- **Ops console:** Live filterable shipment list, full transcript + timeline, real-time metrics, and human takeover with pause/resume AI control.

## 5. Scope vs. Non-Scope
**In Scope (5-day pilot):**
- Paginated TMS polling with rate limiting (30/min), backoff retries, and `Idempotency-Key` write protection with lost-response reconciliation.
- All 5 NDR failure flows across English, Hinglish, Hindi (Devanagari), and Tamil.
- Pincode serviceability check (`GET /v1/pincodes/{pincode}`) before address updates.
- IST date validation (today to +3 days, no Sundays; morning/afternoon/evening slots).
- Explicit customer confirmation before every TMS write-back.
- Exactly one reminder on no reply, then handoff to ops.
- Immediate `STOP` opt-out, polite closure on abuse, no refund/discount promises, PII masking before LLM calls/logs.
- Ops console with human takeover, shipment timeline, metrics, and 300-conversation eval harness.

**Out of Scope (pilot):**
- Production WhatsApp Business API / Meta template approval (simulated web chat used instead).
- Automated payment gateway orchestration beyond triggering TMS prepaid conversion.
- Refunds, discounts, or free-delivery exceptions (always escalated to ops/brand).
- Microservices, Kafka, or Kubernetes (modular monolith + SQLite is sufficient for pilot; PostgreSQL-ready via SQLAlchemy).
- Outbound AI voice calling (optional post-pilot bonus).

## 6. Technical Assumptions
- ~31% of NDR events have `preferred_language: null`; the system opens in English and adapts immediately to the customer's reply language.
- TMS webhooks drop events, so polling `GET /v1/ndr` with persistent checkpoints is the source of truth.
- The evaluation harness may test against a TMS that accepts a write but drops the response; every write uses a stable `Idempotency-Key` and reconciles via `GET /v1/shipments/{awb}` before assuming failure.
- LLM handles intent/entity extraction and natural phrasing; Python deterministically enforces all business rules and triggers TMS writes.

## 7. Risks & Mitigations
| Risk | Impact | Mitigation |
| --- | --- | --- |
| Duplicate reschedule on retry | Courier penalty, bad ops trust | Persist pending op + stable `Idempotency-Key` + read-back reconciliation via `GET /v1/shipments/{awb}`. |
| TMS 429 / 5xx / timeouts | Dropped updates | Per-key token-bucket limiter (≤30/min), `Retry-After`, exponential backoff with jitter. |
| Unauthorized discount/refund promise | Brand bills Dellivery | Strict prompt policy + deterministic post-generation guard blocking discount/refund commitments. |
| PII leak to third-party LLM logs | Legal violation | Mask phone numbers, full addresses, and names before LLM calls and strip from app logs. |
| Messaging opted-out customer | Legal / brand risk | Check `opted_out` flag in DB before every outbound message/reminder; call TMS `/opt-out` immediately on `STOP`. |
| Prompt injection / abuse | Wrong TMS action | Treat customer text as untrusted data; LLM never calls TMS directly; Python validates all state transitions. |

## 8. Pilot Rollout Plan (4 Weeks)
- **Week 1 (Shadow + Canary):** 1–2 pilot brands, 10–20% NDR traffic, ops reviews 100% of low-confidence/handoff cases, monitor rescue %, false reschedules (=0 target), TMS error rates, and ₹/rescue.
- **Week 2:** Expand to 50% of pilot brands; tune Hindi/Hinglish/Tamil extraction from real desk feedback.
- **Week 3:** 100% of pilot brands; verify reminder timing and ops takeover workflow.
- **Week 4:** Measure RTO rate vs. 31% baseline, re-attempt success vs. 70%, median resolution time vs. 2 hours, and present go/no-go to Ritu and finance.
