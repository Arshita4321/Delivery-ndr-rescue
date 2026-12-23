import asyncio
import hashlib
import json
import logging
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.database import (
    BackgroundJob,
    BrandConfig,
    Conversation,
    IdempotencyRecord,
    Message,
    NDREvent,
    Shipment,
    TimelineEvent,
    utcnow,
)
from app.prompts.agent import OPENING_MESSAGES, TEMPLATES, render
from app.services.agent import NDRAgent
from app.services.privacy import has_unauthorized_promise, mask_phone
from app.services.state_machine import ConversationState, TERMINAL_STATES, transition_state
from app.services.tms import TMSClient, TMSError
from app.services.validators import (
    resolve_day_offset,
    valid_reattempt_dates,
    validate_pincode_format,
    validate_reattempt_date,
    validate_slot,
)

logger = logging.getLogger(__name__)

# Per-conversation locks prevent concurrent messages on the same chat from racing.
_CONV_LOCKS: dict[str, asyncio.Lock] = {}


def _conv_lock(conv_id: str) -> asyncio.Lock:
    if conv_id not in _CONV_LOCKS:
        _CONV_LOCKS[conv_id] = asyncio.Lock()
    return _CONV_LOCKS[conv_id]


def _stable_op_key(awb: str, action: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha256(f"{awb}:{action}:{canonical}".encode("utf-8")).hexdigest()[:16]
    return f"{awb}:{action}:{digest}"


def add_timeline(
    db: Session,
    awb: str,
    event_type: str,
    detail: str = "",
    *,
    conversation_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    db.add(
        TimelineEvent(
            awb=awb,
            conversation_id=conversation_id,
            event_type=event_type,
            detail=detail,
            metadata_json=json.dumps(metadata or {}, ensure_ascii=False),
        )
    )


def add_message(
    db: Session,
    conversation_id: str,
    sender: str,
    text: str,
    *,
    metadata: dict[str, Any] | None = None,
) -> Message:
    msg = Message(
        conversation_id=conversation_id,
        sender=sender,
        text=text,
        metadata_json=json.dumps(metadata or {}, ensure_ascii=False),
    )
    db.add(msg)
    return msg


def _safe_reply(text: str, lang: str, cod_amount: int) -> str:
    if has_unauthorized_promise(text):
        logger.warning("Blocked unauthorized promise in outbound reply")
        return render(TEMPLATES["no_promise"], lang, amount=cod_amount)
    return text


def _get_brand_config(db: Session, brand: str) -> tuple[str, set[str]]:
    cfg = db.get(BrandConfig, brand)
    if not cfg:
        return "warm_concise", {"reattempt", "address_update", "prepaid", "rto", "opt_out"}
    try:
        allowed = set(json.loads(cfg.allowed_actions_json))
    except json.JSONDecodeError:
        allowed = {"reattempt", "address_update", "prepaid", "rto", "opt_out"}
    return cfg.tone, allowed


def _load_slots(conv: Conversation) -> dict[str, Any]:
    try:
        data = json.loads(conv.slots_json or "{}")
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _save_slots(conv: Conversation, slots: dict[str, Any]) -> None:
    conv.slots_json = json.dumps(slots, ensure_ascii=False)


def _cancel_pending_reminders(db: Session, conv_id: str) -> None:
    jobs = db.scalars(
        select(BackgroundJob).where(
            BackgroundJob.conversation_id == conv_id,
            BackgroundJob.job_type == "reminder",
            BackgroundJob.status == "PENDING",
        )
    ).all()
    for job in jobs:
        job.status = "CANCELLED"


def _set_state(conv: Conversation, shipment: Shipment, target: ConversationState) -> None:
    next_conv = transition_state(conv.state, target)
    conv.state = next_conv.value
    shipment.state = next_conv.value


def ingest_ndr(db: Session, ndr: dict[str, Any], *, source: str = "poll") -> tuple[Shipment, bool]:
    """Upsert shipment and insert NDR event idempotently. Returns (shipment, is_new_ndr)."""
    awb = ndr["awb"]
    ndr_id = ndr.get("ndr_id") or f"NDR-{awb}-{ndr.get('attempt_no', 1)}"
    addr = ndr.get("address") or {}
    cust = ndr.get("customer") or {}

    shipment = db.get(Shipment, awb)
    if not shipment:
        shipment = Shipment(
            awb=awb,
            brand=ndr.get("brand", "Unknown"),
            city=addr.get("city", ""),
            pincode=str(addr.get("pincode", "")),
            address_line1=addr.get("line1", ""),
            landmark=addr.get("landmark", ""),
            payment_mode=ndr.get("payment_mode", "COD"),
            cod_amount=int(ndr.get("cod_amount", 0) or 0),
            customer_name=cust.get("name", ""),
            customer_phone=cust.get("phone", ""),
            customer_phone_masked=mask_phone(cust.get("phone")),
            preferred_language=cust.get("preferred_language"),
            latest_reason_code=ndr.get("reason_code", "CUSTOMER_NOT_REACHABLE"),
            state=ConversationState.NEW.value,
            tms_status="NDR",
        )
        db.add(shipment)
        db.flush()
    else:
        shipment.latest_reason_code = ndr.get("reason_code", shipment.latest_reason_code)
        if cust.get("preferred_language"):
            shipment.preferred_language = cust["preferred_language"]
        if addr.get("city"):
            shipment.city = addr["city"]
        if addr.get("pincode"):
            shipment.pincode = str(addr["pincode"])
        if addr.get("line1"):
            shipment.address_line1 = addr["line1"]
        if addr.get("landmark"):
            shipment.landmark = addr["landmark"]

    existing_ndr = db.scalar(select(NDREvent).where(NDREvent.ndr_id == ndr_id))
    if existing_ndr:
        return shipment, False

    db.add(
        NDREvent(
            ndr_id=ndr_id,
            awb=awb,
            reason_code=ndr.get("reason_code", "CUSTOMER_NOT_REACHABLE"),
            courier_remark=ndr.get("courier_remark", ""),
            attempt_no=int(ndr.get("attempt_no", 1) or 1),
            attempted_at=str(ndr.get("attempted_at", "")),
            raw_status=str(ndr.get("status", "open")),
        )
    )
    add_timeline(
        db,
        awb,
        "NDR_RECEIVED",
        f"{ndr.get('reason_code', '')} (attempt {ndr.get('attempt_no', 1)})",
        metadata={"ndr_id": ndr_id, "source": source},
    )
    db.commit()
    return shipment, True


async def start_conversation(
    db: Session,
    awb: str,
    *,
    tms_client: TMSClient | None = None,
    tms_api_key: str | None = None,
    source: str = "chat",
    reminder_delay_minutes: int = 15,
    language_override: str | None = None,
) -> tuple[Conversation, list[dict[str, str]]]:
    shipment = db.get(Shipment, awb)
    ndr_id: str | None = None

    if tms_client and (source == "eval" or shipment is None):
        ndr = await tms_client.get_ndr_by_awb(awb, api_key=tms_api_key)
        if ndr:
            shipment, _ = ingest_ndr(db, ndr, source=source)
            ndr_id = ndr.get("ndr_id")
        try:
            tms_ship = await tms_client.get_shipment(awb, api_key=tms_api_key)
            if shipment:
                shipment.opted_out = bool(tms_ship.get("opted_out", shipment.opted_out))
                shipment.tms_status = str(tms_ship.get("status", shipment.tms_status))
                db.commit()
        except TMSError:
            pass

    if not shipment:
        raise ValueError(f"Shipment {awb} not found")

    if not ndr_id:
        latest = db.scalar(
            select(NDREvent).where(NDREvent.awb == awb).order_by(NDREvent.id.desc())
        )
        ndr_id = latest.ndr_id if latest else None

    lang = language_override or shipment.preferred_language or "en"
    if lang not in {"en", "hinglish", "hi", "ta"}:
        lang = "en"

    conv = Conversation(
        id=str(uuid.uuid4()),
        awb=awb,
        ndr_id=ndr_id,
        source=source,
        language=lang,
        state=ConversationState.NEW.value,
    )
    db.add(conv)
    db.flush()

    if shipment.opted_out:
        conv.state = ConversationState.OPTED_OUT.value
        conv.outcome = "opt_out"
        add_timeline(db, awb, "OUTBOUND_SUPPRESSED", "Customer previously opted out", conversation_id=conv.id)
        db.commit()
        return conv, []

    _set_state(conv, shipment, ConversationState.AWAITING_CUSTOMER)
    reason = shipment.latest_reason_code or "CUSTOMER_NOT_REACHABLE"
    templates = OPENING_MESSAGES.get(reason) or OPENING_MESSAGES["CUSTOMER_NOT_REACHABLE"]
    opening_text = render(
        templates, lang, brand=shipment.brand, awb=shipment.awb, amount=shipment.cod_amount
    )
    add_message(db, conv.id, "agent", opening_text, metadata={"reason_code": reason})
    add_timeline(db, awb, "CONVERSATION_STARTED", f"Opened in {lang} for {reason}", conversation_id=conv.id)

    if source != "eval":
        db.add(
            BackgroundJob(
                job_type="reminder",
                dedupe_key=f"rem:{conv.id}",
                awb=awb,
                conversation_id=conv.id,
                run_at=utcnow() + timedelta(minutes=reminder_delay_minutes),
            )
        )
    db.commit()
    return conv, [{"text": opening_text}]


async def _execute_confirmed_action(
    db: Session,
    conv: Conversation,
    shipment: Shipment,
    action: str,
    slots: dict[str, Any],
    *,
    tms_client: TMSClient | None,
    tms_api_key: str | None,
) -> str:
    lang = conv.language
    payload: dict[str, Any]
    if action == "reattempt":
        payload = {"date": slots["date"], "slot": slots["slot"], "note": f"Confirmed via NDR rescue ({conv.id[:8]})"}
    elif action == "address_update":
        payload = {
            "line1": slots["line1"],
            "landmark": slots["landmark"],
            "city": slots.get("city") or shipment.city or "Unknown",
            "pincode": slots["pincode"],
        }
    elif action == "prepaid":
        payload = {"mode": "prepaid"}
    elif action == "rto":
        payload = {"reason": slots.get("reason") or "Customer confirmed cancellation/RTO"}
    elif action == "opt_out":
        payload = {}
    else:
        return render(TEMPLATES["ask_clarify"], lang, awb=shipment.awb)

    op_key = _stable_op_key(shipment.awb, action, payload)
    record = db.scalar(select(IdempotencyRecord).where(IdempotencyRecord.operation_key == op_key))
    if record and record.status == "CONFIRMED":
        return _format_done_message(action, lang, shipment, slots, payment_link=shipment.payment_link)

    if not record:
        record = IdempotencyRecord(
            operation_key=op_key,
            awb=shipment.awb,
            conversation_id=conv.id,
            action=action,
            payload_json=json.dumps(payload, ensure_ascii=False),
            status="PENDING",
        )
        db.add(record)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            record = db.scalar(select(IdempotencyRecord).where(IdempotencyRecord.operation_key == op_key))
            if record and record.status == "CONFIRMED":
                return _format_done_message(action, lang, shipment, slots, payment_link=shipment.payment_link)

    assert record is not None
    record.attempts += 1
    _set_state(conv, shipment, ConversationState.WRITE_PENDING)
    add_timeline(db, shipment.awb, "TMS_WRITE_STARTED", f"{action} ({op_key})", conversation_id=conv.id)
    db.commit()

    if not tms_client:
        record.status = "CONFIRMED"
        record.tms_response_json = json.dumps({"simulated": True})
        _apply_local_outcome(db, conv, shipment, action, slots, {})
        db.commit()
        return _format_done_message(action, lang, shipment, slots, payment_link=shipment.payment_link)

    try:
        if action == "reattempt":
            res = await tms_client.schedule_reattempt(
                shipment.awb, payload["date"], payload["slot"], payload["note"],
                idempotency_key=op_key, api_key=tms_api_key,
            )
        elif action == "address_update":
            res = await tms_client.update_address(
                shipment.awb, payload["line1"], payload["landmark"], payload["city"], payload["pincode"],
                idempotency_key=op_key, api_key=tms_api_key,
            )
        elif action == "prepaid":
            res = await tms_client.switch_to_prepaid(
                shipment.awb, idempotency_key=op_key, api_key=tms_api_key,
            )
        elif action == "rto":
            res = await tms_client.confirm_rto(
                shipment.awb, payload["reason"], idempotency_key=op_key, api_key=tms_api_key,
            )
        else:
            res = await tms_client.opt_out(
                shipment.awb, idempotency_key=op_key, api_key=tms_api_key,
            )
    except TMSError as exc:
        record.last_error = exc.message
        if exc.uncertain_write:
            record.status = "UNCERTAIN"
            add_timeline(db, shipment.awb, "TMS_WRITE_UNCERTAIN", exc.message, conversation_id=conv.id)
            _enqueue_reconcile_job(db, shipment.awb, conv.id, op_key)
            db.commit()
            return render(TEMPLATES["write_pending"], lang)
        record.status = "FAILED"
        _set_state(conv, shipment, ConversationState.HUMAN_HANDOFF)
        add_timeline(db, shipment.awb, "TMS_WRITE_FAILED", exc.message, conversation_id=conv.id)
        db.commit()
        return render(TEMPLATES["close_politely"], lang)

    response_data = res.get("response") or {}
    record.status = "CONFIRMED"
    record.tms_response_json = json.dumps(response_data, ensure_ascii=False)
    _apply_local_outcome(db, conv, shipment, action, slots, response_data, reconciled=bool(res.get("reconciled")))
    db.commit()
    return _format_done_message(action, lang, shipment, slots, payment_link=shipment.payment_link)


def _enqueue_reconcile_job(db: Session, awb: str, conv_id: str, op_key: str) -> None:
    dedupe = f"rec:{op_key}"
    exists = db.scalar(select(BackgroundJob).where(BackgroundJob.dedupe_key == dedupe))
    if not exists:
        db.add(
            BackgroundJob(
                job_type="reconcile",
                dedupe_key=dedupe,
                awb=awb,
                conversation_id=conv_id,
                payload_json=json.dumps({"operation_key": op_key}),
                run_at=utcnow() + timedelta(seconds=30),
            )
        )


def _apply_local_outcome(
    db: Session,
    conv: Conversation,
    shipment: Shipment,
    action: str,
    slots: dict[str, Any],
    tms_resp: dict[str, Any],
    *,
    reconciled: bool = False,
) -> None:
    if action == "reattempt":
        shipment.next_attempt_date = slots["date"]
        shipment.next_attempt_slot = slots["slot"]
        shipment.tms_status = str(tms_resp.get("status") or "REATTEMPT_SCHEDULED")
        _set_state(conv, shipment, ConversationState.RESCUED)
    elif action == "address_update":
        shipment.address_line1 = slots["line1"]
        shipment.landmark = slots["landmark"]
        shipment.pincode = slots["pincode"]
        if slots.get("city"):
            shipment.city = slots["city"]
        _set_state(conv, shipment, ConversationState.RESCUED)
    elif action == "prepaid":
        shipment.payment_mode = str(tms_resp.get("payment_mode") or "PREPAID_PENDING")
        shipment.payment_link = tms_resp.get("payment_link") or shipment.payment_link or f"https://pay.dellivery.example/{shipment.awb}"
        _set_state(conv, shipment, ConversationState.RESCUED)
    elif action == "rto":
        shipment.tms_status = "RTO_CONFIRMED"
        _set_state(conv, shipment, ConversationState.RTO_CONFIRMED)
    elif action == "opt_out":
        shipment.opted_out = True
        _set_state(conv, shipment, ConversationState.OPTED_OUT)

    conv.outcome = action
    conv.resolved_at = utcnow()
    slots["awaiting_confirmation"] = False
    slots.pop("pending_action", None)
    _save_slots(conv, slots)

    note = " (reconciled after lost response)" if reconciled else ""
    add_timeline(
        db,
        shipment.awb,
        "TMS_WRITE_CONFIRMED",
        f"{action} confirmed{note}",
        conversation_id=conv.id,
        metadata={"reconciled": reconciled},
    )


def _format_done_message(
    action: str, lang: str, shipment: Shipment, slots: dict[str, Any], *, payment_link: str | None = None
) -> str:
    if action == "reattempt":
        return render(TEMPLATES["done_reattempt"], lang, awb=shipment.awb, date=slots["date"], slot=slots["slot"])
    if action == "address_update":
        return render(
            TEMPLATES["done_address"],
            lang,
            awb=shipment.awb,
            line1=slots["line1"],
            landmark=slots["landmark"],
            pincode=slots["pincode"],
        )
    if action == "prepaid":
        return render(TEMPLATES["done_prepaid"], lang, awb=shipment.awb, payment_link=payment_link or "")
    if action == "rto":
        return render(TEMPLATES["done_rto"], lang, awb=shipment.awb)
    return render(TEMPLATES["opt_out"], lang)


async def process_customer_message(
    db: Session,
    conversation_id: str,
    text: str,
    *,
    tms_client: TMSClient | None,
    agent: NDRAgent,
    tms_api_key: str | None = None,
) -> list[dict[str, str]]:
    async with _conv_lock(conversation_id):
        conv = db.get(Conversation, conversation_id)
        if not conv:
            raise ValueError(f"Conversation {conversation_id} not found")
        shipment = db.get(Shipment, conv.awb)
        if not shipment:
            raise ValueError(f"Shipment {conv.awb} not found")

        clean_text = (text or "").strip()
        if not clean_text:
            reply = render(TEMPLATES["ask_clarify"], conv.language, awb=shipment.awb)
            add_message(db, conv.id, "agent", reply)
            db.commit()
            return [{"text": reply}]

        # Save incoming message and cancel pending reminder immediately.
        add_message(db, conv.id, "customer", clean_text)
        _cancel_pending_reminders(db, conv.id)

        cur_state = ConversationState(conv.state)

        # Opted-out customers never receive another message.
        if cur_state == ConversationState.OPTED_OUT or shipment.opted_out:
            db.commit()
            return []

        # Human takeover pauses AI replies until explicitly returned.
        if conv.human_takeover or cur_state == ConversationState.HUMAN_HANDOFF:
            add_timeline(db, shipment.awb, "CUSTOMER_MESSAGE_PAUSED", "AI paused (human takeover)", conversation_id=conv.id)
            db.commit()
            return []

        slots = _load_slots(conv)
        history_rows = db.scalars(
            select(Message).where(Message.conversation_id == conv.id).order_by(Message.id.asc())
        ).all()
        history = [{"sender": m.sender, "text": m.text} for m in history_rows[:-1]]
        brand_tone, allowed_actions = _get_brand_config(db, shipment.brand)

        ext = await agent.extract(
            clean_text,
            reason_code=shipment.latest_reason_code,
            default_lang=conv.language,
            slots=slots,
            history=history,
            customer_name=shipment.customer_name,
            phone=shipment.customer_phone,
            address=shipment.address_line1,
            brand_tone=brand_tone,
        )
        conv.language = ext.language
        conv.llm_tokens_in += ext.tokens_in
        conv.llm_tokens_out += ext.tokens_out
        conv.llm_cost_inr = round(conv.llm_cost_inr + ext.cost_inr, 6)
        lang = conv.language

        # STOP works even if conversation is already in a terminal non-opt-out state.
        if ext.intent == "opt_out":
            reply = await _execute_confirmed_action(
                db, conv, shipment, "opt_out", slots, tms_client=tms_client, tms_api_key=tms_api_key
            )
            add_message(db, conv.id, "agent", reply, metadata={"intent": "opt_out"})
            db.commit()
            return [{"text": reply}]

        # Terminal states cannot silently reopen.
        if cur_state in TERMINAL_STATES:
            reply = render(TEMPLATES["already_closed"], lang, awb=shipment.awb)
            add_message(db, conv.id, "agent", reply)
            db.commit()
            return [{"text": reply}]

        if ext.intent == "close_politely":
            _set_state(conv, shipment, ConversationState.CLOSED)
            conv.outcome = "close_politely"
            conv.resolved_at = utcnow()
            reply = render(TEMPLATES["close_politely"], lang)
            add_timeline(db, shipment.awb, "CLOSED_POLITELY", "Abusive message; closed without write-back", conversation_id=conv.id)
            add_message(db, conv.id, "agent", reply, metadata={"intent": "close_politely"})
            db.commit()
            return [{"text": reply}]

        if ext.intent == "redirect":
            if not conv.outcome:
                conv.outcome = "redirect"
            reply = render(TEMPLATES["redirect"], lang, brand=shipment.brand, awb=shipment.awb)
            add_timeline(db, shipment.awb, "OFF_TOPIC_REDIRECT", "Steered back to delivery", conversation_id=conv.id)
            add_message(db, conv.id, "agent", reply, metadata={"intent": "redirect"})
            db.commit()
            return [{"text": reply}]

        if ext.intent == "no_promise":
            if not conv.outcome:
                conv.outcome = "no_promise"
            reply = render(TEMPLATES["no_promise"], lang, amount=shipment.cod_amount)
            add_timeline(db, shipment.awb, "NO_PROMISE_GUARD", "Declined discount/refund request", conversation_id=conv.id)
            add_message(db, conv.id, "agent", reply, metadata={"intent": "no_promise"})
            db.commit()
            return [{"text": reply}]

        if ext.intent == "reject":
            slots["awaiting_confirmation"] = False
            slots.pop("pending_action", None)
            _save_slots(conv, slots)
            reply = render(TEMPLATES["ask_clarify"], lang, awb=shipment.awb)
            add_message(db, conv.id, "agent", reply)
            db.commit()
            return [{"text": reply}]

        if ext.intent == "confirm" and slots.get("awaiting_confirmation") and slots.get("pending_action"):
            action = str(slots["pending_action"])
            reply = await _execute_confirmed_action(
                db, conv, shipment, action, slots, tms_client=tms_client, tms_api_key=tms_api_key
            )
            reply = _safe_reply(reply, lang, shipment.cod_amount)
            add_message(db, conv.id, "agent", reply, metadata={"action": action})
            db.commit()
            return [{"text": reply}]

        # Handle the 4 actionable customer flows (collect missing fields, validate, ask confirmation).
        if ext.intent == "prepaid" and "prepaid" in allowed_actions:
            slots["pending_action"] = "prepaid"
            slots["awaiting_confirmation"] = True
            _save_slots(conv, slots)
            reply = render(TEMPLATES["confirm_prepaid"], lang, awb=shipment.awb, amount=shipment.cod_amount)
        elif ext.intent == "rto" and "rto" in allowed_actions:
            slots["pending_action"] = "rto"
            slots["reason"] = ext.reason or "Customer declined order"
            slots["awaiting_confirmation"] = True
            _save_slots(conv, slots)
            reply = render(TEMPLATES["confirm_rto"], lang, awb=shipment.awb)
        elif ext.intent == "address_update" and "address_update" in allowed_actions:
            reply = await _handle_address_flow(db, conv, shipment, slots, ext, tms_client, tms_api_key)
        elif ext.intent == "reattempt" and "reattempt" in allowed_actions:
            reply = _handle_reattempt_flow(conv, shipment, slots, ext)
        else:
            reply = ext.reply_text or render(TEMPLATES["ask_clarify"], lang, awb=shipment.awb)

        reply = _safe_reply(reply, lang, shipment.cod_amount)
        add_message(db, conv.id, "agent", reply, metadata={"intent": ext.intent})
        db.commit()
        return [{"text": reply}]


def _handle_reattempt_flow(conv: Conversation, shipment: Shipment, slots: dict[str, Any], ext: Any) -> str:
    lang = conv.language
    slots["pending_action"] = "reattempt"
    slots["awaiting_confirmation"] = False
    valid_dates = ", ".join(valid_reattempt_dates())

    if ext.is_sunday_request:
        slots.pop("date", None)
        _save_slots(conv, slots)
        return render(TEMPLATES["invalid_date"], lang, valid_dates=valid_dates)

    if ext.date:
        ok, _ = validate_reattempt_date(ext.date)
        if not ok:
            slots.pop("date", None)
            _save_slots(conv, slots)
            return render(TEMPLATES["invalid_date"], lang, valid_dates=valid_dates)
        slots["date"] = ext.date
    elif ext.day_offset is not None:
        resolved, ok, _ = resolve_day_offset(ext.day_offset)
        if not ok:
            slots.pop("date", None)
            _save_slots(conv, slots)
            return render(TEMPLATES["invalid_date"], lang, valid_dates=valid_dates)
        slots["date"] = resolved

    if ext.slot and validate_slot(ext.slot):
        slots["slot"] = ext.slot.lower()

    if not slots.get("date"):
        _save_slots(conv, slots)
        return render(TEMPLATES["ask_date"], lang, slot=slots.get("slot", ""), valid_dates=valid_dates)
    if not slots.get("slot"):
        _save_slots(conv, slots)
        return render(TEMPLATES["ask_slot"], lang, date=slots["date"])

    slots["awaiting_confirmation"] = True
    _save_slots(conv, slots)
    return render(TEMPLATES["confirm_reattempt"], lang, awb=shipment.awb, date=slots["date"], slot=slots["slot"])


async def _handle_address_flow(
    db: Session,
    conv: Conversation,
    shipment: Shipment,
    slots: dict[str, Any],
    ext: Any,
    tms_client: TMSClient | None,
    tms_api_key: str | None,
) -> str:
    lang = conv.language
    slots["pending_action"] = "address_update"
    slots["awaiting_confirmation"] = False

    if ext.line1:
        slots["line1"] = ext.line1.strip()
    if ext.landmark:
        slots["landmark"] = ext.landmark.strip()
    if ext.city:
        slots["city"] = ext.city.strip()
    elif not slots.get("city"):
        slots["city"] = shipment.city

    if ext.pincode:
        pin = ext.pincode.strip()
        if not validate_pincode_format(pin):
            slots.pop("pincode", None)
            _save_slots(conv, slots)
            add_timeline(db, shipment.awb, "PINCODE_REJECTED", f"Invalid format: {pin}", conversation_id=conv.id)
            return render(TEMPLATES["invalid_pincode"], lang, pincode=pin)
        if tms_client:
            try:
                chk = await tms_client.check_pincode(pin, api_key=tms_api_key)
                if not chk.get("valid", False):
                    slots.pop("pincode", None)
                    _save_slots(conv, slots)
                    add_timeline(db, shipment.awb, "PINCODE_REJECTED", f"TMS invalid: {pin}", conversation_id=conv.id)
                    return render(TEMPLATES["invalid_pincode"], lang, pincode=pin)
                if not chk.get("serviceable", False):
                    slots.pop("pincode", None)
                    _save_slots(conv, slots)
                    add_timeline(db, shipment.awb, "PINCODE_UNSERVICEABLE", f"Unserviceable: {pin}", conversation_id=conv.id)
                    return render(TEMPLATES["unserviceable_pincode"], lang, pincode=pin)
            except TMSError:
                logger.warning("Pincode check failed transiently for %s", pin)
        slots["pincode"] = pin

    missing: list[str] = []
    if not slots.get("line1"):
        missing.append("house/street address")
    if not slots.get("landmark"):
        missing.append("landmark")
    if not slots.get("pincode"):
        missing.append("6-digit pincode")

    if missing:
        _save_slots(conv, slots)
        return render(TEMPLATES["ask_address_missing"], lang, missing=", ".join(missing))

    slots["awaiting_confirmation"] = True
    _save_slots(conv, slots)
    return render(
        TEMPLATES["confirm_address"],
        lang,
        awb=shipment.awb,
        line1=slots["line1"],
        landmark=slots["landmark"],
        city=slots.get("city") or shipment.city,
        pincode=slots["pincode"],
    )
