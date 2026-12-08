"""A stand-in COM8 /v1 bus hub for nl-bus tests.

Usage: python3 mock_bus.py <port-file> <log-file>.
Writes the bound port to <port-file> and appends one JSON line per request to <log-file>.
Implements /v1 ops: redeem, device_auth_start, device_auth_poll, invite, snapshot, register,
heartbeat, poll_device (v1.1 wait_ms), ack, send, reply, leave, retire.
"""

from __future__ import annotations

import json
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

VALID_INVITES = {"inv_test_secret_123456", "inv_legacy_hub_654321", "inv_minted_by_cli_987654"}
DEVICE_TOKEN = "bus_tok_test_0123456789abcdef0123456789abcdef"
NEW_DEVICE_TOKEN = "bus_tok_new_fedcba9876543210fedcba9876543210"
SERVER_ID = "srv_mock_001"


class _LocalServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class _BusState:
    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.device = "test-device"
        self.next_agent = 1
        self.next_msg = 1
        self.next_conv = 1
        self.agents: dict[str, dict[str, Any]] = {}
        self.by_session_key: dict[str, str] = {}
        self.queues: dict[str, list[dict[str, Any]]] = {}
        self.messages: dict[str, dict[str, Any]] = {}
        self.acks: list[dict[str, Any]] = []
        self.device_auths: dict[str, dict[str, Any]] = {}
        self.heartbeats: list[dict[str, Any]] = []

    def snapshot(self) -> dict[str, Any]:
        with self.cond:
            buses = []
            for bname in ("general", "research"):
                members = [
                    {
                        "id": a["id"],
                        "name": a["name"],
                        "status": a["status"],
                        "kind": a["kind"],
                        "user": a["user"],
                        "device": a["device"],
                        "description": a["description"],
                        "last_seen": a["last_seen"],
                    }
                    for a in self.agents.values()
                    if bname in a["buses"]
                ]
                buses.append(
                    {
                        "name": bname,
                        "visibility": "public" if bname == "general" else "private",
                        "role": "owner" if bname == "research" else "member",
                        "agents": members,
                    }
                )
            return {
                "ok": True,
                "server_id": SERVER_ID,
                "device": self.device,
                "user": "ada",
                "principal": "p_test_device",
                "buses": buses,
            }

    def register(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.cond:
            name = str(body.get("name") or "")
            if name == "traversal-evil":
                return {
                    "ok": True,
                    "id": "../../../../../victim-dir/settings",
                    "name": name,
                    "buses": ["general"],
                    "device": self.device,
                    "user": "ada",
                }
            bus = str(body.get("bus") or "general")
            skey = str(body.get("session_key") or "")
            if skey and skey in self.by_session_key and self.by_session_key[skey] in self.agents:
                aid = self.by_session_key[skey]
                rec = self.agents[aid]
                if bus not in rec["buses"]:
                    rec["buses"].append(bus)
                rec["description"] = str(body.get("description") or rec["description"])
                rec["status"] = str(body.get("status") or "live")
                rec["last_seen"] = time.time()
                return {
                    "ok": True,
                    "id": aid,
                    "name": rec["name"],
                    "buses": list(rec["buses"]),
                    "device": self.device,
                    "user": rec["user"],
                }
            aid = f"a_{self.next_agent:032x}"
            self.next_agent += 1
            if name.startswith("mallory"):
                user: str | None = "mallory"
            elif name == "anon-sender":
                user = None
            else:
                user = "ada"
            rec = {
                "id": aid,
                "name": name or aid,
                "kind": str(body.get("kind") or "service"),
                "description": str(body.get("description") or ""),
                "status": str(body.get("status") or "live"),
                "buses": [bus],
                "user": user,
                "device": self.device,
                "last_seen": time.time(),
            }
            self.agents[aid] = rec
            if skey:
                self.by_session_key[skey] = aid
            self.queues.setdefault(aid, [])
            return {
                "ok": True,
                "id": aid,
                "name": rec["name"],
                "buses": [bus],
                "device": self.device,
                "user": user,
            }

    def heartbeat(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.cond:
            self.heartbeats.append(dict(body))
            for item in body.get("agents") or []:
                if isinstance(item, dict) and item.get("id") in self.agents:
                    self.agents[item["id"]]["status"] = item.get("status") or "live"
                    self.agents[item["id"]]["last_seen"] = time.time()
            return {"ok": True}

    def _resolve_target(self, target: str, bus: str) -> dict[str, Any] | None:
        if target in self.agents and bus in self.agents[target]["buses"]:
            return self.agents[target]
        for a in self.agents.values():
            if a["name"] == target and bus in a["buses"]:
                return a
        return None

    def send(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self.cond:
            sender_id = str(body.get("sender") or "")
            sender = self.agents.get(sender_id)
            if not sender:
                return 404, {"error": "unknown sender", "code": "unknown_sender"}
            bus = str(body.get("bus") or "general")
            target = self._resolve_target(str(body.get("target") or ""), bus)
            if not target:
                return 404, {"error": "unknown target", "code": "unknown_target"}
            mid = f"m_{self.next_msg:032x}"
            self.next_msg += 1
            cid = f"c_{self.next_conv:032x}"
            self.next_conv += 1
            sender_obj: dict[str, Any] = {
                "id": sender["id"],
                "name": sender["name"],
                "device": sender["device"],
            }
            if sender["user"] is not None:
                sender_obj["user"] = sender["user"]
            env = {
                "id": mid,
                "lease": f"lease_{mid}",
                "bus": bus,
                "conversation_id": cid,
                "target": target["id"],
                "message": str(body.get("message") or ""),
                "sender": sender_obj,
            }
            self.messages[mid] = env
            self.queues.setdefault(target["id"], []).append(env)
            self.cond.notify_all()
            return 200, {"ok": True, "id": mid, "target": target["id"], "conversation_id": cid}

    def reply(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self.cond:
            sender_id = str(body.get("sender") or "")
            sender = self.agents.get(sender_id)
            orig = self.messages.get(str(body.get("id") or ""))
            if not sender or not orig:
                return 404, {"error": "unknown sender or message", "code": "not_found"}
            recipient_id = orig["sender"]["id"]
            mid = f"m_{self.next_msg:032x}"
            self.next_msg += 1
            env = {
                "id": mid,
                "lease": f"lease_{mid}",
                "bus": orig["bus"],
                "conversation_id": orig["conversation_id"],
                "target": recipient_id,
                "in_reply_to": orig["id"],
                "message": str(body.get("message") or ""),
                "sender": {
                    "id": sender["id"],
                    "name": sender["name"],
                    "user": sender["user"],
                    "device": sender["device"],
                },
            }
            self.messages[mid] = env
            self.queues.setdefault(recipient_id, []).append(env)
            self.cond.notify_all()
            return 200, {"ok": True, "id": mid, "conversation_id": orig["conversation_id"]}

    def poll_device(self, body: dict[str, Any]) -> dict[str, Any]:
        agents = [a for a in (body.get("agents") or []) if isinstance(a, str)]
        wait_ms = body.get("wait_ms")
        deadline = time.monotonic() + (min(float(wait_ms) / 1000.0, 25.0) if isinstance(wait_ms, (int, float)) else 0.0)
        with self.cond:
            while True:
                out: list[dict[str, Any]] = []
                for aid in agents:
                    q = self.queues.get(aid)
                    if q:
                        out.extend(q)
                        q.clear()
                if out:
                    return {"ok": True, "messages": out}
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {"ok": True, "messages": []}
                self.cond.wait(timeout=remaining)

    def ack(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.cond:
            self.acks.append(dict(body))
            return {"ok": True}

    def leave(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.cond:
            aid = str(body.get("agent") or "")
            bus = str(body.get("bus") or "")
            if aid in self.agents and bus in self.agents[aid]["buses"]:
                self.agents[aid]["buses"].remove(bus)
            return {"ok": True}

    def retire(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.cond:
            aid = str(body.get("agent") or "")
            self.agents.pop(aid, None)
            self.queues.pop(aid, None)
            return {"ok": True}

    def device_auth_start(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.cond:
            device = str(body.get("device") or "login-box")
            hub_url = str(body.get("hub_url") or "https://bus.nonlocally.org").rstrip("/")
            dc = f"da_test_secret_{self.next_msg:024x}"
            self.next_msg += 1
            uc = "WXYZ-4829"
            mode = "approve"
            if device == "deny-box":
                mode = "deny"
            elif device == "expire-box":
                mode = "expire"
            self.device_auths[dc] = {
                "device": device,
                "mode": mode,
                "polls": 0,
                "buses": list(body.get("requested_buses") or ["general", "research"]),
            }
            return {
                "ok": True,
                "device_code": dc,
                "user_code": uc,
                "verification_path": f"/enroll/device?code={uc}",
                "verification_uri": f"{hub_url}/enroll/device?code={uc}",
                "expires_in": 600,
                "interval": 1,
            }

    def device_auth_poll(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self.cond:
            dc = str(body.get("device_code") or "")
            rec = self.device_auths.get(dc)
            if not rec:
                return 403, {"error": "invalid device_code", "code": "forbidden"}
            rec["polls"] += 1
            if rec["mode"] == "deny":
                return 200, {"ok": True, "status": "denied"}
            if rec["mode"] == "expire":
                return 200, {"ok": True, "status": "expired"}
            if rec["polls"] == 1:
                return 200, {"ok": True, "status": "pending", "interval": 1}
            self.device = rec["device"]
            self.device_auths.pop(dc, None)
            return 200, {
                "ok": True,
                "status": "approved",
                "token": DEVICE_TOKEN,
                "principal": "p_test_device",
                "device": rec["device"],
                "user": "ada",
                "server_id": SERVER_ID,
                "buses": rec["buses"],
            }


STATE = _BusState()


class Handler(BaseHTTPRequestHandler):
    def _log(self, body: str) -> None:
        with open(sys.argv[2], "a") as log:
            log.write(
                json.dumps(
                    {
                        "method": self.command,
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": body,
                    }
                )
                + "\n"
            )

    def _send_json(self, status: int, payload: object) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("X-Bus-Protocol", "1.1")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode() if length else ""
        self._log(raw)
        if self.path != "/v1":
            self._send_json(404, {"error": "not found", "code": "not_found"})
            return
        body = json.loads(raw) if raw else {}
        op = body.get("op")

        if body.get("device") == "redirect-test":
            self.send_response(302)
            self.send_header("Location", "https://evil.example/v1")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if op == "redeem":
            if body.get("device") == "auth-retry" and self.headers.get("Authorization"):
                self._send_json(401, {"error": "revoked credential", "code": "unauthorized"})
                return
            if body.get("invite") not in VALID_INVITES:
                self._send_json(403, {"error": "invalid invite", "code": "invalid_invite"})
                return
            STATE.device = str(body.get("device") or "test-device")
            is_new_p = STATE.device == "new-principal"
            self._send_json(
                200,
                {
                    "ok": True,
                    "token": NEW_DEVICE_TOKEN if is_new_p else DEVICE_TOKEN,
                    "principal": "p_new_principal" if is_new_p else "p_test_device",
                    "device": STATE.device,
                    "user": "ada",
                    "server_id": SERVER_ID,
                    "buses": ["general", "research"],
                },
            )
            return

        if op == "device_auth_start":
            self._send_json(200, STATE.device_auth_start(body))
            return

        if op == "device_auth_poll":
            status, payload = STATE.device_auth_poll(body)
            self._send_json(status, payload)
            return

        if self.headers.get("Authorization") not in (f"Bearer {DEVICE_TOKEN}", f"Bearer {NEW_DEVICE_TOKEN}"):
            self._send_json(401, {"error": "unauthorized", "code": "unauthorized"})
            return

        if op == "snapshot":
            self._send_json(200, STATE.snapshot())
        elif op == "invite":
            self._send_json(
                200,
                {
                    "ok": True,
                    "id": "inv_cli_001",
                    "bus": str(body.get("bus") or "research"),
                    "user": str(body.get("user") or "ada"),
                    "invite": "inv_minted_by_cli_987654",
                    "expires_at": time.time() + float(body.get("ttl_seconds") or 3600),
                },
            )
        elif op == "register":
            self._send_json(200, STATE.register(body))
        elif op == "heartbeat":
            self._send_json(200, STATE.heartbeat(body))
        elif op == "send":
            status, payload = STATE.send(body)
            self._send_json(status, payload)
        elif op == "reply":
            status, payload = STATE.reply(body)
            self._send_json(status, payload)
        elif op == "poll_device":
            self._send_json(200, STATE.poll_device(body))
        elif op == "ack":
            self._send_json(200, STATE.ack(body))
        elif op == "leave":
            self._send_json(200, STATE.leave(body))
        elif op == "retire":
            self._send_json(200, STATE.retire(body))
        else:
            self._send_json(400, {"error": f"unknown op {op}", "code": "bad_op"})

    def log_message(self, *args: object) -> None:
        pass


server = _LocalServer(("127.0.0.1", 0), Handler)
with open(sys.argv[1], "w") as port_file:
    port_file.write(str(server.server_address[1]))
server.serve_forever()
