"""Encryption of sensitive values: the warehouse only ever holds encrypted values.

Design (assume an attacker gets into the database or the app):
  * AES-256-SIV, deterministic: the same PAN always encrypts to the same text, so joins, COUNT(DISTINCT) and
    "same customer across tables" still work on encrypted columns; no real value is stored anywhere in AIBridge.
  * Bound to its workspace and category (associated data): a PAN ciphertext can't be pasted into another
    client's data or another kind of column; it would fail to decrypt.
  * Envelope keys: each workspace has its own data key, stored only *wrapped* (AES-256-GCM) by a master key.
    The master key never sits in the database or the repo:
        AIBRIDGE_KEY_PROVIDER=local (default)  key file ~/.aibridge/keys/master.key (created 0600) or
                                                AIBRIDGE_MASTER_KEY (base64, 32 bytes)
        aws | azure | gcp | vault               cloud key service plug (see _provider); not built yet
    A stolen database dump holds only ciphertext and wrapped keys: useless without the master key.
  * Crypto-shredding: shred(workspace) deletes the workspace's data key; every value encrypted with it becomes
    permanently unreadable.

Stored format: enc:v<key version>:<category>:<base64url ciphertext>
"""
from __future__ import annotations

import base64
import os
import stat
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

PREFIX = "enc:"
_lock = threading.Lock()
_ready = False
_dek_cache: Dict[Tuple[str, int], Tuple[bytes, float]] = {}
DEK_CACHE_SECONDS = int(os.getenv("AIBRIDGE_KEY_CACHE_SECONDS", "300"))

DDL = """
CREATE TABLE IF NOT EXISTS public.privacy_keys (
    workspace_id varchar NOT NULL, version integer NOT NULL, wrapped_key text, provider varchar NOT NULL,
    created_at timestamp DEFAULT NOW(), shredded_at timestamp, shredded_by varchar,
    PRIMARY KEY (workspace_id, version));
"""


class CryptoError(Exception):
    pass


def available() -> bool:
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM, AESSIV  # noqa: F401
        return True
    except Exception:
        return False


def is_encrypted(value) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX) and value.count(":") >= 3


# ----------------------------------------------------------------- master key
def _key_file() -> Path:
    return Path(os.getenv("AIBRIDGE_MASTER_KEY_FILE", str(Path.home() / ".aibridge" / "keys" / "master.key")))


def _local_master() -> bytes:
    env = os.getenv("AIBRIDGE_MASTER_KEY", "").strip()
    if env:
        key = base64.b64decode(env)
        if len(key) != 32:
            raise CryptoError("AIBRIDGE_MASTER_KEY must be 32 bytes, base64-encoded")
        return key
    path = _key_file()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(base64.b64encode(os.urandom(32)))
        print(f"[Privacy] 🔑 created master key {path} — back it up somewhere safe (not in git): "
              "without it, encrypted values can't be revealed")
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        print(f"[Privacy] ⚠ {path} is readable by other users; run: chmod 600 {path}")
    key = base64.b64decode(path.read_bytes().strip())
    if len(key) != 32:
        raise CryptoError(f"{path} doesn't hold a 32-byte key")
    return key


def _provider() -> str:
    return os.getenv("AIBRIDGE_KEY_PROVIDER", "local").strip().lower() or "local"


def _wrap(workspace_id: str, dek: bytes) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if _provider() != "local":
        raise CryptoError(f"key provider '{_provider()}' isn't connected yet; use AIBRIDGE_KEY_PROVIDER=local")
    nonce = os.urandom(12)
    ct = AESGCM(_local_master()).encrypt(nonce, dek, f"aibridge-dek|{workspace_id}".encode())
    return base64.b64encode(nonce + ct).decode()


def _unwrap(workspace_id: str, wrapped: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    raw = base64.b64decode(wrapped)
    try:
        return AESGCM(_local_master()).decrypt(raw[:12], raw[12:], f"aibridge-dek|{workspace_id}".encode())
    except Exception:
        raise CryptoError("the master key doesn't match this workspace's data key")


# ------------------------------------------------------------- workspace keys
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


def _current_key(workspace_id: str, create: bool = True) -> Tuple[int, bytes]:
    _ensure()
    with _store().cursor() as cur:
        cur.execute("SELECT version, wrapped_key FROM public.privacy_keys WHERE workspace_id=%s "
                    "ORDER BY version DESC LIMIT 1", (workspace_id,))
        row = cur.fetchone()
        if row and row["wrapped_key"]:
            return int(row["version"]), _cached(workspace_id, int(row["version"]), row["wrapped_key"])
        if not create:
            raise CryptoError("no encryption key for this workspace")
        version = int(row["version"]) + 1 if row else 1
        dek = os.urandom(64)  # AES-256-SIV takes a 512-bit key
        cur.execute("INSERT INTO public.privacy_keys (workspace_id, version, wrapped_key, provider) "
                    "VALUES (%s,%s,%s,%s)", (workspace_id, version, _wrap(workspace_id, dek), _provider()))
    _dek_cache[(workspace_id, version)] = (dek, time.time())
    return version, dek


def _key_version(workspace_id: str, version: int) -> bytes:
    hit = _dek_cache.get((workspace_id, version))
    if hit and time.time() - hit[1] < DEK_CACHE_SECONDS:
        return hit[0]
    _ensure()
    with _store().cursor() as cur:
        cur.execute("SELECT wrapped_key FROM public.privacy_keys WHERE workspace_id=%s AND version=%s",
                    (workspace_id, version))
        row = cur.fetchone()
    if not row:
        raise CryptoError("unknown key version")
    if not row["wrapped_key"]:
        raise CryptoError("this workspace's key was shredded; the value can never be revealed")
    return _cached(workspace_id, version, row["wrapped_key"])


def _cached(workspace_id: str, version: int, wrapped: str) -> bytes:
    hit = _dek_cache.get((workspace_id, version))
    if hit and time.time() - hit[1] < DEK_CACHE_SECONDS:
        return hit[0]
    dek = _unwrap(workspace_id, wrapped)
    _dek_cache[(workspace_id, version)] = (dek, time.time())
    return dek


def _aad(workspace_id: str, category: str) -> bytes:
    return f"aibridge|{workspace_id}|{category}".encode()


# -------------------------------------------------------------- encrypt / decrypt
def encrypt(workspace_id: str, category: str, value) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESSIV

    if value is None or is_encrypted(value):
        return value
    category = (category or "value").replace(":", "_")
    version, dek = _current_key(workspace_id)
    ct = AESSIV(dek).encrypt(str(value).encode(), [_aad(workspace_id, category)])
    return f"{PREFIX}v{version}:{category}:{base64.urlsafe_b64encode(ct).decode().rstrip('=')}"


def decrypt(workspace_id: str, stored: str) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESSIV

    if not is_encrypted(stored):
        raise CryptoError("that isn't an encrypted AIBridge value")
    _, ver, category, b64 = stored.split(":", 3)
    try:
        version = int(ver.lstrip("v"))
        ct = base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4))
    except Exception:
        raise CryptoError("malformed encrypted value")
    try:
        return AESSIV(_key_version(workspace_id, version)).decrypt(ct, [_aad(workspace_id, category)]).decode()
    except CryptoError:
        raise
    except Exception:
        raise CryptoError("this value doesn't belong to this workspace or was tampered with")


def shred(workspace_id: str, by: str) -> int:
    """Crypto-shredding: delete every data key of the workspace. Irreversible."""
    _ensure()
    with _store().cursor() as cur:
        cur.execute("UPDATE public.privacy_keys SET wrapped_key=NULL, shredded_at=NOW(), shredded_by=%s "
                    "WHERE workspace_id=%s AND wrapped_key IS NOT NULL", (by, workspace_id))
        n = cur.rowcount
    for k in [k for k in _dek_cache if k[0] == workspace_id]:
        _dek_cache.pop(k, None)
    return n


def workspaces() -> List[str]:
    """Workspaces that have (or had) a data key."""
    _ensure()
    with _store().cursor() as cur:
        cur.execute("SELECT DISTINCT workspace_id FROM public.privacy_keys ORDER BY workspace_id")
        return [r["workspace_id"] for r in cur.fetchall()]


def status(workspace_id: str) -> Dict[str, object]:
    _ensure()
    with _store().cursor() as cur:
        cur.execute("SELECT version, provider, created_at, shredded_at FROM public.privacy_keys "
                    "WHERE workspace_id=%s ORDER BY version", (workspace_id,))
        rows = cur.fetchall()
    return {"available": available(), "provider": _provider(),
            "keys": [{"version": r["version"], "provider": r["provider"],
                      "created_at": r["created_at"].isoformat() if r["created_at"] else None,
                      "shredded": bool(r["shredded_at"])} for r in rows]}
