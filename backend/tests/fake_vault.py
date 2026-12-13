"""A small stand-in for HashiCorp Vault's Transit engine and AppRole sign-in, following the documented HTTP API
(https://developer.hashicorp.com/vault/api-docs/secret/transit). Used by tests/test_vault.py only; on a real
machine run `vault server -dev` instead (DATA_GOVERNANCE.md -> Vault)."""
import base64
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


class FakeVault:
    def __init__(self, root_token="root-token", mount="transit"):
        self.root = root_token
        self.mount = mount
        self.keys = {}
        self.tokens = {root_token: float("inf")}
        self.approles = {}
        self.lease = 3600
        self.calls = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.addr = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # --------------------------------------------------------------- crypto
    def create_key(self, name, derived=True, exportable=False):
        self.keys[name] = {"derived": derived, "exportable": exportable, "versions": {1: os.urandom(32)}, "latest": 1}

    def rotate(self, name):
        k = self.keys[name]
        k["latest"] += 1
        k["versions"][k["latest"]] = os.urandom(32)

    def _key(self, name, version, context):
        k = self.keys[name]
        base = k["versions"][version]
        if not k["derived"]:
            return base
        if not context:
            raise ValueError("missing 'context' for key derivation; the key was created using a derived key")
        return HKDF(hashes.SHA256(), 32, salt=None, info=base64.b64decode(context)).derive(base)

    def encrypt(self, name, plaintext, context, version=None):
        k = self.keys[name]
        v = version or k["latest"]
        nonce = os.urandom(12)
        ct = AESGCM(self._key(name, v, context)).encrypt(nonce, base64.b64decode(plaintext), None)
        return f"vault:v{v}:" + base64.b64encode(nonce + ct).decode()

    def decrypt(self, name, ciphertext, context):
        _, ver, b64 = ciphertext.split(":", 2)
        raw = base64.b64decode(b64)
        try:
            pt = AESGCM(self._key(name, int(ver[1:]), context)).decrypt(raw[:12], raw[12:], None)
        except KeyError:
            raise ValueError("invalid ciphertext: key version not found")
        except ValueError:
            raise
        except Exception:
            raise ValueError("cipher: message authentication failed")
        return base64.b64encode(pt).decode()

    # --------------------------------------------------------------- http
    def _handler(self):
        vault = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body=None):
                data = json.dumps(body or {}).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self, method):
                path = self.path.split("?")[0]
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                vault.calls.append((method, path))
                if path == "/v1/auth/approle/login":
                    if vault.approles.get(body.get("role_id")) != body.get("secret_id"):
                        return self._send(400, {"errors": ["invalid role or secret ID"]})
                    tok = "s." + base64.b16encode(os.urandom(8)).decode()
                    vault.tokens[tok] = time.time() + vault.lease
                    return self._send(200, {"auth": {"client_token": tok, "lease_duration": vault.lease}})
                if vault.tokens.get(self.headers.get("X-Vault-Token") or "", 0) < time.time():
                    return self._send(403, {"errors": ["permission denied"]})
                parts = path.split("/")[2:]  # [mount, op, name, (rotate)]
                if parts[0] != vault.mount or len(parts) < 3:
                    return self._send(404, {"errors": ["no handler for route"]})
                op, name = parts[1], parts[2]
                try:
                    if op == "keys" and method == "GET":
                        if name not in vault.keys:
                            return self._send(404, {"errors": []})
                        k = vault.keys[name]
                        return self._send(200, {"data": {"name": name, "type": "aes256-gcm96", "derived": k["derived"],
                                                         "exportable": k["exportable"], "latest_version": k["latest"],
                                                         "min_decryption_version": 1}})
                    if op == "keys" and len(parts) == 4 and parts[3] == "rotate":
                        vault.rotate(name)
                        return self._send(204)
                    if name not in vault.keys:
                        return self._send(400, {"errors": ["encryption key not found"]})
                    if op == "encrypt":
                        return self._send(200, {"data": {"ciphertext": vault.encrypt(name, body["plaintext"],
                                                                                     body.get("context"))}})
                    if op == "decrypt":
                        return self._send(200, {"data": {"plaintext": vault.decrypt(name, body["ciphertext"],
                                                                                    body.get("context"))}})
                    if op == "rewrap":
                        pt = vault.decrypt(name, body["ciphertext"], body.get("context"))
                        return self._send(200, {"data": {"ciphertext": vault.encrypt(name, pt, body.get("context"))}})
                except ValueError as exc:
                    return self._send(400, {"errors": [str(exc)]})
                return self._send(404, {"errors": ["no handler for route"]})

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

        return H
