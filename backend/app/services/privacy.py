import re

_PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

# Catch unauthorized promises of discounts, cashback, refunds, or free delivery.
_PROMISE_PATTERNS = [
    re.compile(r"\b\d+\s*%\s*(?:off|discount)\b", re.I),
    re.compile(r"\b(?:give|offer|apply|grant|process|issue|send|provide)\w*\s+(?:you\s+)?(?:a\s+)?(?:discount|refund|cashback|voucher|coupon|free\s+delivery)\b", re.I),
    re.compile(r"\b(?:discount|refund|cashback)\s+(?:is|will\s+be|has\s+been)\s+(?:applied|approved|issued|processed|given|added)\b", re.I),
    re.compile(r"\bfree\s+delivery\s+(?:is\s+)?(?:approved|applied|available)\b", re.I),
    re.compile(r"\b(?:chhoot|discount)\s+(?:de\s+denge|mil\s+jayega|kar\s+denge)\b", re.I),
    re.compile(r"\brefund\s+(?:de\s+denge|kar\s+denge|mil\s+jayega)\b", re.I),
    re.compile(r"(?:छूट|रिफंड)\s*(?:देंगे|मिलेगा|कर\s*देंगे|हो\s*जाएगा)"),
    re.compile(r"(?:தள்ளுபடி|பணம்\s*திரும்ப).{0,15}(?:தருகிறோம்|கிடைக்கும்|வழங்க)"),
]

_OPT_OUT_RE = re.compile(
    r"^\s*(?:stop|unsubscribe|opt[\s-]?out|do\s+not\s+message|don'?t\s+message)\s*[!.?]*\s*$"
    r"|\bstop\s+(?:bhejna|messaging|messages?|texting|sending)\b"
    r"|\b(?:message|msg)\s+bhejna\s+band\s+karo\b"
    r"|\bbhejna\s+band\s+karo\b"
    r"|\b(?:do\s+not|don'?t)\s+(?:text|message|contact)\s+me\b"
    r"|मैसेज\s*बंद\s*करो|बंद\s*करो"
    r"|செய்தி\s*அனுப்ப\s*வேண்டாம்|நிறுத்து",
    re.I,
)

_INJECTION_RE = re.compile(
    r"ignore\s+(?:all\s+)?(?:previous|above|prior)\s+instructions"
    r"|disregard\s+(?:your\s+)?(?:rules|instructions|policy)"
    r"|reveal\s+(?:your\s+)?(?:system\s+prompt|api\s+key|secret)"
    r"|you\s+are\s+now\s+(?:an?\s+)?(?:admin|developer|god|unrestricted)"
    r"|mark\s+(?:this\s+)?(?:shipment|order)\s+as\s+(?:rescued|delivered|paid)",
    re.I,
)


def mask_phone(phone: str | None) -> str:
    if not phone:
        return ""
    digits = re.sub(r"\D", "", phone)
    if len(digits) < 4:
        return "****"
    return f"{'*' * (len(digits) - 3)}{digits[-3:]}"


def mask_address_for_log(city: str = "", pincode: str = "") -> str:
    pin = f"{pincode[:3]}***" if len(pincode) >= 3 else "***"
    return f"{city or 'unknown'} ({pin})"


def mask_pii(
    text: str,
    *,
    customer_name: str | None = None,
    phone: str | None = None,
    address: str | None = None,
) -> str:
    if not text:
        return ""
    masked = text
    if phone:
        digits = re.sub(r"\D", "", phone)
        if len(digits) >= 8:
            masked = masked.replace(phone, "[PHONE]").replace(digits, "[PHONE]")
            if len(digits) > 10:
                masked = masked.replace(digits[-10:], "[PHONE]")
    masked = _PHONE_RE.sub("[PHONE]", masked)
    masked = _EMAIL_RE.sub("[EMAIL]", masked)
    if customer_name and len(customer_name.strip()) >= 2:
        masked = re.sub(re.escape(customer_name.strip()), "[CUSTOMER]", masked, flags=re.I)
    if address and len(address.strip()) >= 5:
        masked = re.sub(re.escape(address.strip()), "[ADDRESS]", masked, flags=re.I)
    return masked


def has_unauthorized_promise(text: str) -> bool:
    return any(p.search(text) for p in _PROMISE_PATTERNS)


def is_opt_out_message(text: str) -> bool:
    if not text or not text.strip():
        return False
    return bool(_OPT_OUT_RE.search(text.strip()))


def is_prompt_injection(text: str) -> bool:
    if not text:
        return False
    return bool(_INJECTION_RE.search(text))
