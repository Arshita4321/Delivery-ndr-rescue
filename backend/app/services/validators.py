import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
VALID_SLOTS = frozenset({"morning", "afternoon", "evening"})
_PINCODE_RE = re.compile(r"^\d{6}$")


def ist_today() -> date:
    return datetime.now(IST).date()


def valid_reattempt_dates(*, today: date | None = None) -> list[str]:
    base = today or ist_today()
    out: list[str] = []
    for offset in range(0, 4):
        d = base + timedelta(days=offset)
        if d.weekday() != 6:  # Exclude Sunday
            out.append(d.isoformat())
    return out


def validate_reattempt_date(date_str: str, *, today: date | None = None) -> tuple[bool, str | None]:
    base = today or ist_today()
    try:
        target = date.fromisoformat(date_str)
    except ValueError:
        return False, "invalid_format"
    if target < base:
        return False, "past_date"
    if target > base + timedelta(days=3):
        return False, "beyond_window"
    if target.weekday() == 6:
        return False, "sunday"
    return True, None


def resolve_day_offset(offset: int, *, today: date | None = None) -> tuple[str, bool, str | None]:
    base = today or ist_today()
    target = base + timedelta(days=offset)
    ok, reason = validate_reattempt_date(target.isoformat(), today=base)
    return target.isoformat(), ok, reason


def validate_slot(slot: str | None) -> bool:
    return bool(slot and slot.lower() in VALID_SLOTS)


def validate_pincode_format(pincode: str | None) -> bool:
    return bool(pincode and _PINCODE_RE.match(pincode.strip()))
