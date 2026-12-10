"""Sensitive-data detection: by column name and by the values themselves.

Levels
  restricted    PAN, Aadhaar, card numbers, bank accounts, IBAN, passport, passwords/secrets
  confidential  names, emails, phones, addresses, date of birth, IP, vehicle registration, salary

Value checks use real validation where one exists (Luhn for cards,
Verhoeff for Aadhaar), so random 12- or 16-digit IDs aren't flagged.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

# category -> (level, default masking method)
CATEGORIES: Dict[str, Dict[str, str]] = {
    "pan":          {"level": "restricted",   "method": "encrypt",   "label": "PAN"},
    "aadhaar":      {"level": "restricted",   "method": "encrypt",   "label": "Aadhaar"},
    "card_number":  {"level": "restricted",   "method": "encrypt",   "label": "Card number"},
    "bank_account": {"level": "restricted",   "method": "encrypt",   "label": "Bank account"},
    "iban":         {"level": "restricted",   "method": "encrypt",   "label": "IBAN"},
    "passport":     {"level": "restricted",   "method": "encrypt",    "label": "Passport"},
    "secret":       {"level": "restricted",   "method": "encrypt",    "label": "Password / secret"},
    "national_id":  {"level": "restricted",   "method": "encrypt",    "label": "National ID / SSN"},
    "email":        {"level": "confidential", "method": "partial",  "label": "Email"},
    "phone":        {"level": "confidential", "method": "partial",  "label": "Phone"},
    "person_name":  {"level": "confidential", "method": "partial",  "label": "Person name"},
    "address":      {"level": "confidential", "method": "redact",   "label": "Address"},
    "dob":          {"level": "confidential", "method": "generalize", "label": "Date of birth"},
    "ip_address":   {"level": "confidential", "method": "partial",  "label": "IP address"},
    "vehicle_reg":  {"level": "confidential", "method": "partial",  "label": "Vehicle registration"},
    "salary":       {"level": "confidential", "method": "generalize", "label": "Salary / income"},
}

LEVEL_ORDER = {"public": 0, "internal": 1, "confidential": 2, "restricted": 3}

# ------------------------------------------------------------------ validators
_VERHOEFF_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
_VERHOEFF_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]]


def verhoeff_ok(digits: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][int(ch)]]
    return c == 0


def luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


# -------------------------------------------------------------- value patterns
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(r"(?<![\w+])(?:\+91[\-\s]?|0)?[6-9]\d{9}(?!\d)|\+\d{1,3}[\-\s]?\d{6,12}(?!\d)")
PAN_RE = re.compile(r"\b[A-Z]{3}[PCHABGJLFT][A-Z]\d{4}[A-Z]\b")
AADHAAR_RE = re.compile(r"(?<!\d)[2-9]\d{3}[\s\-]?\d{4}[\s\-]?\d{4}(?!\d)")
CARD_RE = re.compile(r"(?<!\d)(?:\d[\s\-]?){13,19}(?!\d)")
IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")
IP_RE = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")
VEHICLE_RE = re.compile(r"\b[A-Z]{2}[\s\-]?\d{1,2}[\s\-]?[A-Z]{1,3}[\s\-]?\d{4}\b")
PASSPORT_RE = re.compile(r"^[A-PR-WY][1-9]\d\s?\d{4}[1-9]$")


def value_category(value: Any) -> Optional[str]:
    """Category of a single value, or None. Strict: the whole value must match."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or len(text) > 120:
        return None
    if EMAIL_RE.fullmatch(text):
        return "email"
    if PAN_RE.fullmatch(text.upper()) and text == text.upper():
        return "pan"
    digits = re.sub(r"[\s\-]", "", text)
    if digits.isdigit():
        if len(digits) == 12 and digits[0] in "23456789" and verhoeff_ok(digits) and AADHAAR_RE.fullmatch(text):
            return "aadhaar"
        if 13 <= len(digits) <= 19 and luhn_ok(digits) and CARD_RE.fullmatch(text):
            return "card_number"
    if PHONE_RE.fullmatch(text):
        return "phone"
    if IBAN_RE.fullmatch(text.replace(" ", "")) and not text.isdigit():
        return "iban"
    if IP_RE.fullmatch(text):
        return "ip_address"
    if VEHICLE_RE.fullmatch(text.upper()) and any(c.isalpha() for c in text):
        return "vehicle_reg"
    if PASSPORT_RE.fullmatch(text):
        return "passport"
    return None


# ---------------------------------------------------------------- name patterns
_NAME_RULES: List[tuple] = [
    (r"(^|_)(pan|pan_?no|pan_?number)($|_)", "pan"),
    (r"aadh?aa?r|uidai", "aadhaar"),
    (r"(card|cc|credit|debit)_?(no|num|number)|^pan_card$", "card_number"),
    (r"(account|acct|a/c|bank)_?(no|num|number)|^iban$|account_number", "bank_account"),
    (r"passport", "passport"),
    (r"password|passwd|pwd|secret|api_?key|token|otp|pin_?code_?hash", "secret"),
    (r"(^|_)(ssn|national_?id|tax_?id|voter_?id)($|_)", "national_id"),
    (r"e_?mail", "email"),
    (r"phone|mobile|msisdn|contact_?no|whatsapp|(^|_)tel($|_)", "phone"),
    (r"(^|_)(first|last|middle|full|customer|cust|owner|holder|patient|employee|contact|account)_?name($|_)|^name$", "person_name"),
    (r"address|street|addr_?line|(^|_)(pincode|pin_?code|zip|zip_?code|postal_?code)($|_)", "address"),
    (r"(^|_)(dob|date_?of_?birth|birth_?date|birthday)($|_)", "dob"),
    (r"(^|_)(ip|ip_?address|ip_?addr)($|_)", "ip_address"),
    (r"(registration|reg)_?(no|num|number)|vehicle_?(no|number)|number_?plate|license_?plate", "vehicle_reg"),
    (r"salary|income|ctc|wage|net_?pay", "salary"),
]
_COMPILED = [(re.compile(p, re.IGNORECASE), cat) for p, cat in _NAME_RULES]
# names that look sensitive but aren't (company/product/table names)
_NOT_PERSON = re.compile(r"(company|brand|model|product|branch|bank|city|state|country|table|file|"
                         r"column|schema|agent|pipeline|account_?name)", re.IGNORECASE)


def name_category(column: str) -> Optional[str]:
    col = column.strip()
    for pattern, cat in _COMPILED:
        if pattern.search(col):
            if cat == "person_name" and _NOT_PERSON.search(col) and col.lower() not in ("customer_name", "owner_name"):
                continue
            return cat
    return None


# ------------------------------------------------------------------- columns
def classify_column(column: str, values: Iterable[Any]) -> Optional[Dict[str, Any]]:
    """Decide whether a column is sensitive. Returns a suggestion or None.

    {category, level, method, label, by: 'name'|'values'|'name+values', match_ratio, sampled}
    """
    sample = [v for v in values if v is not None and str(v).strip() != ""][:500]
    counts: Dict[str, int] = {}
    for v in sample:
        cat = value_category(v)
        if cat:
            counts[cat] = counts.get(cat, 0) + 1
    by_values, ratio = None, 0.0
    if sample and counts:
        cat, n = max(counts.items(), key=lambda kv: kv[1])
        ratio = n / len(sample)
        # phones/vehicle regs/IPs need a strong majority; restricted IDs a clear share
        threshold = 0.3 if CATEGORIES[cat]["level"] == "restricted" else 0.6
        if ratio >= threshold:
            by_values = cat
    by_name = name_category(column)

    category = by_values or by_name
    if not category:
        return None
    meta = CATEGORIES[category]
    how = "name+values" if (by_values and by_name == by_values) else ("values" if by_values else "name")
    return {"category": category, "level": meta["level"], "method": meta["method"], "label": meta["label"],
            "by": how, "match_ratio": round(ratio, 3), "sampled": len(sample)}
