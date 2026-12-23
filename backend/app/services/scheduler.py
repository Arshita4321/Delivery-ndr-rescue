import asyncio
import json
import logging
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.models.database import (
    BackgroundJob,
    Conversation,
    IdempotencyRecord,
    Shipment,
    SyncCheckpoint,
    utcnow,
)
from app.prompts.agent import TEMPLATES, render
from app.services.conversation import _apply_local_outcome, add_message, add_timeline, ingest_ndr, _set_state
from app.services.state_machine import ConversationState, TERMINAL_STATES
from app.services.tms import TMSClient, TMSError

logger = logging.getLogger(__name__)


async def poll_ndrs_once(
    db: Session,
    tms_client: TMSClient,
    *,
    max_pages: int = 2,
    per_page: int = 50,
) -> int:
    """Poll TMS open NDRs incrementally using a persistent page checkpoint."""
    cp = db.get(SyncCheckpoint, "tms_ndr_poll")
    start_page = cp.last_page if cp else 1
    ingested = 0
    last_completed_page = start_page

    async for page_num, items, next_page in tms_client.iter_ndrs(
        status="open", per_page=per_page, start_page=start_page, max_pages=max_pages
    ):
        for ndr in items:
            _, is_new = ingest_ndr(db, ndr, source="poll")
            if is_new:
                ingested += 1
        last_completed_page = next_page if next_page is not None else 1
        if not cp:
            cp = SyncCheckpoint(key="tms_ndr_poll", last_page=last_completed_page)
            db.add(cp)
        else:
            cp.last_page = last_completed_page
        db.commit()

    return ingested


def process_due_reminders(db: Session) -> int:
    """Send at most one reminder for silent conversations, then hand off to ops."""
    now = utcnow()
    jobs = db.scalars(
        select(BackgroundJob).where(
            BackgroundJob.job_type == "reminder",
            BackgroundJob.status == "PENDING",
            BackgroundJob.run_at <= now,
        )
    ).all()

    sent = 0
    for job in jobs:
        job.attempts += 1
        conv = db.get(Conversation, job.conversation_id) if job.conversation_id else None
        shipment = db.get(Shipment, conv.awb) if conv else None

        if (
            not conv
            or not shipment
            or shipment.opted_out
            or conv.human_takeover
            or conv.reminder_sent
            or ConversationState(conv.state) in TERMINAL_STATES
            or ConversationState(conv.state) == ConversationState.HUMAN_HANDOFF
        ):
            job.status = "CANCELLED"
            db.commit()
            continue

        text = render(TEMPLATES["reminder"], conv.language, brand=shipment.brand, awb=shipment.awb)
        add_message(db, conv.id, "agent", text, metadata={"reminder": True})
        conv.reminder_sent = True
        conv.outcome = "no_reply"
        _set_state(conv, shipment, ConversationState.HUMAN_HANDOFF)
        add_timeline(db, shipment.awb, "REMINDER_SENT", "Sent single reminder; handed to ops", conversation_id=conv.id)
        job.status = "DONE"
        db.commit()
        sent += 1

    return sent


async def process_due_reconciliations(db: Session, tms_client: TMSClient) -> int:
    """Reconcile UNCERTAIN TMS writes by checking live shipment state before giving up."""
    now = utcnow()
    jobs = db.scalars(
        select(BackgroundJob).where(
            BackgroundJob.job_type == "reconcile",
            BackgroundJob.status == "PENDING",
            BackgroundJob.run_at <= now,
        )
    ).all()

    resolved = 0
    for job in jobs:
        job.attempts += 1
        payload = json.loads(job.payload_json or "{}")
        op_key = payload.get("operation_key", "")
        rec = db.scalar(select(IdempotencyRecord).where(IdempotencyRecord.operation_key == op_key))
        conv = db.get(Conversation, job.conversation_id) if job.conversation_id else None
        shipment = db.get(Shipment, job.awb) if job.awb else None

        if not rec or not conv or not shipment or rec.status == "CONFIRMED":
            job.status = "DONE"
            db.commit()
            continue

        try:
            live = await tms_client.get_shipment(shipment.awb)
        except TMSError as exc:
            job.last_error = exc.message
            if job.attempts >= job.max_attempts:
                job.status = "FAILED"
                _set_state(conv, shipment, ConversationState.HUMAN_HANDOFF)
                add_timeline(db, shipment.awb, "RECONCILE_FAILED", exc.message, conversation_id=conv.id)
            db.commit()
            continue

        rec_payload = json.loads(rec.payload_json or "{}")
        confirmed = False
        if rec.action == "reattempt":
            nxt = live.get("next_attempt") or {}
            confirmed = nxt.get("date") == rec_payload.get("date") and nxt.get("slot") == rec_payload.get("slot")
        elif rec.action == "address_update":
            addr = live.get("address") or {}
            confirmed = addr.get("pincode") == rec_payload.get("pincode") and addr.get("line1") == rec_payload.get("line1")
        elif rec.action == "prepaid":
            confirmed = str(live.get("payment_mode", "")).upper() in {"PREPAID", "PREPAID_PENDING"}
        elif rec.action == "rto":
            confirmed = "RTO" in str(live.get("status", "")).upper()
        elif rec.action == "opt_out":
            confirmed = bool(live.get("opted_out"))

        if confirmed:
            rec.status = "CONFIRMED"
            rec.tms_response_json = json.dumps(live, ensure_ascii=False)
            _apply_local_outcome(db, conv, shipment, rec.action, rec_payload, live, reconciled=True)
            job.status = "DONE"
            resolved += 1
        elif job.attempts >= job.max_attempts:
            job.status = "FAILED"
            rec.status = "FAILED"
            _set_state(conv, shipment, ConversationState.HUMAN_HANDOFF)
            add_timeline(db, shipment.awb, "RECONCILE_EXHAUSTED", "Handed to ops for manual verification", conversation_id=conv.id)
        db.commit()

    return resolved


async def worker_loop(
    session_factory: sessionmaker,
    tms_client: TMSClient,
    *,
    poll_interval_seconds: int = 60,
    stop_event: asyncio.Event,
) -> None:
    while not stop_event.is_set():
        try:
            with session_factory() as db:
                process_due_reminders(db)
                if tms_client.api_key:
                    await process_due_reconciliations(db, tms_client)
                    await poll_ndrs_once(db, tms_client, max_pages=1)
        except Exception as exc:
            logger.exception("Background worker tick failed: %s", type(exc).__name__)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=poll_interval_seconds)
        except asyncio.TimeoutError:
            pass
