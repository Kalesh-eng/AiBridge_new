"""HashiCorp Vault Transit as AIBridge's master-key holder (AIBRIDGE_KEY_PROVIDER=vault).

The master key never leaves Vault. AIBridge sends a workspace's data key to Vault to be wrapped
(transit/encrypt) and asks Vault to unwrap it when needed (transit/decrypt). Vault keeps the key, its versions
and rotation, and its own audit log of every unwrap. A stolen AIBridge database, backup or Mac holds nothing
that can unwrap a data key.

The Transit key must be a *derived* key (derived=true): each workspace's data key is wrapped with a key derived
for that workspace (context "aibridge-dek|<workspace>"), so a wrapped key copied to another workspace can't be
unwrapped.

Settings (Vault's own names where they exist):
  VAULT_ADDR            https://vault.example.com:8200   (http:// only for localhost)
  VAULT_TOKEN           a token allowed to use the Transit key, or
  VAULT_ROLE_ID + VAULT_SECRET_ID   AppRole sign-in (recommended for servers; renewed automatically)
  VAULT_NAMESPACE       Vault Enterprise / HCP Vault namespace (optional)
  VAULT_CACERT          CA bundle for a private certificate (optional). TLS verification is never switched off.
  AIBRIDGE_VAULT_MOUNT  Transit mount path (default "transit")
  AIBRIDGE_VAULT_KEY    Transit key name (default "aibridge")
Least-privilege policy: see DATA_GOVERNANCE.md ("Vault").
"""
from __future__ import annotations

import base64
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional


class VaultError(Exception):
    pass


_lock = threading.Lock()
_token: Dict[str, Any] = {"value": None, "expires": 0.0, "source": None}


def _addr() -> str:
    addr = os.getenv("VAULT_ADDR", "").strip().rstrip("/")
    if not addr:
        raise VaultError("VAULT_ADDR isn't set")
    host = addr.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
    if addr.startswith("http://") and host not in ("localhost", "127.0.0.1", "::1"):
        raise VaultError("Vault must be reached over https (http is only allowed for localhost)")
    return addr


def mount() -> str:
    return os.getenv("AIBRIDGE_VAULT_MOUNT", "transit").strip().strip("/") or "transit"


def key_name() -> str:
    return os.getenv("AIBRIDGE_VAULT_KEY", "aibridge").strip() or "aibridge"


def _ssl_context() -> Optional[ssl.SSLContext]:
    cafile = os.getenv("VAULT_CACERT", "").strip()
    return ssl.create_default_context(cafile=cafile) if cafile else None


def _request(method: str, path: str, body: Optional[Dict[str, Any]] = None, token: Optional[str] = None,
             timeout: float = 10) -> Dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Vault-Token"] = token
    ns = os.getenv("VAULT_NAMESPACE", "").strip()
    if ns:
        headers["X-Vault-Namespace"] = ns
    req = urllib.request.Request(f"{_addr()}/v1/{path}", method=method, headers=headers,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        try:
            errors = json.loads(e.read() or b"{}").get("errors") or []
        except Exception:
            errors = []
        raise VaultError(f"Vault said {e.code}: {'; '.join(errors) or e.reason}") from None
    except urllib.error.URLError as e:
        raise VaultError(f"can't reach Vault at {_addr()}: {e.reason}") from None


def _login() -> str:
    """A usable token: VAULT_TOKEN, or an AppRole sign-in renewed shortly before it expires."""
    role, secret = os.getenv("VAULT_ROLE_ID", "").strip(), os.getenv("VAULT_SECRET_ID", "").strip()
    if not (role and secret):
        tok = os.getenv("VAULT_TOKEN", "").strip()
        if not tok:
            raise VaultError("set VAULT_TOKEN, or VAULT_ROLE_ID and VAULT_SECRET_ID")
        return tok
    with _lock:
        if _token["value"] and _token["source"] == role and time.time() < _token["expires"]:
            return _token["value"]
        auth = (_request("POST", "auth/approle/login", {"role_id": role, "secret_id": secret}).get("auth") or {})
        if not auth.get("client_token"):
            raise VaultError("AppRole sign-in didn't return a token")
        lease = int(auth.get("lease_duration") or 3600)
        _token.update(value=auth["client_token"], source=role, expires=time.time() + max(30, lease * 0.8))
        return _token["value"]


def _call(method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    try:
        return _request(method, path, body, _login())
    except VaultError as exc:
        if "403" in str(exc) and _token["value"]:  # token revoked or expired early: sign in again once
            _token.update(value=None, expires=0.0)
            return _request(method, path, body, _login())
        raise


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _context(workspace_id: str) -> str:
    return _b64(f"aibridge-dek|{workspace_id}".encode())


def key_info() -> Dict[str, Any]:
    data = _call("GET", f"{mount()}/keys/{key_name()}").get("data") or {}
    return {"name": data.get("name") or key_name(), "type": data.get("type"), "derived": bool(data.get("derived")),
            "latest_version": data.get("latest_version"), "min_decryption_version": data.get("min_decryption_version"),
            "exportable": bool(data.get("exportable"))}


_checked = {"at": 0.0}


def _check_key() -> None:
    """Refuse a key that would weaken the design: it must be derived (per-workspace) and not exportable."""
    if time.time() - _checked["at"] < 300:
        return
    info = key_info()
    if not info["derived"]:
        raise VaultError(f"Transit key '{key_name()}' must be created with derived=true so each workspace gets its "
                         f"own key: vault write -f {mount()}/keys/{key_name()} derived=true")
    if info["exportable"]:
        raise VaultError(f"Transit key '{key_name()}' is exportable: the master key could be read out of Vault. "
                         "Use a non-exportable key.")
    _checked["at"] = time.time()


def wrap(workspace_id: str, dek: bytes) -> str:
    _check_key()
    out = _call("POST", f"{mount()}/encrypt/{key_name()}",
                {"plaintext": _b64(dek), "context": _context(workspace_id)})
    ct = (out.get("data") or {}).get("ciphertext")
    if not ct or not ct.startswith("vault:v"):
        raise VaultError("Vault didn't return a ciphertext")
    return ct


def unwrap(workspace_id: str, wrapped: str) -> bytes:
    out = _call("POST", f"{mount()}/decrypt/{key_name()}", {"ciphertext": wrapped, "context": _context(workspace_id)})
    pt = (out.get("data") or {}).get("plaintext")
    if not pt:
        raise VaultError("Vault didn't return the key")
    return base64.b64decode(pt)


def rewrap(workspace_id: str, wrapped: str) -> str:
    """Re-wrap with the newest Vault key version (after a rotation) without AIBridge seeing the data key."""
    out = _call("POST", f"{mount()}/rewrap/{key_name()}", {"ciphertext": wrapped, "context": _context(workspace_id)})
    ct = (out.get("data") or {}).get("ciphertext")
    if not ct:
        raise VaultError("Vault didn't return a ciphertext")
    return ct


def health() -> Dict[str, Any]:
    """For the Privacy tab: is Vault reachable and the key usable?"""
    try:
        addr = _addr()
    except VaultError as exc:
        return {"ok": False, "error": str(exc)}
    try:
        info = key_info()
        problem = None
        if not info["derived"]:
            problem = "key isn't derived (per-workspace); recreate it with derived=true"
        elif info["exportable"]:
            problem = "key is exportable"
        return {"ok": problem is None, "address": addr, "mount": mount(), "key": info, "error": problem,
                "auth": "approle" if os.getenv("VAULT_ROLE_ID") else "token",
                "namespace": os.getenv("VAULT_NAMESPACE") or None}
    except VaultError as exc:
        return {"ok": False, "address": addr, "mount": mount(), "error": str(exc)}
