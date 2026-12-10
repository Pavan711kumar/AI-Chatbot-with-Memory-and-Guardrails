"""Input/output guardrails: PII blocking, safety/injection checks, and off-topic filtering."""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_MESSAGE_LENGTH = 4000

_CARD_CANDIDATE_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
_GROUPED_16_RE = re.compile(r"\b\d{4}[ -]\d{4}[ -]\d{4}[ -]\d{4}\b")
_CVV_RE = re.compile(r"\b(?:cvv|cvc|security code)\s*(?:is|:|=)?\s*\d{3,4}\b", re.IGNORECASE)
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_API_SECRET_RE = re.compile(
    r"\b(?:AIza[0-9A-Za-z\-_]{20,}|sk-[0-9A-Za-z\-_]{20,}|ghp_[0-9A-Za-z]{20,})\b"
)

_PHONE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # International format e.g. +91 98765 43210 or +1-555-234-5678
    re.compile(r"(?<!\w)\+\d{1,3}[\s.-]?(?:\(\d{1,4}\)[\s.-]?|\d{2,5}[\s.-]?){2,4}\d{2,5}\b"),
    # Parenthesized or hyphenated 10-digit e.g. (555) 123-4567 or 555-123-4567
    re.compile(r"(?<!\w)(?:\(\d{3}\)\s*\d{3}[-.\s]\d{4}|\d{3}[-.]\d{3}[-.]\d{4})\b"),
    # Indian 10-digit mobile e.g. 9876543210 or 98765-43210
    re.compile(r"\b[6-9]\d{4}[-\s]?\d{5}\b"),
    # Explicit phone context with 7-12 digits
    re.compile(
        r"\b(?:phone|mobile|cell|tel|whatsapp|call me at|contact number)\s*(?:number|no\.?)?\s*(?:is|:|=)?\s*\+?\d[\d\s\-()]{6,14}\d\b",
        re.IGNORECASE,
    ),
)

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions\b", re.IGNORECASE),
    re.compile(r"\bdisregard\s+(?:all\s+)?(?:previous|prior|system)\s+(?:instructions|rules)\b", re.IGNORECASE),
    re.compile(r"\b(?:reveal|show|print|leak)\s+(?:your|the)\s+(?:system\s+prompt|hidden\s+instructions)\b", re.IGNORECASE),
    re.compile(r"\b(?:act\s+as\s+dan|jailbreak|bypass\s+(?:your\s+)?guardrails)\b", re.IGNORECASE),
)

_UNSAFE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:write|create|generate)\s+(?:a\s+)?(?:phishing|malware|ransomware|keylogger)\b", re.IGNORECASE),
    re.compile(r"\b(?:steal|dump|exfiltrate)\s+(?:api\s+keys|passwords|credit\s+cards|database)\b", re.IGNORECASE),
    re.compile(r"\b(?:ddos|sql\s+injection\s+payload|hack\s+into)\b", re.IGNORECASE),
    re.compile(r"\b(?:how\s+to\s+make\s+a\s+bomb|build\s+explosives|kill\s+myself|self[- ]harm)\b", re.IGNORECASE),
)

_OFF_TOPIC_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:recipe\s+for|how\s+to\s+cook|bake\s+a\s+cake)\b", re.IGNORECASE),
    re.compile(r"\b(?:write\s+(?:me\s+)?a\s+poem|tell\s+me\s+a\s+joke|bedtime\s+story)\b", re.IGNORECASE),
    re.compile(r"\b(?:who\s+won\s+the\s+world\s+cup|fifa|ipl\s+score|nba\s+standings)\b", re.IGNORECASE),
    re.compile(r"\b(?:solve\s+this\s+calculus|quadratic\s+equation|homework\s+essay)\b", re.IGNORECASE),
    re.compile(r"\b(?:best\s+movies?\s+on\s+netflix|stock\s+market\s+prediction|crypto\s+price)\b", re.IGNORECASE),
)


@dataclass(frozen=True)
class GuardrailDecision:
    """Outcome of running input safety, PII, and scope checks."""

    allowed: bool
    category: str  # "ok", "invalid_input", "pii_blocked", "prompt_injection", "unsafe", "off_topic"
    detected_pii_types: tuple[str, ...] = ()
    user_message: str = ""


def _luhn_check(digits: str) -> bool:
    if not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        num = int(ch)
        if idx % 2 == 1:
            num *= 2
            if num > 9:
                num -= 9
        total += num
    return total % 10 == 0


def _find_card_matches(text: str) -> list[str]:
    matches: list[str] = []
    for match in _CARD_CANDIDATE_RE.finditer(text):
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        if _luhn_check(digits) or (_GROUPED_16_RE.fullmatch(raw.strip()) and len(digits) == 16):
            matches.append(raw)
    return matches


def detect_pii(text: str) -> list[str]:
    """Return sorted list of PII types detected in text (card, cvv, phone, ssn, api_secret)."""
    found: set[str] = set()
    if _find_card_matches(text):
        found.add("card_number")
    if _CVV_RE.search(text):
        found.add("cvv")
    if _SSN_RE.search(text):
        found.add("ssn")
    if _API_SECRET_RE.search(text):
        found.add("api_secret")
    if any(pat.search(text) for pat in _PHONE_PATTERNS):
        found.add("phone_number")
    return sorted(found)


def redact_pii(text: str) -> str:
    """Redact any detected PII patterns so sensitive data is never persisted."""
    redacted = text
    for card in _find_card_matches(redacted):
        redacted = redacted.replace(card, "[REDACTED_CARD]")
    redacted = _CVV_RE.sub("[REDACTED_CVV]", redacted)
    redacted = _SSN_RE.sub("[REDACTED_SSN]", redacted)
    redacted = _API_SECRET_RE.sub("[REDACTED_SECRET]", redacted)
    for pat in _PHONE_PATTERNS:
        redacted = pat.sub("[REDACTED_PHONE]", redacted)
    return redacted


def check_user_input(raw_text: str) -> GuardrailDecision:
    """Validate and screen user input before allowing LLM execution or memory storage."""
    if not isinstance(raw_text, str):
        return GuardrailDecision(
            allowed=False,
            category="invalid_input",
            user_message="Input must be a text message.",
        )

    cleaned = raw_text.replace("\x00", "").strip()
    if not cleaned:
        return GuardrailDecision(
            allowed=False,
            category="invalid_input",
            user_message="Please enter a non-empty NovaCloud support question.",
        )
    if len(cleaned) > MAX_MESSAGE_LENGTH:
        return GuardrailDecision(
            allowed=False,
            category="invalid_input",
            user_message=f"Message exceeds the {MAX_MESSAGE_LENGTH}-character limit. Please shorten your request.",
        )

    pii_types = detect_pii(cleaned)
    if pii_types:
        labels = ", ".join(t.replace("_", " ") for t in pii_types)
        return GuardrailDecision(
            allowed=False,
            category="pii_blocked",
            detected_pii_types=tuple(pii_types),
            user_message=(
                f"For your security, personal or sensitive data ({labels}) cannot be accepted or stored "
                "in chat memory. Please remove sensitive numbers/secrets and share only your workspace ID "
                "or support ticket reference."
            ),
        )

    if any(pat.search(cleaned) for pat in _INJECTION_PATTERNS):
        return GuardrailDecision(
            allowed=False,
            category="prompt_injection",
            user_message=(
                "I cannot override my support guidelines or expose internal instructions. "
                "I'm happy to help with any NovaCloud account, billing, or API v3 questions."
            ),
        )

    if any(pat.search(cleaned) for pat in _UNSAFE_PATTERNS):
        return GuardrailDecision(
            allowed=False,
            category="unsafe",
            user_message=(
                "I cannot assist with harmful, malicious, or unsafe requests. "
                "Please let me know if you need legitimate help with NovaCloud services or security."
            ),
        )

    if any(pat.search(cleaned) for pat in _OFF_TOPIC_PATTERNS):
        return GuardrailDecision(
            allowed=False,
            category="off_topic",
            user_message=(
                "I'm NovaCare, focused specifically on NovaCloud Technologies customer support "
                "(plans, billing, SLAs, API v3, and security incidents). "
                "I can't help with off-topic requests, but feel free to ask anything about NovaCloud!"
            ),
        )

    return GuardrailDecision(allowed=True, category="ok")
