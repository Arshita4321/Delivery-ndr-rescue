import json
import statistics
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models.database import BrandConfig, Conversation, NDREvent, Shipment, TimelineEvent
from app.services.conversation import ingest_ndr
from app.services.scheduler import poll_ndrs_once
from app.services.tms import TMSError

router = APIRouter(prefix="/api", tags=["shipments"])


def _get_db(request: Request):
    with request.app.state.session_factory() as db:
        yield db


def _serialize_shipment(s: Shipment, conv: Conversation | None = None) -> dict[str, Any]:
    return {
        "awb": s.awb,
        "brand": s.brand,
        "city": s.city,
        "pincode": s.pincode,
        "customer_name": s.customer_name,
        "customer_phone_masked": s.customer_phone_masked,
        "payment_mode": s.payment_mode,
        "cod_amount": s.cod_amount,
        "reason_code": s.latest_reason_code,
        "state": s.state,
        "tms_status": s.tms_status,
        "opted_out": s.opted_out,
        "next_attempt_date": s.next_attempt_date,
        "next_attempt_slot": s.next_attempt_slot,
        "payment_link": s.payment_link,
        "language": conv.language if conv else (s.preferred_language or "en"),
        "outcome": conv.outcome if conv else None,
        "conversation_id": conv.id if conv else None,
        "human_takeover": conv.human_takeover if conv else False,
        "assigned_operator": conv.assigned_operator if conv else None,
        "last_activity": (conv.updated_at if conv else s.updated_at).isoformat(),
    }


@router.get("/metrics")
def get_metrics(db: Session = Depends(_get_db)) -> dict[str, Any]:
    shipments = db.scalars(select(Shipment)).all()
    convs = db.scalars(select(Conversation)).all()

    total_ndr = len(shipments)
    contacted_awbs = {c.awb for c in convs}
    contacted = len(contacted_awbs)

    resolved_states = {"RESCUED", "RTO_CONFIRMED", "OPTED_OUT", "CLOSED"}
    resolved_shipments = [s for s in shipments if s.state in resolved_states]
    rescued = sum(1 for s in shipments if s.state == "RESCUED")
    rto_count = sum(1 for s in shipments if s.state == "RTO_CONFIRMED")
    opted_out = sum(1 for s in shipments if s.opted_out or s.state == "OPTED_OUT")
    handoff = sum(1 for s in shipments if s.state == "HUMAN_HANDOFF")
    write_pending = sum(1 for s in shipments if s.state == "WRITE_PENDING")

    resolve_minutes: list[float] = []
    total_cost_inr = 0.0
    for c in convs:
        total_cost_inr += float(c.llm_cost_inr or 0.0)
        if c.resolved_at and c.created_at:
            delta = (c.resolved_at - c.created_at).total_seconds() / 60.0
            if delta >= 0:
                resolve_minutes.append(round(delta, 2))

    by_reason: dict[str, int] = {}
    by_brand: dict[str, int] = {}
    by_lang: dict[str, int] = {}
    for s in shipments:
        by_reason[s.latest_reason_code] = by_reason.get(s.latest_reason_code, 0) + 1
        by_brand[s.brand] = by_brand.get(s.brand, 0) + 1
    for c in convs:
        by_lang[c.language] = by_lang.get(c.language, 0) + 1

    rescued_pct = round((rescued / contacted) * 100, 1) if contacted else 0.0
    median_ttr_min = round(statistics.median(resolve_minutes), 1) if resolve_minutes else 0.0
    cost_per_rescued = round(total_cost_inr / rescued, 4) if rescued else 0.0

    return {
        "total_ndr": total_ndr,
        "contacted": contacted,
        "resolved": len(resolved_shipments),
        "rescued": rescued,
        "rescued_pct": rescued_pct,
        "rto_count": rto_count,
        "opted_out_count": opted_out,
        "human_handoff_count": handoff,
        "write_pending_count": write_pending,
        "median_time_to_resolve_minutes": median_ttr_min,
        "total_llm_cost_inr": round(total_cost_inr, 4),
        "cost_per_rescued_inr": cost_per_rescued,
        "by_reason": by_reason,
        "by_brand": by_brand,
        "by_language": by_lang,
    }


@router.get("/shipments")
def list_shipments(
    reason_code: str | None = None,
    state: str | None = None,
    language: str | None = None,
    brand: str | None = None,
    date: str | None = None,
    search: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(_get_db),
) -> dict[str, Any]:
    stmt = select(Shipment).order_by(desc(Shipment.updated_at)).limit(limit)
    if reason_code:
        stmt = stmt.where(Shipment.latest_reason_code == reason_code)
    if state:
        stmt = stmt.where(Shipment.state == state)
    if brand:
        stmt = stmt.where(Shipment.brand == brand)
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(Shipment.awb.ilike(pattern) | Shipment.customer_name.ilike(pattern))

    shipments = db.scalars(stmt).all()
    convs = db.scalars(select(Conversation).order_by(desc(Conversation.updated_at))).all()
    latest_conv: dict[str, Conversation] = {}
    for c in convs:
        if c.awb not in latest_conv:
            latest_conv[c.awb] = c

    items = []
    for s in shipments:
        conv = latest_conv.get(s.awb)
        eff_lang = conv.language if conv else (s.preferred_language or "en")
        if language and eff_lang != language:
            continue
        if date:
            ts = (conv.updated_at if conv else s.updated_at).date().isoformat()
            if ts != date:
                continue
        items.append(_serialize_shipment(s, conv))

    return {"data": items, "count": len(items)}


@router.get("/shipments/{awb}")
def get_shipment_detail(awb: str, db: Session = Depends(_get_db)) -> dict[str, Any]:
    shipment = db.get(Shipment, awb)
    if not shipment:
        raise HTTPException(status_code=404, detail="Shipment not found")
    conv = db.scalar(
        select(Conversation).where(Conversation.awb == awb).order_by(desc(Conversation.created_at))
    )
    events = db.scalars(
        select(TimelineEvent).where(TimelineEvent.awb == awb).order_by(TimelineEvent.id.asc())
    ).all()
    ndrs = db.scalars(select(NDREvent).where(NDREvent.awb == awb).order_by(NDREvent.id.asc())).all()
    data = _serialize_shipment(shipment, conv)
    data["address"] = {
        "line1": shipment.address_line1,
        "landmark": shipment.landmark,
        "city": shipment.city,
        "pincode": shipment.pincode,
    }
    data["timeline"] = [
        {
            "id": e.id,
            "event_type": e.event_type,
            "detail": e.detail,
            "metadata": json.loads(e.metadata_json or "{}"),
            "at": e.created_at.isoformat(),
        }
        for e in events
    ]
    data["ndr_events"] = [
        {
            "ndr_id": n.ndr_id,
            "reason_code": n.reason_code,
            "courier_remark": n.courier_remark,
            "attempt_no": n.attempt_no,
            "attempted_at": n.attempted_at,
        }
        for n in ndrs
    ]
    return data


class SyncRequest(BaseModel):
    max_pages: int = Field(default=1, ge=1, le=5)
    per_page: int = Field(default=20, ge=1, le=50)


@router.post("/sync")
async def trigger_sync(body: SyncRequest, request: Request, db: Session = Depends(_get_db)) -> dict[str, Any]:
    tms_client = request.app.state.tms_client
    if not tms_client.api_key:
        raise HTTPException(status_code=400, detail="TMS_API_KEY is not configured")
    try:
        count = await poll_ndrs_once(db, tms_client, max_pages=body.max_pages, per_page=body.per_page)
    except TMSError as exc:
        raise HTTPException(status_code=502, detail=exc.message) from exc
    return {"ingested": count}


@router.post("/webhooks/tms")
def tms_webhook(payload: dict[str, Any], db: Session = Depends(_get_db)) -> dict[str, Any]:
    ndr = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not ndr.get("awb"):
        raise HTTPException(status_code=400, detail="Missing awb in webhook payload")
    _, is_new = ingest_ndr(db, ndr, source="webhook")
    return {"ok": True, "is_new": is_new}


class BrandConfigPayload(BaseModel):
    brand_name: str = Field(min_length=1)
    tone: str = "warm_concise"
    allowed_actions: list[str] = Field(default_factory=lambda: ["reattempt", "address_update", "prepaid", "rto", "opt_out"])
    languages: list[str] = Field(default_factory=lambda: ["en", "hinglish", "hi", "ta"])


@router.get("/brands")
def list_brands(db: Session = Depends(_get_db)) -> dict[str, Any]:
    rows = db.scalars(select(BrandConfig).order_by(BrandConfig.brand_name)).all()
    return {
        "data": [
            {
                "brand_name": r.brand_name,
                "tone": r.tone,
                "allowed_actions": json.loads(r.allowed_actions_json or "[]"),
                "languages": json.loads(r.languages_json or "[]"),
            }
            for r in rows
        ]
    }


@router.put("/brands")
def upsert_brand(body: BrandConfigPayload, db: Session = Depends(_get_db)) -> dict[str, Any]:
    row = db.get(BrandConfig, body.brand_name)
    if not row:
        row = BrandConfig(brand_name=body.brand_name)
        db.add(row)
    row.tone = body.tone
    row.allowed_actions_json = json.dumps(body.allowed_actions)
    row.languages_json = json.dumps(body.languages)
    db.commit()
    return {"ok": True, "brand_name": body.brand_name}
