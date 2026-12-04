"""Per-chat preferences for the chat bots: timezone and chosen pipeline. Kept in the app database so they
survive restarts.

Timezone order: the chat user's own (/timezone) -> AIBRIDGE_TIMEZONE (optional server-wide default) -> UTC.
"""
from __future__ import annotations

import datetime as dt
import difflib
import os
import re
import threading
from typing import Dict, List, Optional, Tuple

_ready = False
_lock = threading.Lock()
_cache: Dict[Tuple[str, str], Dict[str, Optional[str]]] = {}

DDL = """
CREATE TABLE IF NOT EXISTS public.messaging_users (
    channel varchar NOT NULL, user_id varchar NOT NULL, user_name varchar, timezone varchar, pipeline_id varchar,
    updated_at timestamp DEFAULT NOW(), PRIMARY KEY (channel, user_id))
"""


def _store():
    from agent_engine.store import store
    return store


def _ensure() -> None:
    global _ready
    if not _ready:
        with _lock:
            if not _ready:
                with _store().cursor() as cur:
                    cur.execute(DDL)
                _ready = True


def get(channel: str, user_id: str) -> Dict[str, Optional[str]]:
    key = (channel, str(user_id))
    if key in _cache:
        return _cache[key]
    try:
        _ensure()
        with _store().cursor() as cur:
            cur.execute("SELECT timezone, pipeline_id FROM public.messaging_users WHERE channel=%s AND user_id=%s", key)
            row = cur.fetchone()
        _cache[key] = {"timezone": row["timezone"], "pipeline_id": row["pipeline_id"]} if row else \
            {"timezone": None, "pipeline_id": None}
    except Exception as exc:  # no database: keep preferences in memory only
        print(f"[Messaging] preferences unavailable: {exc}")
        _cache.setdefault(key, {"timezone": None, "pipeline_id": None})
    return _cache[key]


def set_pref(channel: str, user_id: str, user_name: str = "", **values: Optional[str]) -> None:
    key = (channel, str(user_id))
    current = dict(get(channel, user_id))
    current.update({k: v for k, v in values.items() if k in ("timezone", "pipeline_id")})
    _cache[key] = current
    try:
        _ensure()
        with _store().cursor() as cur:
            cur.execute(
                "INSERT INTO public.messaging_users (channel, user_id, user_name, timezone, pipeline_id) "
                "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (channel, user_id) DO UPDATE SET user_name=EXCLUDED.user_name, "
                "timezone=EXCLUDED.timezone, pipeline_id=EXCLUDED.pipeline_id, updated_at=NOW()",
                (channel, str(user_id), user_name or None, current["timezone"], current["pipeline_id"]))
    except Exception as exc:
        print(f"[Messaging] couldn't save preferences: {exc}")


# ---------------------------------------------------------------- timezones
_OFFSET = re.compile(r"^(?:utc|gmt)?\s*([+-])\s*(\d{1,2})(?::?(\d{2}))?$", re.I)


def tzinfo_for(name: Optional[str]):
    """A stored value ('Asia/Kolkata' or '+05:30') -> tzinfo. None if empty or unknown."""
    if not name:
        return None
    m = _OFFSET.match(name.strip())
    if m:
        sign, h, mins = m.group(1), int(m.group(2)), int(m.group(3) or 0)
        if h > 14 or mins >= 60:
            return None
        delta = dt.timedelta(hours=h, minutes=mins)
        return dt.timezone(-delta if sign == "-" else delta, f"UTC{sign}{h:02d}:{mins:02d}")
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return None


def effective(channel: str, user_id: str) -> Tuple[dt.tzinfo, str, bool]:
    """(tzinfo, label, chosen_by_user)."""
    own = get(channel, user_id).get("timezone")
    tz = tzinfo_for(own)
    if tz is not None:
        return tz, own, True
    default = os.getenv("AIBRIDGE_TIMEZONE", "").strip()
    tz = tzinfo_for(default)
    if tz is not None:
        return tz, default, False
    return dt.timezone.utc, "UTC", False


def _zones() -> List[str]:
    try:
        from zoneinfo import available_timezones
        return sorted(z for z in available_timezones() if "/" in z and not z.startswith(("Etc/", "SystemV/")))
    except Exception:
        return []


def _countries() -> Dict[str, List[str]]:
    """Country name -> its time zones, from the tz database's own tables (when the system has them)."""
    out: Dict[str, List[str]] = {}
    for base in ("/usr/share/zoneinfo", "/var/db/timezone/zoneinfo"):
        try:
            names = {}
            with open(f"{base}/iso3166.tab", encoding="utf-8") as f:
                for line in f:
                    if line.strip() and not line.startswith("#"):
                        code, name = line.rstrip("\n").split("\t")[:2]
                        names[code] = name
            with open(f"{base}/zone.tab", encoding="utf-8") as f:
                for line in f:
                    if line.strip() and not line.startswith("#"):
                        parts = line.split("\t")
                        if len(parts) >= 3 and parts[0] in names:
                            out.setdefault(names[parts[0]].lower(), []).append(parts[2].strip())
            return out
        except OSError:
            continue
    return out


def _norm(s: str) -> str:
    return re.sub(r"[\s_\-]+", " ", s.strip().lower())


def resolve(text: str) -> Tuple[Optional[str], List[str]]:
    """User text -> (timezone to store, suggestions). Accepts an IANA name ('Europe/London'), a city in the
    tz database ('London', 'New York', 'Kolkata'), a country with one time zone ('India', 'UAE' if listed),
    or an offset ('+05:30', 'UTC-8')."""
    t = (text or "").strip()
    if not t:
        return None, []
    if _OFFSET.match(t) and tzinfo_for(t) is not None:
        m = _OFFSET.match(t)
        return f"{m.group(1)}{int(m.group(2)):02d}:{int(m.group(3) or 0):02d}", []
    zones = _zones()
    want = _norm(t)
    for z in zones:
        if z.lower() == t.lower():
            return z, []
    cities = {}
    for z in zones:
        cities.setdefault(_norm(z.split("/")[-1]), []).append(z)
    if want in cities:
        return sorted(cities[want], key=len)[0], []
    countries = _countries()
    if want in countries:
        found = countries[want]
        return (found[0], []) if len(found) == 1 else (None, found[:8])
    close = difflib.get_close_matches(want, list(cities) + list(countries), n=4, cutoff=0.75)
    suggestions: List[str] = []
    for c in close:
        suggestions += cities.get(c, []) or countries.get(c, [])[:3]
    return None, suggestions[:6]
