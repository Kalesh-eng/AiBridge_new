"""Protect sensitive columns *in memory during extraction*, before anything is written to staging.

The real value never lands in any AIBridge table: columns with 'mask at load' are encrypted (method 'encrypt')
or masked (other methods) in the DataFrame, then written. If protection fails, extraction fails (fail closed).
mask_staging() skips columns already protected here, so nothing is masked twice.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from . import crypto, mask, policy

_protected: Dict[Tuple[str, str], Set[str]] = {}


def rules_for(connector_id: Optional[str], table: str) -> List[Dict[str, Any]]:
    if not connector_id:
        return []
    from .enforce import ENABLED
    if not ENABLED:
        return []
    return [p for p in policy.active_policies()
            if p["connector_id"] == connector_id and p["table_name"] == table and p.get("mask_at_load")]


def needs_protection(connector_id: Optional[str], table: str) -> bool:
    return bool(rules_for(connector_id, table))


def was_protected(staging_schema: str, stg_table: str, column: str) -> bool:
    return column in _protected.get((staging_schema, stg_table), set())


def workspace_key(p: Dict[str, Any]) -> str:
    return str(p.get("workspace_id") or "default")


def protect_dataframe(df, connector_id: Optional[str], table: str, staging_schema: str,
                      log: Callable[[str], Any] = print):
    """Return the DataFrame with every mask-at-load column encrypted or masked. Raises on any failure."""
    rules = rules_for(connector_id, table)
    stg = f"stg_{table}"
    _protected.pop((staging_schema, stg), None)
    if not rules:
        return df
    lower = {str(c).lower(): c for c in df.columns}
    done: Set[str] = set()
    for p in rules:
        col = lower.get(str(p["column_name"]).lower())
        if col is None:
            continue
        method = p["method"]
        if method == "encrypt" and not crypto.available():
            raise RuntimeError("the 'cryptography' package is needed to encrypt sensitive columns "
                               "(pip install cryptography); nothing was loaded")
        ws = workspace_key(p)
        mapping: Dict[Any, Any] = {}
        for v in df[col].dropna().unique():
            mapping[v] = crypto.encrypt(ws, p["category"], v) if method == "encrypt" \
                else mask.apply(v, method, p["category"])
        df[col] = df[col].map(lambda v, m=mapping: m.get(v, v) if v is not None and v == v else v)
        if method == "encrypt" or any(not isinstance(x, (int, float)) for x in mapping.values()):
            df[col] = df[col].astype(object)
        done.add(col)
        verb = "encrypted" if method == "encrypt" else f"masked ({method})"
        log(f"[Privacy] 🔒 {table}.{col}: {p['category']} {verb} in memory "
            f"({len(mapping)} distinct values) — real values never written")
    _protected[(staging_schema, stg)] = done
    return df


def make_protector(connector_id: Optional[str], staging_schema: str, log: Callable[[str], Any] = print):
    """Callable for the extract functions: protector(df, table) -> df."""
    if not connector_id:
        return None
    return lambda df, table: protect_dataframe(df, connector_id, table, staging_schema, log)
