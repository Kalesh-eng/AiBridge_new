"""Masking functions and free-text scrubbing.

Methods
  partial     keep enough to recognise it: k****@gmail.com, ******3210, XXXX XXXX 1234
  redact      [REDACTED]
  tokenize    tok_5f2a91c0d3 — keyed hash, the same input always gives the same token,
              so joins and counts still work without exposing the value
  generalize  dates -> year, amounts -> a band (5L–10L)
  none        unchanged

scrub_text() replaces PII found in free text with placeholders like <<EMAIL_1>>
and returns a map so the original values can be put back into the AI's reply.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import os
import re
from typing import Any, Dict, Tuple

from . import detect

METHODS = ("encrypt", "partial", "redact", "tokenize", "generalize", "none")


def _key() -> bytes:
    key = os.getenv("MASKING_KEY") or os.getenv("SECRET_KEY") or "aibridge-masking-key"
    return key.encode()


def tokenize(value: Any) -> str:
    digest = hmac.new(_key(), str(value).encode(), hashlib.sha256).hexdigest()
    return f"tok_{digest[:12]}"


def _keep_last(text: str, n: int = 4, fill: str = "*") -> str:
    digits = re.sub(r"\D", "", text)
    if len(digits) <= n:
        return fill * len(text)
    return fill * (len(digits) - n) + digits[-n:]


def partial(value: Any, category: str = "") -> str:
    text = str(value)
    if category == "email" or detect.EMAIL_RE.fullmatch(text):
        user, _, domain = text.partition("@")
        return (user[:1] + "****@" + domain) if domain else "****"
    if category in ("phone", "bank_account"):
        return _keep_last(text, 4)
    if category == "card_number":
        digits = re.sub(r"\D", "", text)
        return "**** **** **** " + digits[-4:]
    if category == "aadhaar":
        return "XXXX XXXX " + re.sub(r"\D", "", text)[-4:]
    if category == "pan":
        return "XXXXX" + text[5:9] + "X" if len(text) == 10 else "XXXXXXXXXX"
    if category == "iban":
        return text[:2] + "*" * max(0, len(text) - 6) + text[-4:]
    if category == "ip_address":
        parts = text.split(".")
        return ".".join(parts[:2] + ["*", "*"]) if len(parts) == 4 else "*.*.*.*"
    if category == "vehicle_reg":
        compact = re.sub(r"[\s\-]", "", text)
        return compact[:4] + "****" + compact[-2:] if len(compact) > 6 else "****"
    if category == "person_name":
        return " ".join((w[:1] + "***") for w in text.split() if w) or "***"
    # generic: first character + stars
    return text[:1] + "*" * min(8, max(3, len(text) - 1))


def generalize(value: Any, category: str = "") -> Any:
    if isinstance(value, (dt.date, dt.datetime)):
        return value.year
    text = str(value)
    m = re.match(r"^(\d{4})-\d{2}-\d{2}", text) or re.match(r"^\d{1,2}[/\-]\d{1,2}[/\-](\d{4})$", text)
    if m:
        return int(m.group(1))
    try:
        number = float(re.sub(r"[^\d.\-]", "", text))
    except ValueError:
        return "[GENERALIZED]"
    bands = [(0, 100000, "<1L"), (100000, 500000, "1L–5L"), (500000, 1000000, "5L–10L"),
             (1000000, 2500000, "10L–25L"), (2500000, 5000000, "25L–50L"), (5000000, float("inf"), "50L+")]
    for lo, hi, label in bands:
        if lo <= number < hi:
            return label
    return "[GENERALIZED]"


def apply(value: Any, method: str, category: str = "") -> Any:
    if value is None or method == "none":
        return value
    if isinstance(value, str) and value.startswith("enc:"):
        return value  # already encrypted at load: safe to show, never re-masked
    if method == "encrypt":
        # Encryption happens at load (privacy.protect). A raw value seen at read time is shown partially masked.
        return partial(value, category)
    if method == "redact":
        return "[REDACTED]"
    if method == "tokenize":
        return tokenize(value)
    if method == "generalize":
        return generalize(value, category)
    return partial(value, category)


# ------------------------------------------------------------- free text
_TEXT_PATTERNS = [
    ("EMAIL", detect.EMAIL_RE, None),
    ("PAN", detect.PAN_RE, None),
    ("AADHAAR", detect.AADHAAR_RE, lambda s: detect.verhoeff_ok(re.sub(r"\D", "", s))),
    ("CARD", detect.CARD_RE, lambda s: 13 <= len(re.sub(r"\D", "", s)) <= 19 and detect.luhn_ok(re.sub(r"\D", "", s))),
    ("IBAN", detect.IBAN_RE, lambda s: not s.isdigit()),
    ("PHONE", detect.PHONE_RE, None),
]


def scrub_text(text: str, state: Dict[str, Any] = None) -> Tuple[str, Dict[str, str]]:
    """Replace PII in free text with <<KIND_n>> placeholders. Returns (text, placeholder -> original).

    Pass the same `state` dict for several texts (system + user prompt) so the same value
    gets the same placeholder everywhere and numbering never collides."""
    state = state if state is not None else {}
    mapping: Dict[str, str] = state.setdefault("mapping", {})
    reverse: Dict[str, str] = state.setdefault("reverse", {})
    counters: Dict[str, int] = state.setdefault("counters", {})
    if not text:
        return text, mapping

    def make_sub(kind: str, check):
        def _sub(m: re.Match) -> str:
            found = m.group(0)
            if found.startswith("<<") or (check and not check(found)):
                return found
            if found in reverse:
                return reverse[found]
            counters[kind] = counters.get(kind, 0) + 1
            placeholder = f"<<{kind}_{counters[kind]}>>"
            mapping[placeholder] = found
            reverse[found] = placeholder
            return placeholder
        return _sub

    for kind, pattern, check in _TEXT_PATTERNS:
        text = pattern.sub(make_sub(kind, check), text)
    return text, mapping


def restore_text(text: Any, mapping: Dict[str, str]) -> Any:
    """Put original values back into an AI reply (str, dict or list)."""
    if not mapping:
        return text
    if isinstance(text, str):
        for placeholder, original in mapping.items():
            text = text.replace(placeholder, original)
        return text
    if isinstance(text, dict):
        return {k: restore_text(v, mapping) for k, v in text.items()}
    if isinstance(text, list):
        return [restore_text(v, mapping) for v in text]
    return text


def redact_text(text: str) -> str:
    """One-way scrub for logs: PII replaced by its kind, never restorable."""
    scrubbed, mapping = scrub_text(text)
    for placeholder in mapping:
        scrubbed = scrubbed.replace(placeholder, "[" + placeholder.strip("<>").rsplit("_", 1)[0] + "]")
    return scrubbed


_TOKEN_IN_URL = re.compile(r"(token=)[A-Za-z0-9\-_\.]+")
_BEARER = re.compile(r"(Bearer\s+)[A-Za-z0-9\-_\.]+")


def redact_secrets(text: str) -> str:
    text = _TOKEN_IN_URL.sub(r"\1[REDACTED]", text)
    return _BEARER.sub(r"\1[REDACTED]", text)
