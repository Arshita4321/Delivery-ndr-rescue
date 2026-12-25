from datetime import datetime, timezone
from typing import Generator

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class BrandConfig(Base):
    __tablename__ = "brand_configs"

    brand_name: Mapped[str] = mapped_column(String(120), primary_key=True)
    tone: Mapped[str] = mapped_column(String(60), default="warm_concise")
    allowed_actions_json: Mapped[str] = mapped_column(
        Text, default='["reattempt","address_update","prepaid","rto","opt_out"]'
    )
    languages_json: Mapped[str] = mapped_column(Text, default='["en","hinglish","hi","ta"]')
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Shipment(Base):
    __tablename__ = "shipments"

    awb: Mapped[str] = mapped_column(String(64), primary_key=True)
    brand: Mapped[str] = mapped_column(String(120), index=True)
    city: Mapped[str] = mapped_column(String(80), default="")
    pincode: Mapped[str] = mapped_column(String(16), default="")
    address_line1: Mapped[str] = mapped_column(Text, default="")
    landmark: Mapped[str] = mapped_column(String(200), default="")
    payment_mode: Mapped[str] = mapped_column(String(32), default="COD")
    cod_amount: Mapped[int] = mapped_column(Integer, default=0)
    customer_name: Mapped[str] = mapped_column(String(120), default="")
    customer_phone: Mapped[str] = mapped_column(String(32), default="")
    customer_phone_masked: Mapped[str] = mapped_column(String(32), default="")
    preferred_language: Mapped[str | None] = mapped_column(String(24), nullable=True)
    latest_reason_code: Mapped[str] = mapped_column(String(64), index=True, default="")
    state: Mapped[str] = mapped_column(String(32), index=True, default="NEW")
    tms_status: Mapped[str] = mapped_column(String(48), default="NDR")
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    next_attempt_date: Mapped[str | None] = mapped_column(String(16), nullable=True)
    next_attempt_slot: Mapped[str | None] = mapped_column(String(24), nullable=True)
    payment_link: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class NDREvent(Base):
    __tablename__ = "ndr_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ndr_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    awb: Mapped[str] = mapped_column(String(64), ForeignKey("shipments.awb", ondelete="CASCADE"), index=True)
    reason_code: Mapped[str] = mapped_column(String(64), index=True)
    courier_remark: Mapped[str] = mapped_column(Text, default="")
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    attempted_at: Mapped[str] = mapped_column(String(64), default="")
    raw_status: Mapped[str] = mapped_column(String(32), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    awb: Mapped[str] = mapped_column(String(64), ForeignKey("shipments.awb", ondelete="CASCADE"), index=True)
    ndr_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(24), default="chat")
    language: Mapped[str] = mapped_column(String(24), default="en", index=True)
    state: Mapped[str] = mapped_column(String(32), default="NEW", index=True)
    outcome: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    slots_json: Mapped[str] = mapped_column(Text, default="{}")
    reminder_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    human_takeover: Mapped[bool] = mapped_column(Boolean, default=False)
    assigned_operator: Mapped[str | None] = mapped_column(String(120), nullable=True)
    llm_tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    llm_tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    llm_cost_inr: Mapped[float] = mapped_column(Float, default=0.0)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    sender: Mapped[str] = mapped_column(String(24))  # agent | customer | operator | system
    text: Mapped[str] = mapped_column(Text)
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation_key: Mapped[str] = mapped_column(String(180), unique=True, index=True)
    awb: Mapped[str] = mapped_column(String(64), ForeignKey("shipments.awb", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(32))
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(24), default="PENDING", index=True)  # PENDING|CONFIRMED|UNCERTAIN|FAILED
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    tms_response_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TimelineEvent(Base):
    __tablename__ = "timeline_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    awb: Mapped[str] = mapped_column(String(64), ForeignKey("shipments.awb", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    detail: Mapped[str] = mapped_column(Text, default="")
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SyncCheckpoint(Base):
    __tablename__ = "sync_checkpoints"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_page: Mapped[int] = mapped_column(Integer, default=1)
    cursor_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class BackgroundJob(Base):
    __tablename__ = "background_jobs"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_background_jobs_dedupe_key"),
        Index("ix_background_jobs_status_run_at", "status", "run_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_type: Mapped[str] = mapped_column(String(32))  # reminder | reconcile | poll
    dedupe_key: Mapped[str] = mapped_column(String(180))
    awb: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(24), default="PENDING")  # PENDING|RUNNING|DONE|FAILED|CANCELLED
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


def _normalize_database_url(database_url: str) -> str:
    if database_url.startswith("postgres://"):
        return database_url.replace("postgres://", "postgresql+psycopg://", 1)
    if database_url.startswith("postgresql://"):
        return database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    return database_url


def build_engine(database_url: str):
    database_url = _normalize_database_url(database_url)
    is_sqlite = database_url.startswith("sqlite")
    is_neon_pooler = "-pooler." in database_url or "pgbouncer=true" in database_url.lower()
    if is_sqlite:
        connect_args = {"check_same_thread": False}
    elif is_neon_pooler:
        # Disable client-side prepared statements when connecting via PgBouncer transaction pooling.
        connect_args = {"prepare_threshold": None}
    else:
        connect_args = {}

    engine_kwargs = {"connect_args": connect_args, "future": True}
    if not is_sqlite:
        engine_kwargs["pool_pre_ping"] = True

    engine = create_engine(database_url, **engine_kwargs)

    if is_sqlite:
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA busy_timeout=5000;")
            cur.close()

    return engine


def init_db(database_url: str):
    engine = build_engine(database_url)
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    return engine, session_factory


def get_session(session_factory: sessionmaker) -> Generator[Session, None, None]:
    db = session_factory()
    try:
        yield db
    finally:
        db.close()
