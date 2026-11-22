"""What each column is, from its name, type and values: no domain knowledge.

semantic_type (what the values are)
  identifier, foreign_key, measure, money, percentage, count, year, date, datetime, time, flag,
  category, geo, email, phone, person_name, address, url, sensitive_id, free_text, code, json, attribute
column_role (how analysts use it)
  key, foreign_key, measure, dimension, date, attribute
table_role
  fact, dimension, bridge, staging, log, other
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import config

_SPLIT = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")

ID_TOKENS = {"id", "key", "pk", "uuid", "guid", "code", "no", "num", "number", "ref", "sk"}
MONEY_TOKENS = {"price", "amount", "amt", "cost", "revenue", "sales", "salary", "fee", "fees", "income",
                "value", "total", "balance", "payment", "premium", "profit", "margin", "spend", "budget",
                "mrp", "tax", "discount", "charge", "charges", "fare", "rent", "wage", "loan", "emi"}
COUNT_TOKENS = {"count", "qty", "quantity", "units", "volume", "number", "num", "cnt", "km", "kms",
                "mileage", "distance", "weight", "age", "duration", "score", "rating", "hours", "days"}
PCT_TOKENS = {"pct", "percent", "percentage", "rate", "ratio", "share"}
GEO_TOKENS = {"city", "state", "country", "region", "zone", "district", "town", "village", "province",
              "pincode", "zipcode", "zip", "postcode", "postal", "lat", "latitude", "lng", "lon", "longitude",
              "location", "area", "territory", "branch", "county"}
DATE_TOKENS = {"date", "dt", "day", "time", "timestamp", "ts", "at", "on", "created", "updated", "modified"}
YEAR_TOKENS = {"year", "yr", "yyyy"}
FLAG_VALUES = {"y", "n", "yes", "no", "true", "false", "t", "f", "0", "1"}

# privacy.detect categories -> semantic types
PRIVACY_TYPES = {"email": "email", "phone": "phone", "person_name": "person_name", "address": "address",
                 "dob": "date", "ip_address": "code", "vehicle_reg": "code", "salary": "money",
                 "pan": "sensitive_id", "aadhaar": "sensitive_id", "card_number": "sensitive_id",
                 "bank_account": "sensitive_id", "iban": "sensitive_id", "passport": "sensitive_id",
                 "national_id": "sensitive_id", "secret": "sensitive_id"}

_DATE_TEXT = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}([ T]\d{1,2}:\d{2}(:\d{2})?.*)?$|"
                        r"^\d{1,2}[/-]\d{1,2}[/-]\d{2,4}( \d{1,2}:\d{2}(:\d{2})?)?$")
_NUMBER_TEXT = re.compile(r"^\s*[-+]?[$€£₹¥]?\s?[-+]?\d[\d,]*(\.\d+)?\s*%?\s*$")
_URL = re.compile(r"^https?://", re.I)
_CODE = re.compile(r"^[A-Z0-9][A-Z0-9_\-/.]*$")


def tokens(name: str) -> List[str]:
    """'Fuel_Type' -> ['fuel', 'type'], 'custID' -> ['cust', 'id'], 'listed_on2' -> ['listed', 'on', '2']"""
    out: List[str] = []
    for part in re.split(r"[^A-Za-z0-9]+", name or ""):
        out += [t.lower() for t in _SPLIT.findall(part)]
    return out


def singular(word: str) -> str:
    w = word.lower()
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith(("ses", "xes", "zes", "ches", "shes")):
        return w[:-2]
    if w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        return w[:-1]
    return w


def _share(values: List[str], pattern: re.Pattern) -> float:
    vals = [v for v in values if v not in (None, "")]
    return sum(1 for v in vals if pattern.match(str(v))) / len(vals) if vals else 0.0


def classify_column(col: Dict[str, Any], row_count: Optional[int], privacy_category: Optional[str] = None
                    ) -> Dict[str, Any]:
    """Adds semantic_type, column_role and notes (e.g. 'numbers stored as text') to a profiled column."""
    toks = set(tokens(col["name"]))
    kind = col["kind"]
    non_null = col.get("non_null") or 0
    distinct = col.get("distinct") or 0
    ratio = distinct / non_null if non_null else 0.0
    values = [t["value"] for t in col.get("top_values") or []] or list(col.get("samples") or [])
    lower_values = {str(v).strip().lower() for v in values}
    notes: List[str] = []
    st, role = "attribute", "attribute"
    last = tokens(col["name"])[-1:] or [""]
    id_like = bool(toks & ID_TOKENS) and (last[0] in ID_TOKENS or col["name"].lower().endswith("id"))
    unique = non_null > 0 and ratio >= 0.98 and (col.get("nulls") or 0) == 0

    if privacy_category and privacy_category in PRIVACY_TYPES:
        st = PRIVACY_TYPES[privacy_category]
        role = "measure" if st == "money" else ("date" if st == "date" else "attribute")
    elif kind == "bool" or (distinct and distinct <= 2 and lower_values and lower_values <= FLAG_VALUES):
        st, role = "flag", "dimension"
    elif kind in ("date", "datetime", "time"):
        st, role = kind, "date"
    elif kind == "json":
        st = "json"
    elif kind == "uuid" or (id_like and kind in ("number", "text")):
        if unique:
            st, role = "identifier", "key"
        else:
            st, role = "foreign_key", "foreign_key"
    elif kind == "number":
        st, role = _number_type(col, toks, distinct, non_null)
    elif kind in ("text", "other"):
        st, role = _text_type(col, toks, values, distinct, non_null, ratio, notes, unique)
    if st in ("measure", "money", "percentage", "count") and kind == "text":
        notes.append("numbers stored as text: cast before maths or sorting")
    if st in ("date", "datetime") and kind == "text":
        notes.append("dates stored as text")
    if row_count and non_null and col.get("nulls"):
        null_pct = col["nulls"] / (col["nulls"] + non_null)
        if null_pct >= 0.2:
            notes.append(f"{null_pct:.0%} empty")
    return {"semantic_type": st, "column_role": role, "notes": notes}


def _number_type(col: Dict[str, Any], toks: set, distinct: int, non_null: int) -> Tuple[str, str]:
    mn, mx = _num(col.get("min")), _num(col.get("max"))
    if toks & YEAR_TOKENS and mn is not None and mx is not None and 1800 <= mn and mx <= 2200:
        return "year", "date"
    if toks & PCT_TOKENS:
        return "percentage", "measure"
    if toks & MONEY_TOKENS:
        return "money", "measure"
    if toks & COUNT_TOKENS:
        return "count", "measure"
    if toks & GEO_TOKENS:
        return "geo", "dimension"
    if distinct and distinct <= 20 and non_null >= 50 and _is_int_range(mn, mx):
        return "category", "dimension"  # e.g. ratings, levels, small codes
    return "measure", "measure"


def _text_type(col: Dict[str, Any], toks: set, values: List[str], distinct: int, non_null: int, ratio: float,
               notes: List[str], unique: bool) -> Tuple[str, str]:
    if values and _share(values, _URL) >= 0.8:
        return "url", "attribute"
    if values and _share(values, _DATE_TEXT) >= 0.9:
        return ("datetime" if any(":" in str(v) for v in values) else "date"), "date"
    if values and _share(values, _NUMBER_TEXT) >= 0.9:
        if toks & YEAR_TOKENS:
            return "year", "date"
        if toks & PCT_TOKENS or any(str(v).strip().endswith("%") for v in values):
            return "percentage", "measure"
        if toks & MONEY_TOKENS or any(re.search(r"[$€£₹¥]", str(v)) for v in values):
            return "money", "measure"
        if distinct > 20 or toks & COUNT_TOKENS:
            return "count" if toks & COUNT_TOKENS else "measure", "measure"
    if toks & GEO_TOKENS:
        return "geo", "dimension"
    if unique and (col.get("avg_length") or 0) <= 40 and non_null >= 20:
        if toks & ID_TOKENS:
            return "identifier", "key"
        if values and _share(values, _CODE) >= 0.8:
            return "code", "attribute"
        return "attribute", "attribute"  # unique names/titles
    small = distinct <= config.MAX_CATEGORY_VALUES and (ratio <= 0.5 or non_null < 20)
    if small and (col.get("avg_length") or 0) <= 60:
        return "category", "dimension"
    if (col.get("avg_length") or 0) > 40:
        return "free_text", "attribute"
    if toks & ID_TOKENS:
        return "code", "attribute"
    return "attribute", "attribute"


def _num(v: Any) -> Optional[float]:
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _is_int_range(mn: Optional[float], mx: Optional[float]) -> bool:
    return mn is not None and mx is not None and float(mn).is_integer() and float(mx).is_integer() \
        and -1000 <= mn and mx <= 1000


# ------------------------------------------------------------ tables
def table_role(name: str, cols: List[Dict[str, Any]], referenced: bool) -> str:
    """Structure first; a name prefix the client already uses (fact_/dim_/stg_…) confirms it."""
    toks = tokens(name)
    first = toks[0] if toks else ""
    hint = {"fact": "fact", "fct": "fact", "f": "fact", "dim": "dimension", "d": "dimension", "stg": "staging",
            "staging": "staging", "raw": "staging", "log": "log", "audit": "log", "bridge": "bridge",
            "lkp": "dimension", "lookup": "dimension", "ref": "dimension"}.get(first)
    fks = sum(1 for c in cols if c.get("column_role") == "foreign_key")
    measures = sum(1 for c in cols if c.get("column_role") == "measure")
    keys = sum(1 for c in cols if c.get("column_role") == "key")
    if hint:
        return hint
    has_date = any(c.get("column_role") == "date" for c in cols)
    if fks >= 1 and measures >= 1 and not referenced:
        return "fact"
    if fks >= 2 and measures == 0 and len(cols) <= fks + 2:
        return "bridge"
    if referenced:
        return "dimension"
    if measures >= 1 and has_date:
        return "fact"
    if keys == 1:
        return "dimension"
    return "other"


def entity_name(table: str) -> str:
    """'dim_customers' -> 'customer', 'SalesOrderLines' -> 'sales order line'."""
    toks = tokens(table)
    if toks and toks[0] in ("fact", "fct", "dim", "stg", "raw", "tbl", "t", "d", "f", "lkp", "vw", "v"):
        toks = toks[1:]
    if not toks:
        return table.lower()
    return " ".join(toks[:-1] + [singular(toks[-1])])


def primary_key(cols: List[Dict[str, Any]]) -> List[str]:
    keys = [c["name"] for c in cols if c.get("column_role") == "key"]
    if keys:
        return keys[:1]
    return []


def relationship_candidates(tables: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, str]]:
    """(child.col -> parent.pk) pairs worth checking: same column name as the parent's key,
    or '<parent entity>' + id-token. Checked against the data before they're kept."""
    pks: Dict[str, Tuple[str, Dict[str, Any]]] = {}
    for t, cols in tables.items():
        for c in cols:
            if c.get("column_role") == "key":
                pks.setdefault(t, (c["name"], c))
                break
    out: List[Dict[str, str]] = []
    for child, cols in tables.items():
        for c in cols:
            if c.get("column_role") not in ("foreign_key", "attribute", "dimension", "key"):
                continue
            ctoks = tokens(c["name"])
            for parent, (pk, pkcol) in pks.items():
                if parent == child:
                    continue
                if _kind_group(c["kind"]) != _kind_group(pkcol["kind"]):
                    continue
                ent = tokens(entity_name(parent))
                same_name = c["name"].lower() == pk.lower() and pk.lower() not in ("id", "key")
                ent_ref = bool(ent) and ctoks[:len(ent)] == ent and set(ctoks[len(ent):]) & ID_TOKENS \
                    and len(ctoks) == len(ent) + 1
                if (same_name or ent_ref) and c.get("column_role") != "key":
                    out.append({"table": child, "column": c["name"], "ref_table": parent, "ref_column": pk})
    return out


def _kind_group(kind: str) -> str:
    return "number" if kind == "number" else ("text" if kind in ("text", "other", "uuid") else kind)
