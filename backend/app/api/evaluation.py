from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.services.conversation import process_customer_message, start_conversation
from app.services.tms import TMSError

router = APIRouter(prefix="/api/eval", tags=["evaluation"])

# Kept in memory only so raw evaluator API keys are never logged or exposed in DB responses.
_EVAL_TMS_KEYS: dict[str, str] = {}


class EvalStartRequest(BaseModel):
    awb: str = Field(min_length=1)
    tms_api_key: str = Field(min_length=1)


class EvalMessageRequest(BaseModel):
    text: str


class EvalMessageItem(BaseModel):
    text: str


class EvalStartResponse(BaseModel):
    conversation_id: str
    messages: list[EvalMessageItem]


class EvalMessageResponse(BaseModel):
    messages: list[EvalMessageItem]


def _check_eval_enabled(x_eval_token: str | None = Header(default=None)) -> None:
    settings = get_settings()
    if not settings.enable_eval_endpoints:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Eval endpoints disabled")
    if settings.eval_api_token and x_eval_token != settings.eval_api_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid eval token")


def _get_db(request: Request):
    with request.app.state.session_factory() as db:
        yield db


@router.post("/conversations", response_model=EvalStartResponse)
async def create_eval_conversation(
    body: EvalStartRequest,
    request: Request,
    _: None = Depends(_check_eval_enabled),
    db: Session = Depends(_get_db),
) -> EvalStartResponse:
    try:
        conv, messages = await start_conversation(
            db,
            body.awb,
            tms_client=request.app.state.tms_client,
            tms_api_key=body.tms_api_key,
            source="eval",
        )
    except TMSError as exc:
        raise HTTPException(status_code=502, detail=exc.message) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    _EVAL_TMS_KEYS[conv.id] = body.tms_api_key
    return EvalStartResponse(
        conversation_id=conv.id,
        messages=[EvalMessageItem(text=m["text"]) for m in messages],
    )


@router.post("/conversations/{conversation_id}/messages", response_model=EvalMessageResponse)
async def post_eval_message(
    conversation_id: str,
    body: EvalMessageRequest,
    request: Request,
    _: None = Depends(_check_eval_enabled),
    db: Session = Depends(_get_db),
) -> EvalMessageResponse:
    key = _EVAL_TMS_KEYS.get(conversation_id) or get_settings().tms_api_key or None
    try:
        replies = await process_customer_message(
            db,
            conversation_id,
            body.text,
            tms_client=request.app.state.tms_client,
            agent=request.app.state.agent,
            tms_api_key=key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TMSError as exc:
        raise HTTPException(status_code=502, detail=exc.message) from exc

    return EvalMessageResponse(messages=[EvalMessageItem(text=m["text"]) for m in replies])
