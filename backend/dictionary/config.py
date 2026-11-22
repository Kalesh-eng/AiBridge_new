"""Dictionary settings (.env). Defaults suit most sources; nothing is tied to a domain."""
from __future__ import annotations

import os


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


# Profile at most this many rows per table (big tables are profiled on their first N rows).
PROFILE_ROWS = _int("DICT_PROFILE_ROWS", 200_000)
# A text column with at most this many distinct values is treated as a category.
MAX_CATEGORY_VALUES = _int("DICT_MAX_CATEGORY_VALUES", 200)
# Tables per build.
MAX_TABLES = _int("DICT_MAX_TABLES", 80)
# Fuzzy matching: minimum similarity, and how much more common the target spelling must be.
FUZZY_MIN = _float("DICT_FUZZY_MIN", 0.80)
FUZZY_FREQ_RATIO = _float("DICT_FUZZY_FREQ_RATIO", 4.0)
# Ask the AI which remaining values mean the same thing (e.g. synonyms). 0 turns it off.
AI_SYNONYMS = os.getenv("DICT_AI_SYNONYMS", "1") not in ("0", "false", "no")
# Approve case/spacing-only fixes automatically (they never change meaning). Default: ask.
AUTO_APPROVE_CASE = os.getenv("DICT_AUTO_APPROVE_CASE", "0") in ("1", "true", "yes")
# At load: fix case/spacing variants of approved values that weren't seen when the dictionary was built.
FIX_NEW_CASE_VARIANTS = os.getenv("DICT_FIX_NEW_CASE_VARIANTS", "1") not in ("0", "false", "no")
