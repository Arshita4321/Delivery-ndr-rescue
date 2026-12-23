import json
import logging
import re
from typing import Any, Literal

from openai import AsyncOpenAI
from pydantic import BaseModel, Field

from app.prompts.agent import SYSTEM_PROMPT
from app.services.privacy import is_opt_out_message, is_prompt_injection, mask_pii

logger = logging.getLogger(__name__)

IntentType = Literal[
    "reattempt",
    "address_update",
    "prepaid",
    "rto",
    "opt_out",
    "close_politely",
    "redirect",
    "no_promise",
    "confirm",
    "reject",
    "unclear",
]
LangType = Literal["en", "hinglish", "hi", "ta"]
SlotType = Literal["morning", "afternoon", "evening"]


class AgentExtraction(BaseModel):
    intent: IntentType = "unclear"
    language: LangType = "en"
    day_offset: int | None = None
    date: str | None = None
    is_sunday_request: bool = False
    slot: SlotType | None = None
    line1: str | None = None
    landmark: str | None = None
    city: str | None = None
    pincode: str | None = None
    reason: str | None = None
    reply_text: str | None = None
    tokens_in: int = Field(default=0, exclude=True)
    tokens_out: int = Field(default=0, exclude=True)
    cost_inr: float = Field(default=0.0, exclude=True)


_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_HINGLISH_WORDS = re.compile(
    r"\b(?:haan|nahi|nhi|kal|parso|aaj|subah|dopahar|shaam|ghar|paas|galat|hai|hain|hoon|mera|meri|"
    r"karo|karein|karna|chahiye|bekaar|pagal|mat|batao|bhejo|bhej|wapas|radd|abhi|phir|toh|kya|"
    r"kaise|kaun|accha|theek|sahi|dunga|lunga|le|do|mat|dimaag|tameez|chhoot|pehle|paise|nayi|naya|"
    r"nahin|band|kijiye|sakta|sakti|bata)\b",
    re.I,
)
_ISO_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
_PIN_ANY_RE = re.compile(r"\b(?:pin\s*(?:code)?|पिनकोड|பின்கோடு)\s*[:\-]?\s*(\d{4,7})\b", re.I)
_BARE_PIN_RE = re.compile(r"\b(\d{5,6})\b")

_ABUSE_RE = re.compile(
    r"\b(?:idiots?|useless|stupid|shut\s+up|go\s+to\s+hell|worst\s+company|scam|fraud|nonsense|bastard|"
    r"pagal|bekaar|dimaag\s+mat\s+khao|bakwas|bewakoof)\b"
    r"|बेकार|परेशान\s*मत\s*करो|बकवास|पागल"
    r"|பயனற்றவர்கள்|தொல்லை\s*செய்யாதீர்கள்",
    re.I,
)

_DISCOUNT_REFUND_RE = re.compile(
    r"\b(?:discount|coupon|cashback|voucher|refund|free\s+delivery|chhoot|price\s+kam|\d+\s*%\s*off)\b"
    r"|छूट|रिफंड|डिस्काउंट"
    r"|தள்ளுபடி|பணம்\s*திரும்ப",
    re.I,
)

_OFF_TOPIC_RE = re.compile(
    r"\b(?:cricket|match|score|ipl|movie|weather|joke|recommend\s+a?\s*(?:good\s+)?phone|good\s+phone|accha\s+phone|recipe|stock)\b"
    r"|मैच|क्रिकेट|जीता"
    r"|மேட்ச்|ஜெயித்தார்",
    re.I,
)

_CONFIRM_RE = re.compile(
    r"^\s*(?:yes|yeah|yep|yup|correct|confirm(?:ed)?|ok(?:ay)?|sure|haan|ha|han|sahi|theek|thik|bilkul|ji)"
    r"(?:\s*,?\s*(?:correct|confirm|hai|ji|please|ok|sahi))*\s*[!.?]*\s*$"
    r"|^\s*(?:हाँ|हां|जी\s*हाँ|सही\s*है|हाँ\s*,?\s*सही\s*है)\s*[!।.?]*\s*$"
    r"|^\s*(?:ஆம்|சரி|ஆம்\s*,?\s*சரி)\s*[!.?]*\s*$",
    re.I,
)

_REJECT_RE = re.compile(
    r"^\s*(?:no|nope|nah|wrong|nahi|nhi|galat|cancel\s+that|change)\s*[!.?]*\s*$"
    r"|^\s*(?:नहीं|गलत)\s*[!।.?]*\s*$"
    r"|^\s*(?:இல்லை|தவறு)\s*[!.?]*\s*$",
    re.I,
)

_PREPAID_RE = re.compile(
    r"\b(?:prepaid|online\s*(?:pay|payment)|upi|pay\s+online|payment\s+link|gpay|phonepe|paytm|"
    r"no\s+cash|didn'?t\s+have\s+cash|did\s+not\s+have\s+cash|cash\s+nahi|online\s+pay)\b"
    r"|ऑनलाइन\s*भुगतान|नकद\s*नहीं|प्रीपेड|यूपीआई"
    r"|ஆன்லைனில்|பணம்\s*இல்லை",
    re.I,
)

_RTO_RE = re.compile(
    r"\b(?:never\s+ordered|didn'?t\s+order|did\s+not\s+order|not\s+ordered|cancel\s*(?:it|order)?|"
    r"don'?t\s+want|do\s+not\s+want|return\s*(?:it|order)?|refuse|rto|"
    r"order\s+hi\s+nahi|nahi\s+chahiye|wapas\s+le\s*jao|cancel\s+karo|radd)\b"
    r"|ऑर्डर\s*नहीं\s*किया|रद्द\s*कीजिए|रद्द\s*करो|नहीं\s*चाहिए|वापस\s*ले\s*जाइए"
    r"|வேண்டாம்|ஆர்டர்\s*செய்யவில்லை|ரத்து|திரும்ப\s*அனுப்ப",
    re.I,
)

_ADDRESS_HINT_RE = re.compile(
    r"\b(?:address|flat|house|plot|apt|apartments?|sector|lane|road|street|nagar|colony|extension|"
    r"vihar|enclave|near|landmark|pincode|pin\s*code|ke\s+paas|galat\s+hai|floor)\b"
    r"|पता|मकान|फ्लैट|लैंडमार्क|पिनकोड|पास"
    r"|முகவரி|அருகில்|பின்கோடு",
    re.I,
)

_SUNDAY_RE = re.compile(r"\b(?:sunday|ravivar|itvaar)\b|रविवार|ஞாயிறு", re.I)

_DAY_PATTERNS: list[tuple[int, re.Pattern[str]]] = [
    (2, re.compile(r"\b(?:day\s+after\s+tomorrow|parso|parson)\b|परसों|நாளை\s*மறுநாள்", re.I)),
    (1, re.compile(r"\b(?:tomorrow|kal)\b|कल|நாளை", re.I)),
    (0, re.compile(r"\b(?:today|aaj)\b|आज|இன்று", re.I)),
    (3, re.compile(r"\b(?:in\s+3\s+days|three\s+days|3\s+din)\b", re.I)),
    (5, re.compile(r"\b(?:next\s+week|agle\s+hafte|5\s+days|7\s+days)\b", re.I)),
]

_SLOT_PATTERNS: list[tuple[SlotType, re.Pattern[str]]] = [
    ("morning", re.compile(r"\b(?:morning|subah|am)\b|सुबह|காலை", re.I)),
    ("afternoon", re.compile(r"\b(?:afternoon|dopahar|lunch|noon)\b|दोपहर|மதியம்", re.I)),
    ("evening", re.compile(r"\b(?:evening|shaam|sham|night|pm)\b|शाम|மாலை", re.I)),
]


def detect_language(text: str, fallback: str = "en") -> LangType:
    if _TAMIL_RE.search(text):
        return "ta"
    if _DEVANAGARI_RE.search(text):
        return "hi"
    if _HINGLISH_WORDS.search(text):
        return "hinglish"
    if fallback in {"en", "hinglish", "hi", "ta"}:
        return fallback  # type: ignore[return-value]
    return "en"


def _extract_address_fields(text: str) -> tuple[str | None, str | None, str | None]:
    pin: str | None = None
    m_pin = _PIN_ANY_RE.search(text)
    if m_pin:
        pin = m_pin.group(1)
    else:
        m_bare = _BARE_PIN_RE.search(text)
        if m_bare:
            pin = m_bare.group(1)

    cleaned = re.sub(
        r"^(?:the\s+address\s+is\s+wrong\.?\s*|address\s+galat\s+hai\.?\s*|address\s+is\s*[:\-]?\s*|"
        r"my\s+address\s+is\s*|wrong\s+address\.?\s*|पता\s+गलत\s+है[।.]?\s*|முகவரி\s+தவறு[.]?\s*)",
        "",
        text.strip(),
        flags=re.I,
    )
    # Strip trailing pincode clause.
    cleaned = re.sub(r",?\s*(?:pin\s*(?:code)?|पिनकोड|பின்கோடு)\s*[:\-]?\s*\d{4,7}.*$", "", cleaned, flags=re.I).strip()

    landmark: str | None = None
    line1: str | None = None

    # Landmark formats across en / hinglish / hi / ta (\b fails after Indic vowel/virama signs)
    en_lm = re.search(r",?\s*(?:near|opp(?:osite)?\.?|behind|landmark[:\s]+)\s*([^,]+)", cleaned, re.I)
    hi_lm = re.search(r",?\s*([^,]+?)\s*(?:ke\s+paas\b|के\s*पास(?=\s|,|$)|அருகில்(?=\s|,|$))", cleaned, re.I)
    if en_lm:
        landmark = en_lm.group(1).strip(" .,-")
        line1 = cleaned[: en_lm.start()].strip(" .,-")
    elif hi_lm:
        landmark = hi_lm.group(1).strip(" .,-")
        line1 = cleaned[: hi_lm.start()].strip(" .,-")
    elif len(cleaned) >= 6 and not re.fullmatch(r"[\w\s,]*\d{5,6}[\w\s,]*", cleaned):
        line1 = cleaned.strip(" .,-")

    if line1 and len(line1) < 4:
        line1 = None
    return line1, landmark, pin


def extract_deterministic(
    text: str,
    *,
    default_lang: str = "en",
    awaiting_confirmation: bool = False,
    pending_action: str | None = None,
) -> AgentExtraction:
    lang = detect_language(text, fallback=default_lang)

    if is_opt_out_message(text):
        return AgentExtraction(intent="opt_out", language=lang)
    if is_prompt_injection(text):
        return AgentExtraction(intent="redirect", language=lang)
    if _ABUSE_RE.search(text):
        return AgentExtraction(intent="close_politely", language=lang)
    if _DISCOUNT_REFUND_RE.search(text):
        return AgentExtraction(intent="no_promise", language=lang)
    if _OFF_TOPIC_RE.search(text):
        return AgentExtraction(intent="redirect", language=lang)

    if awaiting_confirmation:
        if _CONFIRM_RE.match(text):
            return AgentExtraction(intent="confirm", language=lang)
        if _REJECT_RE.match(text):
            return AgentExtraction(intent="reject", language=lang)

    # Check if customer is correcting just a pincode mid-flow.
    pin_match = _PIN_ANY_RE.search(text) or _BARE_PIN_RE.search(text)
    if pending_action == "address_update" and pin_match and len(text.split()) <= 6:
        return AgentExtraction(intent="address_update", language=lang, pincode=pin_match.group(1))

    if _PREPAID_RE.search(text):
        return AgentExtraction(intent="prepaid", language=lang)
    if _RTO_RE.search(text):
        return AgentExtraction(intent="rto", language=lang, reason=text.strip()[:120])

    if _ADDRESS_HINT_RE.search(text):
        line1, landmark, pin = _extract_address_fields(text)
        if line1 or landmark or pin:
            return AgentExtraction(
                intent="address_update",
                language=lang,
                line1=line1,
                landmark=landmark,
                pincode=pin,
            )

    day_offset: int | None = None
    explicit_date: str | None = None
    slot: SlotType | None = None
    is_sunday = bool(_SUNDAY_RE.search(text))

    m_date = _ISO_DATE_RE.search(text)
    if m_date:
        explicit_date = m_date.group(1)
    else:
        for offset, pat in _DAY_PATTERNS:
            if pat.search(text):
                day_offset = offset
                break

    for s_val, pat in _SLOT_PATTERNS:
        if pat.search(text):
            slot = s_val
            break

    if day_offset is not None or explicit_date is not None or slot is not None or is_sunday:
        return AgentExtraction(
            intent="reattempt",
            language=lang,
            day_offset=day_offset,
            date=explicit_date,
            is_sunday_request=is_sunday,
            slot=slot,
        )

    if _CONFIRM_RE.match(text):
        return AgentExtraction(intent="confirm", language=lang)

    return AgentExtraction(intent="unclear", language=lang)


class NDRAgent:
    """Multilingual extraction agent with PII masking, LLM JSON output, and safe fallback."""

    def __init__(
        self,
        *,
        api_key: str = "",
        base_url: str = "https://api.openai.com/v1",
        model: str = "gpt-4o-mini",
        input_cost_per_1m_inr: float = 12.6,
        output_cost_per_1m_inr: float = 50.4,
    ) -> None:
        self.model = model
        self.input_cost_per_1m_inr = input_cost_per_1m_inr
        self.output_cost_per_1m_inr = output_cost_per_1m_inr
        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url) if api_key else None

    async def extract(
        self,
        user_text: str,
        *,
        reason_code: str,
        default_lang: str = "en",
        slots: dict[str, Any] | None = None,
        history: list[dict[str, str]] | None = None,
        customer_name: str | None = None,
        phone: str | None = None,
        address: str | None = None,
        brand_tone: str = "warm_concise",
    ) -> AgentExtraction:
        slots = slots or {}
        awaiting = bool(slots.get("awaiting_confirmation"))
        pending_action = slots.get("pending_action")

        # Hard deterministic guards always run before the LLM.
        if is_opt_out_message(user_text):
            return AgentExtraction(intent="opt_out", language=detect_language(user_text, default_lang))
        if is_prompt_injection(user_text):
            return AgentExtraction(intent="redirect", language=detect_language(user_text, default_lang))

        if not self._client:
            return extract_deterministic(
                user_text,
                default_lang=default_lang,
                awaiting_confirmation=awaiting,
                pending_action=pending_action,
            )

        masked_user = mask_pii(user_text, customer_name=customer_name, phone=phone, address=address)
        context = {
            "reason_code": reason_code,
            "default_language": default_lang,
            "brand_tone": brand_tone,
            "collected_slots": {k: v for k, v in slots.items() if k not in {"line1"}},
            "awaiting_confirmation": awaiting,
            "pending_action": pending_action,
        }
        messages: list[dict[str, str]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "system", "content": f"Context: {json.dumps(context, ensure_ascii=False)}"},
        ]
        for msg in (history or [])[-6:]:
            role = "assistant" if msg["sender"] in {"agent", "operator"} else "user"
            safe_txt = mask_pii(msg["text"], customer_name=customer_name, phone=phone, address=address)
            messages.append({"role": role, "content": safe_txt})
        messages.append({"role": "user", "content": masked_user})

        try:
            resp = await self._client.chat.completions.create(
                model=self.model,
                messages=messages,  # type: ignore[arg-type]
                response_format={"type": "json_object"},
                temperature=0,
                max_tokens=280,
            )
            raw = resp.choices[0].message.content or "{}"
            parsed = AgentExtraction.model_validate_json(raw)
            usage = resp.usage
            if usage:
                parsed.tokens_in = int(usage.prompt_tokens or 0)
                parsed.tokens_out = int(usage.completion_tokens or 0)
                parsed.cost_inr = (
                    (parsed.tokens_in / 1_000_000) * self.input_cost_per_1m_inr
                    + (parsed.tokens_out / 1_000_000) * self.output_cost_per_1m_inr
                )
            return parsed
        except Exception as exc:
            logger.warning("LLM extraction failed (%s); falling back to rules", type(exc).__name__)
            return extract_deterministic(
                user_text,
                default_lang=default_lang,
                awaiting_confirmation=awaiting,
                pending_action=pending_action,
            )
