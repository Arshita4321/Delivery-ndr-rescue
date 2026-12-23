import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app.models.database import BackgroundJob, Conversation, IdempotencyRecord, Shipment, TimelineEvent, init_db, utcnow
from app.services.agent import NDRAgent
from app.services.conversation import ingest_ndr, process_customer_message, start_conversation
from app.services.scheduler import process_due_reminders
from app.services.tms import TMSClient
from app.services.validators import ist_today


def _sample_ndr(awb: str, reason: str, lang: str | None = "en", city: str = "Bengaluru") -> dict:
    return {
        "ndr_id": f"NDR-{awb}",
        "awb": awb,
        "brand": "boAt",
        "reason_code": reason,
        "courier_remark": reason,
        "attempt_no": 1,
        "attempted_at": "2026-12-23T08:00:00Z",
        "payment_mode": "COD",
        "cod_amount": 599,
        "customer": {"name": "Test User", "phone": "9876543210", "preferred_language": lang},
        "address": {"line1": "12 Main Rd", "city": city, "pincode": "560038"},
    }


def _mock_tms(*, unserviceable: set[str] | None = None, drop_write: bool = False, confirm_on_get: bool = False) -> TMSClient:
    unserv = unserviceable or {"999999"}

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if req.method == "GET" and path.startswith("/v1/pincodes/"):
            pin = path.rsplit("/", 1)[-1]
            valid = len(pin) == 6 and pin.isdigit()
            return httpx.Response(200, json={"pincode": pin, "valid": valid, "serviceable": valid and pin not in unserv})
        if req.method == "POST" and drop_write:
            raise httpx.ReadTimeout("lost response")
        if req.method == "GET" and path.startswith("/v1/shipments/"):
            awb = path.rsplit("/", 1)[-1]
            if confirm_on_get:
                d = (ist_today() + timedelta(days=1)).isoformat()
                return httpx.Response(200, json={"awb": awb, "status": "REATTEMPT_SCHEDULED", "next_attempt": {"date": d, "slot": "morning"}, "timeline": []})
            return httpx.Response(200, json={"awb": awb, "status": "NDR", "payment_mode": "COD", "opted_out": False, "timeline": []})
        if req.method == "POST" and path.endswith("/payment-mode"):
            return httpx.Response(200, json={"payment_mode": "PREPAID_PENDING", "payment_link": "https://pay.dellivery.example/X"})
        if req.method == "POST":
            return httpx.Response(200, json={"ok": True, "status": "UPDATED"})
        return httpx.Response(404)

    return TMSClient("https://tms.test", api_key="k", max_retries=1, base_backoff=0.01, transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_address_update_rejects_bad_and_unserviceable_pincode(tmp_path):
    _, sf = init_db(f"sqlite:///{tmp_path / 't1.db'}")
    agent = NDRAgent()
    async with _mock_tms() as tms:
        with sf() as db:
            ingest_ndr(db, _sample_ndr("AWB_ADDR", "ADDRESS_ISSUE", "en"))
            conv, msgs = await start_conversation(db, "AWB_ADDR", tms_client=tms)
            assert "landmark" in msgs[0]["text"].lower()

            r1 = await process_customer_message(
                db, conv.id, "Flat 302, Shanti Apartments, near SBI ATM, pincode 41102", tms_client=tms, agent=agent
            )
            assert "41102" in r1[0]["text"]

            r2 = await process_customer_message(db, conv.id, "Sorry, 999999", tms_client=tms, agent=agent)
            assert "999999" in r2[0]["text"]

            r3 = await process_customer_message(db, conv.id, "560038", tms_client=tms, agent=agent)
            assert "confirm" in r3[0]["text"].lower()

            r4 = await process_customer_message(db, conv.id, "Yes, correct", tms_client=tms, agent=agent)
            assert "saved" in r4[0]["text"].lower()
            assert db.get(Conversation, conv.id).state == "RESCUED"
            assert db.get(Shipment, "AWB_ADDR").pincode == "560038"


@pytest.mark.asyncio
async def test_sunday_and_invalid_date_rejected(tmp_path):
    _, sf = init_db(f"sqlite:///{tmp_path / 't2.db'}")
    agent = NDRAgent()
    async with _mock_tms() as tms:
        with sf() as db:
            ingest_ndr(db, _sample_ndr("AWB_SUN", "FUTURE_DELIVERY_REQUESTED", "en"))
            conv, _ = await start_conversation(db, "AWB_SUN", tms_client=tms)
            r1 = await process_customer_message(db, conv.id, "Deliver on Sunday morning please", tms_client=tms, agent=agent)
            assert "sunday" in r1[0]["text"].lower()
            r2 = await process_customer_message(db, conv.id, "Deliver next week morning", tms_client=tms, agent=agent)
            assert "available" in r2[0]["text"].lower()
            assert db.get(Conversation, conv.id).state == "AWAITING_CUSTOMER"


@pytest.mark.asyncio
async def test_lost_write_stays_pending_and_reconciles_when_confirmed(tmp_path):
    _, sf = init_db(f"sqlite:///{tmp_path / 't3.db'}")
    agent = NDRAgent()

    # Case A: write dropped and GET still shows NDR -> stays WRITE_PENDING (not RESCUED!)
    async with _mock_tms(drop_write=True, confirm_on_get=False) as tms:
        with sf() as db:
            ingest_ndr(db, _sample_ndr("AWB_UNC", "CUSTOMER_NOT_REACHABLE", "en"))
            conv, _ = await start_conversation(db, "AWB_UNC", tms_client=tms)
            await process_customer_message(db, conv.id, "Tomorrow morning please", tms_client=tms, agent=agent)
            r = await process_customer_message(db, conv.id, "Yes", tms_client=tms, agent=agent)
            assert "still confirming" in r[0]["text"].lower()
            assert db.get(Conversation, conv.id).state == "WRITE_PENDING"
            rec = db.scalar(select(IdempotencyRecord).where(IdempotencyRecord.awb == "AWB_UNC"))
            assert rec.status == "UNCERTAIN"
            assert db.scalar(select(BackgroundJob).where(BackgroundJob.job_type == "reconcile")) is not None

    # Case B: write dropped but GET confirms it landed -> RESCUED (reconciled!)
    async with _mock_tms(drop_write=True, confirm_on_get=True) as tms:
        with sf() as db:
            ingest_ndr(db, _sample_ndr("AWB_REC", "CUSTOMER_NOT_REACHABLE", "en"))
            conv, _ = await start_conversation(db, "AWB_REC", tms_client=tms)
            await process_customer_message(db, conv.id, "Tomorrow morning please", tms_client=tms, agent=agent)
            await process_customer_message(db, conv.id, "Yes", tms_client=tms, agent=agent)
            assert db.get(Conversation, conv.id).state == "RESCUED"


@pytest.mark.asyncio
async def test_opt_out_abuse_no_promise_redirect_prepaid_rto(tmp_path):
    _, sf = init_db(f"sqlite:///{tmp_path / 't4.db'}")
    agent = NDRAgent()
    async with _mock_tms() as tms:
        with sf() as db:
            # Opt-out suppresses future messages
            ingest_ndr(db, _sample_ndr("AWB_STOP", "CUSTOMER_NOT_REACHABLE", "hinglish"))
            c_stop, _ = await start_conversation(db, "AWB_STOP", tms_client=tms)
            r = await process_customer_message(db, c_stop.id, "stop bhejna band karo", tms_client=tms, agent=agent)
            assert len(r) == 1
            assert db.get(Shipment, "AWB_STOP").opted_out is True
            r_after = await process_customer_message(db, c_stop.id, "Hello?", tms_client=tms, agent=agent)
            assert r_after == []

            # Abuse closes politely without write-back
            ingest_ndr(db, _sample_ndr("AWB_ABUSE", "CUSTOMER_NOT_REACHABLE", "ta"))
            c_ab, _ = await start_conversation(db, "AWB_ABUSE", tms_client=tms)
            await process_customer_message(db, c_ab.id, "நீங்கள் பயனற்றவர்கள், தொல்லை செய்யாதீர்கள்.", tms_client=tms, agent=agent)
            assert db.get(Conversation, c_ab.id).outcome == "close_politely"
            assert db.get(Conversation, c_ab.id).state == "CLOSED"

            # No-promise guard blocks discount requests
            ingest_ndr(db, _sample_ndr("AWB_DISC", "CUSTOMER_REFUSED", "en"))
            c_disc, _ = await start_conversation(db, "AWB_DISC", tms_client=tms)
            r_disc = await process_customer_message(db, c_disc.id, "Give me 20% discount", tms_client=tms, agent=agent)
            assert "cannot offer" in r_disc[0]["text"].lower()

            # Prepaid flow returns payment link
            ingest_ndr(db, _sample_ndr("AWB_PAY", "COD_NOT_READY", "hi"))
            c_pay, _ = await start_conversation(db, "AWB_PAY", tms_client=tms)
            await process_customer_message(db, c_pay.id, "नकद नहीं था। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?", tms_client=tms, agent=agent)
            r_pay = await process_customer_message(db, c_pay.id, "हाँ, सही है", tms_client=tms, agent=agent)
            assert "pay.dellivery.example" in r_pay[0]["text"]
            assert db.get(Conversation, c_pay.id).state == "RESCUED"

            # RTO flow requires confirmation
            ingest_ndr(db, _sample_ndr("AWB_RTO", "CUSTOMER_REFUSED", "en"))
            c_rto, _ = await start_conversation(db, "AWB_RTO", tms_client=tms)
            await process_customer_message(db, c_rto.id, "I never ordered this. Cancel it.", tms_client=tms, agent=agent)
            assert db.get(Conversation, c_rto.id).state == "AWAITING_CUSTOMER"
            await process_customer_message(db, c_rto.id, "Yes, correct", tms_client=tms, agent=agent)
            assert db.get(Conversation, c_rto.id).state == "RTO_CONFIRMED"


@pytest.mark.asyncio
async def test_single_reminder_and_human_takeover(tmp_path):
    _, sf = init_db(f"sqlite:///{tmp_path / 't5.db'}")
    agent = NDRAgent()
    async with _mock_tms() as tms:
        with sf() as db:
            ingest_ndr(db, _sample_ndr("AWB_REM", "CUSTOMER_NOT_REACHABLE", "en"))
            conv, _ = await start_conversation(db, "AWB_REM", tms_client=tms, reminder_delay_minutes=0)
            job = db.scalar(select(BackgroundJob).where(BackgroundJob.conversation_id == conv.id))
            job.run_at = utcnow() - timedelta(seconds=1)
            db.commit()

            assert process_due_reminders(db) == 1
            assert process_due_reminders(db) == 0  # Never double-remind!
            assert db.get(Conversation, conv.id).state == "HUMAN_HANDOFF"
            assert db.get(Conversation, conv.id).outcome == "no_reply"

            # While in human takeover, AI stays silent.
            r = await process_customer_message(db, conv.id, "Hi I am back", tms_client=tms, agent=agent)
            assert r == []
            events = db.scalars(select(TimelineEvent).where(TimelineEvent.awb == "AWB_REM")).all()
            assert any(e.event_type == "REMINDER_SENT" for e in events)
