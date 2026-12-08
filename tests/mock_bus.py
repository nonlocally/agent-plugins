"""A stand-in COM8 /v1 bus hub for nl-bus tests.

Usage: python3 mock_bus.py <port-file> <log-file>.
Writes the bound port to <port-file> and appends one JSON line per request to <log-file>.
Implements /v1 ops: redeem, snapshot, register, heartbeat, poll_device (v1.1 wait_ms),
ack, send, reply, leave, retire.
"""

from __future__ import annotations

import json
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

VALID_INVITES = {"inv_test_secret_123456", "inv_legacy_hub_654321"}
DEVICE_TOKEN = "bus_tok_test_0123456789abcdef0123456789abcdef"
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
        self.queues: dict[str, list[dict[str, Any]]] = {}
        self.messages: dict[str, dict[str, Any]] = {}
        self.acks: list[dict[str, Any]] = []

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
                        "role": "member",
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
            aid = f"a_{self.next_agent}"
            self.next_agent += 1
            bus = str(body.get("bus") or "general")
            name = str(body.get("name") or aid)
            user = "mallory" if name.startswith("mallory") else "ada"
            rec = {
                "id": aid,
                "name": name,
                "kind": str(body.get("kind") or "service"),
                "description": str(body.get("description") or ""),
                "status": str(body.get("status") or "live"),
                "buses": [bus],
                "user": user,
                "device": self.device,
                "last_seen": time.time(),
            }
            self.agents[aid] = rec
            self.queues.setdefault(aid, [])
            return {
                "ok": True,
                "id": aid,
                "name": name,
                "buses": [bus],
                "device": self.device,
                "user": user,
            }

    def heartbeat(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.cond:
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
            mid = f"m_{self.next_msg}"
            self.next_msg += 1
            cid = f"c_{self.next_conv}"
            self.next_conv += 1
            env = {
                "id": mid,
                "lease": f"lease_{mid}",
                "bus": bus,
                "conversation_id": cid,
                "target": target["id"],
                "message": str(body.get("message") or ""),
                "sender": {
                    "id": sender["id"],
                    "name": sender["name"],
                    "user": sender["user"],
                    "device": sender["device"],
                },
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
            mid = f"m_{self.next_msg}"
            self.next_msg += 1
            env = {
                "id": mid,
                "lease": f"lease_{mid}",
                "bus": orig["bus"],
                "conversation_id": orig["conversation_id"],
                "target": recipient_id,
                "reply_to": orig["id"],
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

        if op == "redeem":
            if body.get("invite") not in VALID_INVITES:
                self._send_json(403, {"error": "invalid invite", "code": "invalid_invite"})
                return
            STATE.device = str(body.get("device") or "test-device")
            self._send_json(
                200,
                {
                    "ok": True,
                    "token": DEVICE_TOKEN,
                    "principal": "p_test_device",
                    "device": STATE.device,
                    "user": "ada",
                    "server_id": SERVER_ID,
                    "buses": ["general", "research"],
                },
            )
            return

        if self.headers.get("Authorization") != f"Bearer {DEVICE_TOKEN}":
            self._send_json(401, {"error": "unauthorized", "code": "unauthorized"})
            return

        if op == "snapshot":
            self._send_json(200, STATE.snapshot())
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
