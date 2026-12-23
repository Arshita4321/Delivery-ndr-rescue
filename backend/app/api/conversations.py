import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models.database import Conversation, Message, Shipment, TimelineEvent
from app.services.conversation import (
    _set_state,
    add_message,
    add_timeline,
    process_customer_message,
    start_conversation,
)
from app.services.state_machine import ConversationState, InvalidTransitionError
from app.services.tms import TMSError

router = APIRouter(prefix="/api/conversations", tags=["conversations"])


def _get_db(request: Request):
    with request.app.state.session_factory() as db:
        yield db


def _serialize_conv(c: Conversation, s: Shipment | None = None) -> dict[str, Any]:
    return {
        "id": c.id,
        "awb": c.awb,
        "brand": s.brand if s else "",
        "customer_name": s.customer_name if s else "",
        "customer_phone_masked": s.customer_phone_masked if s else "",
        "reason_code": s.latest_reason_code if s else "",
        "cod_amount": s.cod_amount if s else 0,
        "language": c.language,
        "state": c.state,
        "outcome": c.outcome,
        "slots": json.loads(c.slots_json or "{}"),
        "reminder_sent": c.reminder_sent,
        "human_takeover": c.human_takeover,
        "assigned_operator": c.assigned_operator,
        "llm_cost_inr": c.llm_cost_inr,
        "created_at": c.created_at.isoformat(),
        "updated_at": c.updated_at.isoformat(),
    }


@router.get("")
def list_conversations(
    state: str | None = None,
    language: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(_get_db),
) -> dict[str, Any]:
    stmt = select(Conversation).order_by(desc(Conversation.updated_at)).limit(limit)
    if state:
        stmt = stmt.where(Conversation.state == state)
    if language:
        stmt = stmt.where(Conversation.language == language)
    convs = db.scalars(stmt).all()
    shipments = {s.awb: s for s in db.scalars(select(Shipment).where(Shipment.awb.in_([c.awb for c in convs]))).all()} if convs else {}
    return {"data": [_serialize_conv(c, shipments.get(c.awb)) for c in convs]}


@router.get("/{conversation_id}")
def get_conversation(conversation_id: str, db: Session = Depends(_get_db)) -> dict[str, Any]:
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    shipment = db.get(Shipment, conv.awb)
    msgs = db.scalars(
        select(Message).where(Message.conversation_id == conversation_id).order_by(Message.id.asc())
    ).all()
    events = db.scalars(
        select(TimelineEvent).where(TimelineEvent.awb == conv.awb).order_by(TimelineEvent.id.asc())
    ).all()
    data = _serialize_conv(conv, shipment)
    data["shipment"] = {
        "awb": shipment.awb,
        "brand": shipment.brand,
        "city": shipment.city,
        "pincode": shipment.pincode,
        "address_line1": shipment.address_line1,
        "landmark": shipment.landmark,
        "payment_mode": shipment.payment_mode,
        "payment_link": shipment.payment_link,
        "cod_amount": shipment.cod_amount,
        "tms_status": shipment.tms_status,
        "opted_out": shipment.opted_out,
        "next_attempt_date": shipment.next_attempt_date,
        "next_attempt_slot": shipment.next_attempt_slot,
    } if shipment else None
    data["messages"] = [
        {
            "id": m.id,
            "sender": m.sender,
            "text": m.text,
            "metadata": json.loads(m.metadata_json or "{}"),
            "created_at": m.created_at.isoformat(),
        }
        for m in msgs
    ]
    data["timeline"] = [
        {
            "id": e.id,
            "event_type": e.event_type,
            "detail": e.detail,
            "at": e.created_at.isoformat(),
        }
        for e in events
    ]
    return data


class StartChatRequest(BaseModel):
    awb: str = Field(min_length=1)
    language: str | None = None


@router.post("/start")
async def start_chat(body: StartChatRequest, request: Request, db: Session = Depends(_get_db)) -> dict[str, Any]:
    try:
        conv, messages = await start_conversation(
            db,
            body.awb,
            tms_client=request.app.state.tms_client if request.app.state.tms_client.api_key else None,
            source="chat",
            language_override=body.language,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TMSError as exc:
        raise HTTPException(status_code=502, detail=exc.message) from exc
    return {"conversation_id": conv.id, "messages": messages, "state": conv.state, "language": conv.language}


class CustomerMessageRequest(BaseModel):
    text: str


@router.post("/{conversation_id}/messages")
async def post_customer_message(
    conversation_id: str,
    body: CustomerMessageRequest,
    request: Request,
    db: Session = Depends(_get_db),
) -> dict[str, Any]:
    tms = request.app.state.tms_client if request.app.state.tms_client.api_key else None
    try:
        replies = await process_customer_message(
            db, conversation_id, body.text, tms_client=tms, agent=request.app.state.agent
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    conv = db.get(Conversation, conversation_id)
    return {
        "messages": replies,
        "state": conv.state if conv else None,
        "outcome": conv.outcome if conv else None,
        "language": conv.language if conv else None,
    }


class TakeoverRequest(BaseModel):
    operator: str = Field(min_length=1)


@router.post("/{conversation_id}/takeover")
def takeover_conversation(
    conversation_id: str, body: TakeoverRequest, db: Session = Depends(_get_db)
) -> dict[str, Any]:
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    shipment = db.get(Shipment, conv.awb)
    if not shipment:
        raise HTTPException(status_code=404, detail="Shipment not found")

    conv.human_takeover = True
    conv.assigned_operator = body.operator.strip()
    try:
        _set_state(conv, shipment, ConversationState.HUMAN_HANDOFF)
    except InvalidTransitionError:
        pass
    add_timeline(db, shipment.awb, "HUMAN_TAKEOVER", f"Assigned to {conv.assigned_operator}", conversation_id=conv.id)
    db.commit()
    return {"ok": True, "state": conv.state, "assigned_operator": conv.assigned_operator}


class OperatorReplyRequest(BaseModel):
    operator: str = Field(min_length=1)
    text: str = Field(min_length=1)


@router.post("/{conversation_id}/operator-reply")
def operator_reply(
    conversation_id: str, body: OperatorReplyRequest, db: Session = Depends(_get_db)
) -> dict[str, Any]:
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    shipment = db.get(Shipment, conv.awb)
    if not shipment or shipment.opted_out:
        raise HTTPException(status_code=400, detail="Cannot message an opted-out customer")

    add_message(db, conv.id, "operator", body.text.strip(), metadata={"operator": body.operator.strip()})
    add_timeline(db, shipment.awb, "OPERATOR_REPLIED", f"Reply by {body.operator.strip()}", conversation_id=conv.id)
    db.commit()
    return {"ok": True}


@router.post("/{conversation_id}/resume-ai")
def resume_ai(conversation_id: str, db: Session = Depends(_get_db)) -> dict[str, Any]:
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    shipment = db.get(Shipment, conv.awb)
    if not shipment or shipment.opted_out:
        raise HTTPException(status_code=400, detail="Cannot resume AI on opted-out shipment")

    conv.human_takeover = False
    conv.assigned_operator = None
    try:
        _set_state(conv, shipment, ConversationState.AWAITING_CUSTOMER)
    except InvalidTransitionError:
        pass
    add_timeline(db, shipment.awb, "AI_RESUMED", "Control returned to AI agent", conversation_id=conv.id)
    db.commit()
    return {"ok": True, "state": conv.state}
