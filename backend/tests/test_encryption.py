"""Encryption of sensitive columns, tested the way an attacker would try to get at the data.

Run: AGENT_TEST_PG="host=localhost port=5433 user=postgres password=..." python -m pytest tests/test_encryption.py -q
"""
import asyncio
import base64
import os

import pytest

from tests.test_agent_engine import TEST_DB, client, db, env, fake_llm  # noqa: F401

RAW = ("ABCPE1234F", "BQKPR5678M", "CXRPA4321K", "234567890124", "4111111111111111", "5500000000000004")
PASSWORD = "correct horse battery staple"


@pytest.fixture(scope="module")
def keys(env, tmp_path_factory):  # noqa: F811
    from privacy import crypto, reveal

    crypto._ready = reveal._ready = False  # each test module gets a fresh database
    crypto._dek_cache.clear()
    path = tmp_path_factory.mktemp("keys") / "master.key"
    os.environ["AIBRIDGE_MASTER_KEY_FILE"] = str(path)
    os.environ.pop("AIBRIDGE_MASTER_KEY", None)
    for k in ("REVEAL_LIMIT_PER_HOUR", "REVEAL_FAILS_PER_HOUR", "REVEAL_ROLES"):
        os.environ.pop(k, None)
    yield path


@pytest.fixture(scope="module")
def user(client):  # noqa: F811
    """The test user gets a real bcrypt password, so reveal has to re-check it."""
    import auth
    from passlib.context import CryptContext

    ctx = CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__rounds=4)
    auth.verify_password = lambda plain, hashed: ctx.verify(plain, hashed)
    from privacy.api import get_current_user  # the one the router was built with (stubs differ per module)

    u = asyncio.run(get_current_user())
    type(u).password = ctx.hash(PASSWORD)
    return u


@pytest.fixture(scope="module")
def policies(client, keys, env):  # noqa: F811
    """Approved policies on crm.customers: PAN and Aadhaar encrypted, card masked, all at load."""
    from privacy import policy

    policy.ensure_tables()
    sug = {"pan_number": ("pan", "encrypt"), "aadhaar": ("aadhaar", "encrypt"), "card_no": ("card_number", "partial")}
    ids = {}
    for col, (cat, method) in sug.items():
        row = policy.upsert_detected("w1", "c-crm", "crm", "customers", col,
                                     {"category": cat, "level": "restricted", "method": method, "by": "test",
                                      "match_ratio": 1.0})
        policy.update_policy(row["id"], "test", status="active", method=method, mask_at_load=True)
        ids[col] = row["id"]
    policy.invalidate()
    return ids


def _pg(env):  # noqa: F811
    parts = dict(p.split("=", 1) for p in env["base"].split())
    return {"connector_type": "postgres", "host": parts.get("host"), "port": int(parts.get("port", 5432)),
            "database": TEST_DB, "username": parts.get("user"), "password": parts.get("password", "")}


def _dump(env, schema):  # noqa: F811
    """Everything an attacker with a database dump of this schema would see, as one string."""
    rows = db(env, "SELECT table_name FROM information_schema.tables WHERE table_schema=%s", schema)
    out = []
    for (t,) in rows:
        out += [str(r) for r in db(env, f'SELECT * FROM "{schema}"."{t}"')]
    return "\n".join(out)


# ------------------------------------------------------------------ extraction
def test_staging_never_holds_raw_values(client, env, policies):  # noqa: F811
    """The real extract path: values are encrypted in memory, so staging never sees a raw PAN or Aadhaar."""
    from pipeline_executor import extract_to_staging

    db(env, "DROP SCHEMA IF EXISTS enc_stg CASCADE")
    src = {**_pg(env), "connector_id": "c-crm"}
    out = extract_to_staging(["customers"], src, _pg(env), source_schema="crm", staging_schema="enc_stg")
    assert out["success"], out
    dump = _dump(env, "enc_stg")
    for raw in RAW:
        assert raw not in dump, f"{raw} landed in staging"
    pans = [r[0] for r in db(env, "SELECT pan_number FROM enc_stg.stg_customers ORDER BY customer_id")]
    assert all(p.startswith("enc:v1:pan:") for p in pans)
    cards = [r[0] for r in db(env, "SELECT card_no FROM enc_stg.stg_customers")]
    assert all(c.startswith("**** **** ****") for c in cards)
    # non-sensitive columns untouched
    assert db(env, "SELECT city FROM enc_stg.stg_customers WHERE customer_id=1")[0][0] == "Bengaluru"


def test_mask_staging_does_not_double_encrypt(env, policies):  # noqa: F811
    import privacy

    before = db(env, "SELECT pan_number, card_no FROM enc_stg.stg_customers ORDER BY customer_id")
    privacy.mask_staging(_pg(env), "enc_stg", "c-crm", ["customers"], log=lambda m: None)
    from privacy import protect
    protect._protected.clear()  # a later process run: no in-memory registry, values must still be left alone
    privacy.mask_staging(_pg(env), "enc_stg", "c-crm", ["customers"], log=lambda m: None)
    assert db(env, "SELECT pan_number, card_no FROM enc_stg.stg_customers ORDER BY customer_id") == before


def test_deterministic_so_joins_still_work(env, policies):  # noqa: F811
    from privacy import crypto

    # every customer has the same Aadhaar in the fixture: one ciphertext, so GROUP BY / JOIN / DISTINCT work
    assert db(env, "SELECT COUNT(DISTINCT aadhaar) FROM enc_stg.stg_customers")[0][0] == 1
    pan = db(env, "SELECT pan_number FROM enc_stg.stg_customers WHERE customer_id=1")[0][0]
    assert crypto.encrypt("w1", "pan", "ABCPE1234F") == pan
    assert crypto.encrypt("w1", "pan", pan) == pan  # already encrypted: never wrapped twice


def test_protection_fails_closed(env, policies, monkeypatch):  # noqa: F811
    """If encryption can't run, nothing is loaded — never the raw values as a fallback."""
    from pipeline_executor import extract_to_staging
    from privacy import crypto

    monkeypatch.setattr(crypto, "available", lambda: False)
    db(env, "DROP SCHEMA IF EXISTS enc_fail CASCADE")
    out = extract_to_staging(["customers"], {**_pg(env), "connector_id": "c-crm"}, _pg(env),
                             source_schema="crm", staging_schema="enc_fail")
    assert not out["success"]
    for raw in RAW:
        assert raw not in _dump(env, "enc_fail")


# ------------------------------------------------------------- what an attacker can't do
def test_stolen_database_is_useless_without_master_key(env, policies, keys):  # noqa: F811
    from privacy import crypto

    pan = db(env, "SELECT pan_number FROM enc_stg.stg_customers WHERE customer_id=1")[0][0]
    wrapped = db(env, "SELECT wrapped_key FROM privacy_keys WHERE workspace_id='w1'")[0][0]
    assert wrapped and "ABCPE" not in _dump(env, "public")
    # the attacker has the dump and his own master key: unwrapping fails
    crypto._dek_cache.clear()
    os.environ["AIBRIDGE_MASTER_KEY"] = base64.b64encode(os.urandom(32)).decode()
    try:
        with pytest.raises(crypto.CryptoError):
            crypto.decrypt("w1", pan)
    finally:
        os.environ.pop("AIBRIDGE_MASTER_KEY")
        crypto._dek_cache.clear()
    assert crypto.decrypt("w1", pan) == "ABCPE1234F"
    assert oct(keys.stat().st_mode & 0o777) == "0o600"


def test_ciphertext_cannot_be_moved_or_edited(env, policies):  # noqa: F811
    from privacy import crypto

    pan = crypto.encrypt("w1", "pan", "ABCPE1234F")
    crypto.encrypt("w2", "pan", "warm up w2 key")
    with pytest.raises(crypto.CryptoError):  # pasted into another client's workspace
        crypto.decrypt("w2", pan)
    relabelled = pan.replace(":pan:", ":email:")
    with pytest.raises(crypto.CryptoError):  # relabelled as another kind of column
        crypto.decrypt("w1", relabelled)
    body = pan.rsplit(":", 1)
    flipped = body[0] + ":" + ("A" if body[1][5] != "A" else "B").join([body[1][:5], body[1][6:]])
    with pytest.raises(crypto.CryptoError):  # one character changed
        crypto.decrypt("w1", flipped)
    with pytest.raises(crypto.CryptoError):
        crypto.decrypt("w1", "ABCPE1234F")


# ----------------------------------------------------------------------- reveal
def _reveal(client, value, reason="Fraud case FR-2291 review", password=PASSWORD):  # noqa: F811
    return client.post("/privacy/reveal", json={"value": value, "reason": reason, "password": password})


def test_only_reveal_roles_with_reason_and_password(client, env, policies, user):  # noqa: F811
    pan = db(env, "SELECT pan_number FROM enc_stg.stg_customers WHERE customer_id=1")[0][0]
    db(env, "DELETE FROM privacy_roles WHERE user_id='user-1'")
    db(env, "INSERT INTO privacy_roles (user_id, role) VALUES ('user-1','analyst')")
    assert _reveal(client, pan).status_code == 403
    assert client.get("/privacy/reveal-log").status_code == 403

    db(env, "UPDATE privacy_roles SET role='compliance' WHERE user_id='user-1'")
    assert _reveal(client, pan, reason="because").status_code == 400
    assert _reveal(client, pan, password="guess").status_code == 401
    assert _reveal(client, "ABCPE1234F").status_code == 400
    r = _reveal(client, pan)
    assert r.status_code == 200, r.text
    assert r.json()["value"] == "ABCPE1234F" and r.json()["show_seconds"] == 30
    assert "no-store" in r.headers["cache-control"]

    log = client.get("/privacy/reveal-log").json()
    outcomes = [e["outcome"] for e in log["entries"]]
    assert outcomes[:3] == ["revealed", "bad_password", "denied_role"] and log["chain"]["ok"]
    # the log says what was revealed and why, never the value itself
    assert "ABCPE1234F" not in str(log) and pan not in str(log)
    assert client.get("/privacy/me").json()["can_reveal"] is True


def test_rate_limit_and_password_lockout(client, env, policies, user, monkeypatch):  # noqa: F811
    pan = db(env, "SELECT pan_number FROM enc_stg.stg_customers WHERE customer_id=2")[0][0]
    monkeypatch.setenv("REVEAL_LIMIT_PER_HOUR", "2")
    assert _reveal(client, pan).status_code == 200  # 2nd reveal this hour
    assert _reveal(client, pan).status_code == 429  # bulk reveal blocked
    monkeypatch.setenv("REVEAL_LIMIT_PER_HOUR", "100")
    monkeypatch.setenv("REVEAL_FAILS_PER_HOUR", "3")
    for _ in range(2):  # 1 bad password already logged above
        assert _reveal(client, pan, password="nope").status_code == 401
    assert _reveal(client, pan).status_code == 429  # locked, even with the right password


def test_tampering_with_the_log_is_detected(client, env, policies, user):  # noqa: F811
    from privacy import reveal

    assert reveal.verify_chain()["ok"]
    first = db(env, "SELECT MIN(id) FROM privacy_reveal_log")[0][0]
    db(env, "UPDATE privacy_reveal_log SET reason='nothing to see' WHERE id=%s", first)
    assert reveal.verify_chain() == {"ok": False, "entries": reveal.verify_chain()["entries"], "broken_at": first}
    db(env, "DELETE FROM privacy_reveal_log WHERE id=%s", first)  # covering tracks by deleting the row
    assert not reveal.verify_chain()["ok"]


def test_choosing_encrypt_always_means_at_load(policies):
    from privacy import policy

    row = policy.update_policy(policies["card_no"], "test", method="encrypt", mask_at_load=False)
    assert row["method"] == "encrypt" and row["mask_at_load"] is True
    policy.update_policy(policies["card_no"], "test", method="partial")


def test_crypto_shredding(client, env, policies, user):  # noqa: F811
    from privacy import crypto

    pan = db(env, "SELECT pan_number FROM enc_stg.stg_customers WHERE customer_id=3")[0][0]
    db(env, "UPDATE privacy_roles SET role='admin' WHERE user_id='user-1'")
    r = client.post("/privacy/keys/shred", json={"confirm": "SHRED w1", "password": "nope", "workspace": "w1"})
    assert r.status_code == 401
    r = client.post("/privacy/keys/shred", json={"confirm": "delete", "password": PASSWORD, "workspace": "w1"})
    assert r.status_code == 400
    r = client.post("/privacy/keys/shred", json={"confirm": "SHRED w1", "password": PASSWORD, "workspace": "w1"})
    assert r.json()["shredded_keys"] == 1
    with pytest.raises(crypto.CryptoError):
        crypto.decrypt("w1", pan)
    assert _reveal(client, pan, reason="after the client left us").status_code == 400
    assert crypto.decrypt("w2", crypto.encrypt("w2", "pan", "X1")) == "X1"  # other workspaces unaffected
    db(env, "DELETE FROM privacy_roles WHERE user_id='user-1'")
