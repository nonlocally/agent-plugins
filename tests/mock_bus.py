"""A stand-in COM8 /v1 bus hub for nl-bus tests.

Usage: python3 mock_bus.py <port-file> <log-file>.
Writes the bound port to <port-file> and appends one JSON line per request to <log-file>.
Implements /v1 ops: redeem, device_auth_start, device_auth_poll, invite, snapshot, register,
heartbeat, poll_device (v1.1 wait_ms), ack, send, reply, leave, retire.
"""

from __future__ import annotations

import json
import select
import socket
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
        self.in_flight: dict[str, dict[str, dict[str, Any]]] = {}
        self.messages: dict[str, dict[str, Any]] = {}
        self.dropped_send_ids: set[str] = set()
        self.dropped_poll_agents: set[str] = set()
        self.acks: list[dict[str, Any]] = []
        self.device_auths: dict[str, dict[str, Any]] = {}
        self.heartbeats: list[dict[str, Any]] = []
        self.topologies: dict[str, dict[str, Any]] = {}
        self.work_queues: dict[tuple[str, str], dict[str, Any]] = {}
        self.next_q = 1
        self.next_qi = 1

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
            mid = str(body.get("id") or f"m_{self.next_msg:032x}")
            existing = self.messages.get(mid)
            if existing is not None:
                return 200, {
                    "ok": True,
                    "id": mid,
                    "target": existing["target"],
                    "conversation_id": existing["conversation_id"],
                }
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

    def poll_device(self, body: dict[str, Any], *, is_disconnected: Any = None) -> dict[str, Any]:
        agents = [a for a in (body.get("agents") or []) if isinstance(a, str)]
        wait_ms = body.get("wait_ms")
        max_per_target = int(body.get("max_per_target") or 1)
        deadline = time.monotonic() + (min(float(wait_ms) / 1000.0, 25.0) if isinstance(wait_ms, (int, float)) else 0.0)
        with self.cond:
            while True:
                if is_disconnected is not None and is_disconnected():
                    return {"ok": True, "messages": []}
                out: list[dict[str, Any]] = []
                for aid in agents:
                    q = self.queues.get(aid)
                    leased_map = self.in_flight.setdefault(aid, {})
                    slots = max(0, max_per_target - len(leased_map))
                    if q and slots > 0:
                        take = q[:slots]
                        del q[:slots]
                        for item in take:
                            leased_map[str(item["id"])] = item
                        out.extend(take)
                if out:
                    return {"ok": True, "messages": out}
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {"ok": True, "messages": []}
                self.cond.wait(timeout=min(remaining, 0.1))

    def ack(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.cond:
            self.acks.append(dict(body))
            aid = str(body.get("agent") or "")
            mid = str(body.get("id") or "")
            if aid in self.in_flight:
                self.in_flight[aid].pop(mid, None)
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

    def send_batch(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        items = body.get("items") or []
        results: list[dict[str, Any]] = []
        sent = 0
        failed = 0
        for item in items:
            if not isinstance(item, dict):
                failed += 1
                results.append({"ok": False, "code": "invalid_request", "error": "invalid item"})
                continue
            status, payload = self.send(item)
            if status == 200:
                sent += 1
                results.append({"ok": True, **payload})
            else:
                failed += 1
                results.append({"ok": False, **payload})
        return 200, {"ok": True, "sent": sent, "failed": failed, "results": results}

    def bus_acl_summary(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        bus = str(body.get("bus") or "")
        if bus not in ("general", "research"):
            return 404, {"error": "bus not found", "code": "not_found"}
        return 200, {
            "ok": True,
            "bus": bus,
            "visibility": "open" if bus == "general" else "private",
            "acl_version": 3,
            "explicit_accounts": [{"user": "ada", "owui_subs": ["sub-ada-1"]}],
            "group_ids": [],
            "has_unlinked_principals": False,
            "has_active_event_guests": False,
            "has_gateway_viewers": False,
        }

    def topology_get(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        key = f"{body.get('bus')}/{body.get('swarm_id') or ''}"
        return 200, {
            "ok": True,
            "bus": body.get("bus"),
            "swarm_id": body.get("swarm_id"),
            "topology": self.topologies.get(key),
        }

    def topology_put(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        key = f"{body.get('bus')}/{body.get('swarm_id') or ''}"
        cur = self.topologies.get(key)
        cur_ver = int(cur["version"]) if cur else 0
        if_ver = body.get("if_version")
        if if_ver is not None and int(if_ver) != cur_ver:
            return 409, {"error": f"version conflict (current {cur_ver})", "code": "version_conflict"}
        if body.get("spec") is None:
            self.topologies.pop(key, None)
            return 200, {"ok": True, "bus": body.get("bus"), "swarm_id": body.get("swarm_id"), "cleared": True}
        spec = body["spec"]
        new_ver = cur_ver + 1
        topo = {
            "version": new_ver,
            "default": str(spec.get("default", "deny")),
            "rule_count": len(spec.get("rules") or []),
            "spec": spec,
            "spec_sha256": "0" * 64,
            "active": bool(body.get("activate", True)),
        }
        self.topologies[key] = topo
        return 200, {"ok": True, "bus": body.get("bus"), "swarm_id": body.get("swarm_id"), "topology": topo}

    def queue_list(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        bus = str(body.get("bus") or "")
        out = []
        for (bname, _qname), q in self.work_queues.items():
            if bname != bus:
                continue
            counts = {"ready": 0, "claimed": 0, "acked": 0, "dead": 0, "cancelled": 0}
            for it in q["items"]:
                if it["state"] in counts:
                    counts[it["state"]] += 1
            out.append({
                "id": q["id"],
                "name": q["name"],
                "swarm_id": q.get("swarm_id"),
                "mode": q["mode"],
                "shared": q["shared"],
                "pending": counts["ready"],
                "claimed": counts["claimed"],
                "acked": counts["acked"],
                "dead": counts["dead"],
                "cancelled": counts["cancelled"],
                "metadata": q["metadata"],
            })
        return 200, {"ok": True, "bus": bus, "queues": out}

    def queue_create(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        bus = str(body.get("bus") or "")
        name = str(body.get("name") or "")
        key = (bus, name)
        if key not in self.work_queues:
            qid = f"q_{self.next_q:016x}"
            self.next_q += 1
            self.work_queues[key] = {
                "id": qid,
                "bus": bus,
                "name": name,
                "mode": str(body.get("mode") or "unordered"),
                "shared": bool(body.get("shared")),
                "swarm_id": body.get("swarm_id"),
                "metadata": body.get("metadata") or {},
                "items": [],
            }
        q = self.work_queues[key]
        return 200, {"ok": True, "queue_id": q["id"], "name": q["name"], "bus": bus, "mode": q["mode"], "shared": q["shared"]}

    def queue_put(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        key = (str(body.get("bus") or ""), str(body.get("queue") or ""))
        q = self.work_queues.get(key)
        if not q:
            return 404, {"error": "unknown queue", "code": "not_found"}
        out_items = []
        for entry in body.get("items") or []:
            iid = f"qi_{self.next_qi:016x}"
            self.next_qi += 1
            rec = {
                "id": iid,
                "client_item_id": entry.get("id"),
                "body": entry.get("body"),
                "group_key": entry.get("group_key"),
                "affinity_key": entry.get("affinity_key"),
                "tag": entry.get("tag"),
                "state": "ready",
                "attempts": 0,
                "lease": None,
            }
            q["items"].append(rec)
            out_items.append({"id": iid, "state": "ready"})
        return 200, {"ok": True, "queue_id": q["id"], "queue": q["name"], "items": out_items}

    def queue_claim(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        key = (str(body.get("bus") or ""), str(body.get("queue") or ""))
        q = self.work_queues.get(key)
        if not q:
            return 404, {"error": "unknown queue", "code": "not_found"}
        max_n = int(body.get("max") or 1)
        claimed = []
        for it in q["items"]:
            if it["state"] == "ready" and len(claimed) < max_n:
                it["state"] = "claimed"
                it["attempts"] += 1
                it["lease"] = f"ql_{it['id']}"
                claimed.append(dict(it))
        return 200, {"ok": True, "queue_id": q["id"], "queue": q["name"], "items": claimed}

    def queue_extend(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return 200, {"ok": True, "id": body.get("id"), "lease": body.get("lease"), "lease_seconds": body.get("lease_s")}

    def queue_ack(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        key = (str(body.get("bus") or ""), str(body.get("queue") or ""))
        q = self.work_queues.get(key)
        if not q:
            return 404, {"error": "unknown queue", "code": "not_found"}
        for it in q["items"]:
            if it["id"] == body.get("id"):
                it["state"] = "acked"
                it["body"] = None
        return 200, {"ok": True, "queue_id": q["id"], "queue": q["name"], "acked": 1, "failed": 0}

    def queue_nack(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        key = (str(body.get("bus") or ""), str(body.get("queue") or ""))
        q = self.work_queues.get(key)
        if not q:
            return 404, {"error": "unknown queue", "code": "not_found"}
        action = str(body.get("action") or "requeue")
        new_state = "dead" if action == "dead" else "ready"
        for it in q["items"]:
            if it["id"] == body.get("id"):
                it["state"] = new_state
        return 200, {"ok": True, "id": body.get("id"), "state": new_state}

    def queue_cancel(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        key = (str(body.get("bus") or ""), str(body.get("queue") or ""))
        q = self.work_queues.get(key)
        if not q:
            return 404, {"error": "unknown queue", "code": "not_found"}
        ids = set(body.get("ids") or [])
        tags = set(body.get("tags") or [])
        gkeys = set(body.get("group_keys") or [])
        akeys = set(body.get("affinity_keys") or [])
        cids = set(body.get("client_item_ids") or [])
        cancelled_items = []
        for it in q["items"]:
            if it["state"] not in ("ready", "claimed"):
                continue
            if (
                it["id"] in ids
                or (it.get("client_item_id") in cids)
                or (it.get("tag") in tags)
                or (it.get("group_key") in gkeys)
                or (it.get("affinity_key") in akeys)
            ):
                it["state"] = "cancelled"
                it["body"] = None
                cancelled_items.append({"id": it["id"], "client_item_id": it.get("client_item_id")})
        return 200, {
            "ok": True,
            "bus": q["bus"],
            "queue_id": q["id"],
            "queue": q["name"],
            "cancelled_count": len(cancelled_items),
            "has_more": False,
            "cancelled": cancelled_items,
        }

    def queue_set_metadata(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        key = (str(body.get("bus") or ""), str(body.get("queue") or ""))
        q = self.work_queues.get(key)
        if not q:
            return 404, {"error": "unknown queue", "code": "not_found"}
        q["metadata"] = body.get("metadata") or {}
        return 200, {"ok": True, "queue_id": q["id"], "metadata": q["metadata"]}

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
                    "expires_at": time.time() + float(body.get("ttl") or 3600),
                },
            )
        elif op == "register":
            self._send_json(200, STATE.register(body))
        elif op == "heartbeat":
            self._send_json(200, STATE.heartbeat(body))
        elif op == "send":
            status, payload = STATE.send(body)
            mid = str(body.get("id") or "")
            if status == 200 and body.get("message") == "__DROP_SEND_ONCE__" and mid not in STATE.dropped_send_ids:
                STATE.dropped_send_ids.add(mid)
                self.close_connection = True
                return
            self._send_json(status, payload)
        elif op == "send_batch":
            status, payload = STATE.send_batch(body)
            self._send_json(status, payload)
        elif op == "bus_acl_summary":
            status, payload = STATE.bus_acl_summary(body)
            self._send_json(status, payload)
        elif op == "topology_get":
            status, payload = STATE.topology_get(body)
            self._send_json(status, payload)
        elif op == "topology_put":
            status, payload = STATE.topology_put(body)
            self._send_json(status, payload)
        elif op == "queue_list":
            status, payload = STATE.queue_list(body)
            self._send_json(status, payload)
        elif op == "queue_create":
            status, payload = STATE.queue_create(body)
            self._send_json(status, payload)
        elif op == "queue_put":
            status, payload = STATE.queue_put(body)
            self._send_json(status, payload)
        elif op == "queue_claim":
            status, payload = STATE.queue_claim(body)
            self._send_json(status, payload)
        elif op == "queue_extend":
            status, payload = STATE.queue_extend(body)
            self._send_json(status, payload)
        elif op == "queue_ack":
            status, payload = STATE.queue_ack(body)
            self._send_json(status, payload)
        elif op == "queue_nack":
            status, payload = STATE.queue_nack(body)
            self._send_json(status, payload)
        elif op == "queue_cancel":
            status, payload = STATE.queue_cancel(body)
            self._send_json(status, payload)
        elif op == "queue_set_metadata":
            status, payload = STATE.queue_set_metadata(body)
            self._send_json(status, payload)
        elif op == "reply":
            status, payload = STATE.reply(body)
            self._send_json(status, payload)
        elif op == "poll_device":
            poll_agents = [a for a in (body.get("agents") or []) if isinstance(a, str)]
            for aid in poll_agents:
                agent_rec = STATE.agents.get(aid)
                if agent_rec and agent_rec.get("name") == "drop-watch" and aid not in STATE.dropped_poll_agents:
                    STATE.dropped_poll_agents.add(aid)
                    self.close_connection = True
                    return
            sock = self.connection

            def _disconnected() -> bool:
                try:
                    r, _, _ = select.select([sock], [], [], 0)
                    if r:
                        data = sock.recv(1, socket.MSG_PEEK)
                        return len(data) == 0
                except OSError:
                    return True
                return False

            self._send_json(200, STATE.poll_device(body, is_disconnected=_disconnected))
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
