"""Master key in HashiCorp Vault (AIBRIDGE_KEY_PROVIDER=vault), tested the way an attacker would try it.

Run: AGENT_TEST_PG="host=localhost port=5432 user=postgres password=..." python -m pytest tests/test_vault.py -q
"""
import os

import pytest

from tests.fake_vault import FakeVault
from tests.test_agent_engine import client, db, env  # noqa: F401

PASSWORD = "correct horse battery staple"


@pytest.fixture(scope="module")
def vault(client, tmp_path_factory):  # noqa: F811
    from privacy import crypto, policy, reveal, vault as vmod
    policy._ready = False  # each test module gets a fresh database
    v = FakeVault()
    v.create_key("aibridge", derived=True)
    saved = {k: os.environ.get(k) for k in ("AIBRIDGE_KEY_PROVIDER", "VAULT_ADDR", "VAULT_TOKEN", "VAULT_ROLE_ID",
                                            "VAULT_SECRET_ID", "AIBRIDGE_MASTER_KEY_FILE", "AIBRIDGE_MASTER_KEY")}
    os.environ["AIBRIDGE_MASTER_KEY_FILE"] = str(tmp_path_factory.mktemp("k") / "master.key")
    os.environ.pop("AIBRIDGE_MASTER_KEY", None)
    crypto._ready = reveal._ready = False
    crypto._dek_cache.clear()
    vmod._checked["at"] = 0
    yield v
    v.close()
    for k, val in saved.items():
        if val is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = val
    crypto._dek_cache.clear()
    vmod._token.update(value=None, expires=0.0)


def _use_vault(v, token=True):
    from privacy import crypto, vault as vmod
    os.environ.update(AIBRIDGE_KEY_PROVIDER="vault", VAULT_ADDR=v.addr)
    if token:
        os.environ["VAULT_TOKEN"] = v.root
    crypto._dek_cache.clear()
    vmod._checked["at"] = 0


def test_master_key_lives_in_vault_only(vault, env):  # noqa: F811
    from privacy import crypto
    _use_vault(vault)
    stored = crypto.encrypt("ws-v", "pan", "ABCPE1234F")
    wrapped, provider = db(env, "SELECT wrapped_key, provider FROM privacy_keys WHERE workspace_id='ws-v'")[0]
    assert provider == "vault" and wrapped.startswith("vault:v1:")
    assert not os.path.exists(os.environ["AIBRIDGE_MASTER_KEY_FILE"])  # nothing on the Mac's disk
    crypto._dek_cache.clear()
    assert crypto.decrypt("ws-v", stored) == "ABCPE1234F"
    assert ("POST", "/v1/transit/decrypt/aibridge") in vault.calls  # the unwrap happened in Vault


def test_stolen_database_and_wrong_token(vault, env):  # noqa: F811
    from privacy import crypto
    _use_vault(vault)
    stored = crypto.encrypt("ws-v", "pan", "BQKPR5678M")
    crypto._dek_cache.clear()
    os.environ["VAULT_TOKEN"] = "stolen-or-guessed"
    with pytest.raises(crypto.CryptoError, match="403"):
        crypto.decrypt("ws-v", stored)
    os.environ["VAULT_TOKEN"] = vault.root


def test_wrapped_key_moved_to_another_workspace_fails(vault, env):  # noqa: F811
    from privacy import crypto
    _use_vault(vault)
    crypto.encrypt("ws-a", "pan", "X")
    crypto.encrypt("ws-b", "pan", "Y")
    stored_b = crypto.encrypt("ws-b", "pan", "CXRPA4321K")
    # an insider copies workspace A's wrapped key over workspace B's: Vault derives a different key per workspace
    db(env, "UPDATE privacy_keys SET wrapped_key=(SELECT wrapped_key FROM privacy_keys WHERE workspace_id='ws-a') "
            "WHERE workspace_id='ws-b'")
    crypto._dek_cache.clear()
    with pytest.raises(crypto.CryptoError, match="authentication failed"):
        crypto.decrypt("ws-b", stored_b)


def test_weak_vault_keys_are_refused(vault):
    from privacy import crypto
    _use_vault(vault)
    for name, kw, why in (("flat", {"derived": False}, "derived=true"),
                          ("leaky", {"derived": True, "exportable": True}, "exportable")):
        vault.create_key(name, **kw)
        os.environ["AIBRIDGE_VAULT_KEY"] = name
        from privacy import vault as vmod
        vmod._checked["at"] = 0
        with pytest.raises(crypto.CryptoError, match=why):
            crypto.encrypt(f"ws-{name}", "pan", "ABCPE1234F")
    os.environ.pop("AIBRIDGE_VAULT_KEY")


def test_vault_down_fails_closed(vault):
    from privacy import crypto
    _use_vault(vault)
    os.environ["VAULT_ADDR"] = "http://127.0.0.1:9"  # nothing listening
    with pytest.raises(crypto.CryptoError, match="can't reach Vault"):
        crypto.encrypt("ws-new", "pan", "ABCPE1234F")
    os.environ["VAULT_ADDR"] = vault.addr


def test_https_required_for_remote_vault(vault):
    from privacy import crypto
    _use_vault(vault)
    os.environ["VAULT_ADDR"] = "http://vault.example.com:8200"
    with pytest.raises(crypto.CryptoError, match="https"):
        crypto.encrypt("ws-new2", "pan", "ABCPE1234F")
    os.environ["VAULT_ADDR"] = vault.addr


def test_approle_signin_and_renewal(vault):
    from privacy import crypto, vault as vmod
    _use_vault(vault, token=False)
    os.environ.pop("VAULT_TOKEN", None)
    vault.approles["role-1"] = "secret-1"
    os.environ.update(VAULT_ROLE_ID="role-1", VAULT_SECRET_ID="secret-1")
    stored = crypto.encrypt("ws-app", "pan", "ABCPE1234F")
    first = vmod._token["value"]
    vault.tokens[first] = 0  # token expires early / is revoked
    crypto._dek_cache.clear()
    assert crypto.decrypt("ws-app", stored) == "ABCPE1234F"
    assert vmod._token["value"] != first  # signed in again by itself
    os.environ["VAULT_SECRET_ID"] = "wrong"
    vmod._token.update(value=None, expires=0.0)
    crypto._dek_cache.clear()
    with pytest.raises(crypto.CryptoError, match="invalid role or secret"):
        crypto.decrypt("ws-app", stored)
    for k in ("VAULT_ROLE_ID", "VAULT_SECRET_ID"):
        os.environ.pop(k)
    vmod._token.update(value=None, expires=0.0)


def test_move_local_keys_to_vault_then_delete_key_file(vault, env):  # noqa: F811
    from privacy import crypto
    os.environ["AIBRIDGE_KEY_PROVIDER"] = "local"
    crypto._dek_cache.clear()
    stored = crypto.encrypt("ws-old", "aadhaar", "234567890124")
    assert db(env, "SELECT provider FROM privacy_keys WHERE workspace_id='ws-old'")[0][0] == "local"

    _use_vault(vault)
    out = crypto.migrate()
    assert out["moved"] >= 1
    wrapped, provider = db(env, "SELECT wrapped_key, provider FROM privacy_keys WHERE workspace_id='ws-old'")[0]
    assert provider == "vault" and wrapped.startswith("vault:v")
    os.remove(os.environ["AIBRIDGE_MASTER_KEY_FILE"])  # the local key file can go
    crypto._dek_cache.clear()
    assert crypto.decrypt("ws-old", stored) == "234567890124"
    assert crypto.provider_status()["to_migrate"] == 0


def test_rotate_in_vault_then_rewrap(vault, env):  # noqa: F811
    from privacy import crypto
    _use_vault(vault)
    stored = crypto.encrypt("ws-rot", "pan", "ABCPE1234F")
    vault.rotate("aibridge")
    out = crypto.rewrap_vault()
    assert out["rewrapped"] >= 1
    # the key damaged in an earlier test is reported, and didn't stop the others
    assert any(f.startswith("ws-b v1") for f in out["failed"])
    assert db(env, "SELECT wrapped_key FROM privacy_keys WHERE workspace_id='ws-rot'")[0][0].startswith("vault:v2:")
    crypto._dek_cache.clear()
    assert crypto.decrypt("ws-rot", stored) == "ABCPE1234F"
    assert crypto.provider_status()["vault"]["key"]["latest_version"] == 2


def test_shred_still_final_with_vault(vault):
    from privacy import crypto
    _use_vault(vault)
    stored = crypto.encrypt("ws-shred", "pan", "ABCPE1234F")
    crypto.shred("ws-shred", "test")
    with pytest.raises(crypto.CryptoError, match="shredded"):
        crypto.decrypt("ws-shred", stored)


def test_admin_endpoints(vault, client, env):  # noqa: F811
    import asyncio
    import auth
    from passlib.context import CryptContext
    from privacy import policy
    from privacy.api import get_current_user

    ctx = CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__rounds=4)
    auth.verify_password = lambda p, h: ctx.verify(p, h)
    type(asyncio.run(get_current_user())).password = ctx.hash(PASSWORD)
    policy.set_role("user-1", "admin")
    _use_vault(vault)

    status = client.get("/privacy/encryption").json()["key_provider"]
    assert status["provider"] == "vault" and status["vault"]["ok"] and status["vault"]["key"]["derived"]
    assert client.post("/privacy/keys/migrate", json={"password": "nope"}).status_code == 401
    assert client.post("/privacy/keys/migrate", json={"password": PASSWORD}).status_code == 200
    vault.rotate("aibridge")
    r = client.post("/privacy/keys/rewrap", json={"password": PASSWORD})
    assert r.status_code == 200 and r.json()["rewrapped"] >= 1
    log = client.get("/privacy/reveal-log").json()
    assert [e["outcome"] for e in log["entries"]][:2] == ["keys_rewrapped", "keys_migrated"] and log["chain"]["ok"]
