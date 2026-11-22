"""Valid values per category column, and fixes for the variants that mean the same thing.

1. Case/spacing variants ('PETROL', 'petrol ', 'Petrol') -> the most common spelling. Safe: meaning unchanged.
2. Rare near-spellings of a much more common value ('electrik' -> 'Electric'): fuzzy match, needs approval.
3. Optionally the AI groups remaining synonyms ('Gas' -> 'Petrol'): always needs approval.

Nothing is hard-coded: the reference list for every column is learned from that column's own values.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple

from . import config

_SPACE = re.compile(r"[\s_\-\.]+")
_DIGITS = re.compile(r"\d+")


def norm(value: str) -> str:
    return _SPACE.sub(" ", str(value).strip().casefold()).strip()


def similarity(a: str, b: str) -> float:
    a, b = norm(a), norm(b)
    try:
        from rapidfuzz.distance import JaroWinkler  # optional; difflib is the fallback

        return max(JaroWinkler.normalized_similarity(a, b) * 0.95, SequenceMatcher(None, a, b).ratio())
    except Exception:
        return SequenceMatcher(None, a, b).ratio()


def _preferred(variants: List[Tuple[str, int]]) -> str:
    """Most common spelling; ties go to Mixed case, then the trimmed, shorter one."""
    def rank(item):
        v, n = item
        mixed = v != v.upper() and v != v.lower()
        return (-n, not mixed, v != v.strip(), len(v), v)
    return sorted(variants, key=rank)[0][0]


def is_candidate(col: Dict[str, Any]) -> bool:
    return (col.get("semantic_type") in ("category", "geo", "flag")
            and col.get("kind") in ("text", "other")
            and bool(col.get("values_complete")) and len(col.get("top_values") or []) >= 2)


def propose(col: Dict[str, Any]) -> Dict[str, Any]:
    """{"valid_values": [...], "maps": [{raw_value, canonical_value, method, confidence, rows}]}"""
    counts: Dict[str, int] = {t["value"]: int(t["count"]) for t in col.get("top_values") or [] if t["value"] is not None}
    groups: Dict[str, List[Tuple[str, int]]] = {}
    for v, n in counts.items():
        groups.setdefault(norm(v), []).append((v, n))
    maps: List[Dict[str, Any]] = []
    canon: Dict[str, Tuple[str, int]] = {}  # norm -> (canonical spelling, total rows)
    for key, variants in groups.items():
        best = _preferred(variants)
        canon[key] = (best, sum(n for _, n in variants))
        for v, n in variants:
            if v != best:
                method = "case" if v.strip().casefold() == best.strip().casefold() else "spacing"
                maps.append({"raw_value": v, "canonical_value": best, "method": method,
                             "confidence": 0.99, "rows": n})

    # rare near-spellings of a common value
    ordered = sorted(canon.items(), key=lambda kv: -kv[1][1])
    merged: Dict[str, str] = {}
    for key, (spelling, total) in reversed(ordered):  # rarest first
        if len(key) < 4 or key in merged:
            continue
        best: Optional[Tuple[float, str]] = None
        for other, (o_spelling, o_total) in ordered:
            if other == key or other in merged or o_total < total * config.FUZZY_FREQ_RATIO or len(other) < 4:
                continue
            if _DIGITS.findall(key) != _DIGITS.findall(other):
                continue  # 'Model 3' vs 'Model 5' are different things
            if key in other or other in key:
                if abs(len(key) - len(other)) > 2:
                    continue  # 'male' inside 'female': not a typo
            score = similarity(key, other)
            if score >= config.FUZZY_MIN and (best is None or score > best[0]):
                best = (score, other)
        if best:
            target = canon[best[1]][0]
            merged[key] = best[1]
            for v, n in groups[key]:
                maps = [m for m in maps if m["raw_value"] != v]
                maps.append({"raw_value": v, "canonical_value": target, "method": "fuzzy",
                             "confidence": round(best[0] * 0.95, 3), "rows": n})
    valid = sorted({spelling for key, (spelling, _) in canon.items() if key not in merged})
    return {"valid_values": valid, "maps": maps}


def apply_ai_groups(result: Dict[str, Any], groups: List[Dict[str, Any]], counts: Dict[str, int]) -> Dict[str, Any]:
    """Merge AI-suggested synonyms: [{"canonical": "Petrol", "variants": ["Gas"]}]. Only values that exist."""
    valid = list(result["valid_values"])
    mapped = {m["raw_value"] for m in result["maps"]}
    for g in groups or []:
        target = str(g.get("canonical") or "")
        if target not in valid:
            continue
        for v in g.get("variants") or []:
            v = str(v)
            if v == target or v not in valid or v in mapped:
                continue
            result["maps"].append({"raw_value": v, "canonical_value": target, "method": "ai",
                                   "confidence": 0.7, "rows": counts.get(v, 0)})
            valid.remove(v)
            mapped.add(v)
            # earlier case variants of the synonym follow it
            for m in result["maps"]:
                if m["canonical_value"] == v:
                    m["canonical_value"], m["method"], m["confidence"] = target, "ai", 0.7
    result["valid_values"] = sorted(valid)
    return result


def resolve_new_value(value: str, valid: List[str]) -> Optional[Tuple[str, str, float]]:
    """At load time: a value not seen before. Returns (canonical, method, confidence) or None."""
    key = norm(value)
    for v in valid:
        if norm(v) == key:
            return v, "case", 0.99
    best: Optional[Tuple[float, str]] = None
    for v in valid:
        if len(key) < 4 or _DIGITS.findall(key) != _DIGITS.findall(norm(v)):
            continue
        s = similarity(value, v)
        if s >= config.FUZZY_MIN and (best is None or s > best[0]):
            best = (s, v)
    return (best[1], "fuzzy", round(best[0] * 0.95, 3)) if best else None
