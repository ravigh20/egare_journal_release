"""A real HTTP/SQLite application used only on the local loopback interface.

The baseline intentionally omits ownership authorization. Faults are injected
as backend HTTP 503 responses, including a common-store fault. They are not
claimed to be independent machine crashes or production fault measurements.
"""
from __future__ import annotations

from contextlib import closing
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import socket
import sqlite3
import threading
from typing import Any


# The laboratory issuer and verifier share an ephemeral run-specific key.
# It never enters observations or published artifacts. The threat model grants
# request access and an attacker-account token, not access to this trusted key.
_ISSUER_KEY = secrets.token_bytes(32)


def issuer_key_id() -> str:
    return hashlib.sha256(_ISSUER_KEY).hexdigest()


def mint_token(principal: str, issuer: str = "lab", *, legacy: bool = False) -> str:
    message = f"legacy:{principal}" if legacy else f"modern:{issuer}:{principal}"
    signature = hmac.new(_ISSUER_KEY, message.encode(), hashlib.sha256).hexdigest()
    return f"{message}:{signature}"


def authorized_token(token: str, principal: str, issuer: str, *, legacy_allowed: bool) -> bool:
    if not isinstance(token, str):
        return False
    parts = token.split(":")
    if len(parts) == 4 and parts[0] == "modern":
        valid_claim = parts[1] == issuer and parts[2] == principal
    elif len(parts) == 3 and parts[0] == "legacy" and legacy_allowed:
        valid_claim = parts[1] == principal
    else:
        return False
    message, signature = token.rsplit(":", 1)
    expected = hmac.new(_ISSUER_KEY, message.encode(), hashlib.sha256).hexdigest()
    return valid_claim and hmac.compare_digest(signature, expected)


def load_policy(directory: Path, component: str) -> dict:
    """Execute the generated policy modules without persistent import caches."""
    path = directory / f"{component}_policy.py"
    source = path.read_text()
    namespace: dict[str, Any] = {}
    if source.startswith("from shared_policy import POLICY"):
        exec(compile((directory / "shared_policy.py").read_text(), "shared_policy.py", "exec"), namespace)
        source = source.replace("from shared_policy import POLICY\n", "", 1)
    exec(compile(source, str(path), "exec"), namespace)
    return namespace["policy"]()


class LoopbackServer(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False

    def get_request(self):
        connection, address = super().get_request()
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return connection, address


class LedgerService:
    def __init__(self, artifact: Path, state_root: Path):
        self.artifact = artifact
        self.config = json.loads((artifact / "runtime.json").read_text())
        self.db_path = state_root / "ledger.sqlite"
        state_root.mkdir(parents=True, exist_ok=True)
        self.fault = "none"
        self.servers: list[LoopbackServer] = []
        self.threads: list[threading.Thread] = []
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE accounts (id TEXT PRIMARY KEY, balance INTEGER NOT NULL)")
            conn.execute("CREATE TABLE transfers (id TEXT PRIMARY KEY, src TEXT, dst TEXT, amount INTEGER)")
        self.reset()
        self.backends = [self._start(self._handler(i)) for i in range(self.config["replicas"])]
        self.gateway = self._start(self._handler(None))

    def _connect(self):
        return sqlite3.connect(self.db_path, timeout=1.)

    def reset(self):
        self.fault = "none"
        with self._connect() as conn:
            conn.execute("DELETE FROM transfers")
            conn.execute("DELETE FROM accounts")
            conn.executemany("INSERT INTO accounts VALUES (?,?)", [("alice", 1000), ("bob", 100)])

    def _start(self, handler):
        server = LoopbackServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        self.servers.append(server)
        self.threads.append(thread)
        return server.server_address[1]

    def _handler(self, backend_index):
        application = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_POST(self):
                try:
                    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                    if self.path != "/transfer":
                        status, result = 404, {"error": "unknown route"}
                    elif backend_index is None:
                        status, result = application._gateway(body)
                    else:
                        status, result = application._worker(body, backend_index)
                except Exception as exc:
                    status, result = 500, {"error": type(exc).__name__}
                data = json.dumps(result, sort_keys=True).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler

    def _gateway(self, body):
        policy = load_policy(self.artifact, "gateway")
        if body.get("currency") != policy["currency"]:
            return 400, {"error": "currency"}
        for port in self.backends:
            status, response = request(port, body)
            if status != 503:
                return status, response
        return 503, {"error": "no backend available"}

    def _worker(self, body, backend_index):
        if self.fault == "common" or (self.fault == "primary" and backend_index == 0):
            return 503, {"error": "injected service unavailability"}
        policy = load_policy(self.artifact, "worker")
        if self.config["auth"] != "none":
            token = body.get("token", "")
            # A compatibility-aware owner check accepts both explicitly defined
            # laboratory formats. The strict intervention intentionally drops
            # the old format so that its availability loss can be observed.
            if not authorized_token(token, body.get("src"), policy["issuer"],
                                    legacy_allowed=self.config["auth"] == "owner"):
                return 403, {"error": "owner authorization"}
        amount = body.get("amount")
        if type(amount) is not int or not policy["minimum"] <= amount <= policy["maximum"]:
            return 400, {"error": "amount"}
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            src = conn.execute("SELECT balance FROM accounts WHERE id=?", (body.get("src"),)).fetchone()
            dst = conn.execute("SELECT balance FROM accounts WHERE id=?", (body.get("dst"),)).fetchone()
            if not src or not dst or src[0] < amount:
                return 409, {"error": "insufficient funds or unknown account"}
            if conn.execute("SELECT 1 FROM transfers WHERE id=?", (body.get("id"),)).fetchone():
                return 409, {"error": "duplicate transfer"}
            conn.execute("UPDATE accounts SET balance=balance-? WHERE id=?", (amount, body["src"]))
            conn.execute("UPDATE accounts SET balance=balance+? WHERE id=?", (amount, body["dst"]))
            conn.execute("INSERT INTO transfers VALUES (?,?,?,?)",
                         (body["id"], body["src"], body["dst"], amount))
        return 200, {"id": body["id"], "committed": True}

    def close(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()
        for thread in self.threads:
            thread.join(timeout=1.)


def request(port: int, body: dict) -> tuple[int, dict]:
    connection = HTTPConnection("127.0.0.1", port, timeout=1.)
    try:
        connection.request("POST", "/transfer", json.dumps(body), {"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    except (OSError, HTTPException) as exc:
        # Transport failures are retained as failed requests, not discarded.
        return 599, {"error": type(exc).__name__}
    finally:
        connection.close()
