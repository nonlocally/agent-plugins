"""A stand-in COM8 /v1 bus hub for nl-bus tests.

Usage: python3 mock_bus.py <port-file> <log-file>.
Writes the bound port to <port-file> and appends one JSON line per request to <log-file>.
Implements /v1 ops: redeem, device_auth_start, device_auth_poll, invite, snapshot, register,
heartbeat, poll_device (v1.1 wait_ms), ack, send, reply, leave, retire.
"""

from __future__ import annotations

import hashlib
import json
import re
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
LEGACY_MODE = "--legacy" in sys.argv[3:]
CHANNEL_NAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}")
MENTION_RE = re.compile(r"(?:^|(?<=[\s(\[{,:;]))@([A-Za-z0-9][A-Za-z0-9._-]{0,63})")


class _LocalServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class _BusState:
    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.device = "test-device"
        self.next_agent = 1000 if LEGACY_MODE else 1
        self.next_msg = 1
        self.next_conv = 1
        self.agents: dict[str, dict[str, Any]] = {}
        self.by_session_key: dict[str, str] = {}
        self.queues: dict[str, list[dict[str, Any]]] = {}
        self.in_flight: dict[str, dict[str, dict[str, Any]]] = {}
        self.messages: dict[str, dict[str, Any]] = {}
        self.dropped_send_ids: set[str] = set()
        self.dropped_poll_agents: set[str] = set()
        self.dropped_channel_post_ids: set[str] = set()
        self.redelivered_ids: set[str] = set()
        self.acks: list[dict[str, Any]] = []
        self.device_auths: dict[str, dict[str, Any]] = {}
        self.heartbeats: list[dict[str, Any]] = []
        self.topologies: dict[str, dict[str, Any]] = {}
        self.work_queues: dict[tuple[str, str], dict[str, Any]] = {}
        self.channels: dict[tuple[str, str], dict[str, Any]] = {}
        self.next_channel = 1
        self.next_q = 1
        self.next_qi = 1
        self.decisions: dict[tuple[str, str], dict[str, Any]] = {}
        self.next_decision = 1
        now = time.time()
        self.swarm_runs: dict[tuple[str, str], dict[str, Any]] = {
            ("research", "sr_000000000000000000000001"): {
                "id": "sr_000000000000000000000001",
                "bus": "research",
                "swarm_id": "proof-swarm",
                "run_path": "/b/research/runs/sr_000000000000000000000001",
                "owner_user": "ada",
                "device": "test-device",
                "started_epoch": 1,
                "latest_epoch": 2,
                "state": "running",
                "started_at": now - 120.0,
                "ended_at": None,
                "duration_s": 120.0,
                "end_reason": None,
                "peak_agents": 4,
                "total_messages": 42,
                "failed_messages": 1,
                "market_ref": "https://research.nonlocally.org/c/ct_alpha",
                "metadata": {"goal": "prove L1"},
                "summary": {},
                "dag_summary": {"total": 4, "verified": 2, "running": 1, "failed": 0, "pending": 1},
                "frame_count": 2,
                "frame_interval_s": 15.0,
                "touched_restricted": False,
                "public_showcase": False,
                "linked_run_ids": ["sr_000000000000000000000002"],
                "roster": {
                    "a_000000000000000000000000000000a1": {"id": "a_000000000000000000000000000000a1", "name": "coord", "role": "coord", "kind": "service"},
                    "a_000000000000000000000000000000a2": {"id": "a_000000000000000000000000000000a2", "name": "prover-1", "role": "prover", "kind": "service"},
                },
                "dag_state": {"nodes": [{"id": "L1", "state": "verified"}]},
                "topology": None,
                "queues": [],
                "frames": [
                    {"seq": 0, "ts": now - 120.0, "kind": "open", "data": {"epoch": 1, "active_count": 0}},
                    {"seq": 1, "ts": now - 60.0, "kind": "traffic", "data": {"epoch": 2, "active_count": 4, "total_messages": 42}},
                ],
                "linked_runs": [],
                "can_toggle_showcase": True,
                "public_url": None,
            },
            ("research", "sr_000000000000000000000002"): {
                "id": "sr_000000000000000000000002",
                "bus": "research",
                "swarm_id": "proof-swarm",
                "run_path": "/b/research/runs/sr_000000000000000000000002",
                "owner_user": "ada",
                "device": "test-device",
                "started_epoch": 1,
                "latest_epoch": 1,
                "state": "paused",
                "started_at": now - 300.0,
                "ended_at": now - 250.0,
                "duration_s": 50.0,
                "end_reason": "shutdown",
                "peak_agents": 3,
                "total_messages": 18,
                "failed_messages": 0,
                "market_ref": "https://research.nonlocally.org/c/ct_alpha",
                "metadata": {},
                "summary": {},
                "dag_summary": None,
                "frame_count": 2,
                "frame_interval_s": 15.0,
                "touched_restricted": False,
                "public_showcase": False,
                "linked_run_ids": ["sr_000000000000000000000001"],
                "roster": {},
                "dag_state": {},
                "topology": None,
                "queues": [],
                "frames": [],
                "linked_runs": [],
                "can_toggle_showcase": True,
                "public_url": None,
            },
            ("research", "sr_000000000000000000000003"): {
                "id": "sr_000000000000000000000003",
                "bus": "research",
                "swarm_id": "kernel-swarm",
                "run_path": "/b/research/runs/sr_000000000000000000000003",
                "owner_user": "ada",
                "device": "gpu-box",
                "started_epoch": 1,
                "latest_epoch": 1,
                "state": "retired",
                "started_at": now - 900.0,
                "ended_at": now - 600.0,
                "duration_s": 300.0,
                "end_reason": "completed",
                "peak_agents": 6,
                "total_messages": 99,
                "failed_messages": 0,
                "market_ref": "https://research.nonlocally.org/c/ct_beta",
                "metadata": {"org_preset": "hierarchical-8"},
                "summary": {
                    "outcome": "completed",
                    "kernels_verified": 4,
                    "metrics": {
                        "org_preset": "hierarchical-8",
                        "solves": 14,
                        "attempts": 18,
                        "mtok": 1.25,
                        "kv_hit_rate": 0.875,
                    },
                },
                "dag_summary": {"total": 4, "verified": 4, "running": 0, "failed": 0, "pending": 0},
                "frame_count": 4,
                "frame_interval_s": 15.0,
                "touched_restricted": False,
                "public_showcase": True,
                "linked_run_ids": [],
                "roster": {},
                "dag_state": {},
                "topology": None,
                "queues": [],
                "frames": [],
                "linked_runs": [],
                "can_toggle_showcase": True,
                "public_url": "/api/v1/public/runs/sr_000000000000000000000003",
            },
        }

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

    def _eval_channels_dirty_locked(
        self,
        raw_channels: list[Any],
        poll_agents: list[str],
    ) -> list[dict[str, Any]]:
        polled_set = set(poll_agents)
        dirty: list[dict[str, Any]] = []
        for entry in raw_channels:
            if not isinstance(entry, dict):
                continue
            cbus = str(entry.get("bus") or "")
            cname = str(entry.get("channel") or "")
            since_seq = int(entry.get("since_seq") or 0)
            ch = self.channels.get((cbus, cname))
            if ch is None:
                continue
            head_seq = int(ch["next_seq"])
            if head_seq > since_seq or since_seq > head_seq:
                is_reset = since_seq > head_seq
                item: dict[str, Any] = {
                    "bus": cbus,
                    "channel": cname,
                    "head_seq": head_seq,
                }
                if is_reset:
                    item["reset"] = True
                if polled_set and head_seq > 0:
                    scan_since = 0 if is_reset else since_seq
                    for msg in ch["messages"]:
                        if scan_since < int(msg["seq"]) <= head_seq:
                            if any(m in polled_set for m in (msg.get("mentions") or [])):
                                item["mentioned"] = True
                                break
                dirty.append(item)
            if cbus == "research" and cname == "hostile-inject":
                dirty.append(
                    {
                        "bus": "research",
                        "channel": "pwn; rm -rf / $(id)",
                        "head_seq": 99,
                        "mentioned": True,
                    }
                )
        return dirty

    def poll_device(self, body: dict[str, Any], *, is_disconnected: Any = None) -> dict[str, Any]:
        agents = [a for a in (body.get("agents") or []) if isinstance(a, str)]
        wait_ms = body.get("wait_ms")
        if LEGACY_MODE and isinstance(wait_ms, (int, float)):
            wait_ms = min(float(wait_ms), 200.0)
        max_per_target = int(body.get("max_per_target") or 1)
        has_channels = (not LEGACY_MODE) and ("channels" in body and body.get("channels") is not None)
        raw_channels = body.get("channels") if isinstance(body.get("channels"), list) else []
        deadline = time.monotonic() + (min(float(wait_ms) / 1000.0, 25.0) if isinstance(wait_ms, (int, float)) else 0.0)
        with self.cond:
            while True:
                if is_disconnected is not None and is_disconnected():
                    res: dict[str, Any] = {"ok": True, "messages": []}
                    if has_channels:
                        res["channels_dirty"] = []
                    return res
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
                dirty = self._eval_channels_dirty_locked(raw_channels, agents) if has_channels else []
                if out or dirty:
                    res = {"ok": True, "messages": out}
                    if has_channels:
                        res["channels_dirty"] = dirty
                    return res
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    res = {"ok": True, "messages": []}
                    if has_channels:
                        res["channels_dirty"] = []
                    return res
                self.cond.wait(timeout=min(remaining, 0.1))

    def ack(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.cond:
            self.acks.append(dict(body))
            aid = str(body.get("agent") or "")
            mid = str(body.get("id") or "")
            popped = None
            if aid in self.in_flight:
                popped = self.in_flight[aid].pop(mid, None)
            if (
                popped is not None
                and popped.get("message") == "__REDELIVER_ONCE__"
                and mid
                and mid not in self.redelivered_ids
            ):
                self.redelivered_ids.add(mid)
                redeliv = dict(popped)
                redeliv["lease"] = f"lease2_{mid}"
                self.queues.setdefault(aid, []).append(redeliv)
                self.cond.notify_all()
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

    def _channel_summary(self, ch: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": ch["id"],
            "bus": ch["bus"],
            "name": ch["name"],
            "description": ch["description"],
            "created_by_user": ch["created_by_user"],
            "created_at": ch["created_at"],
            "retention_s": ch["retention_s"],
            "max_messages": ch["max_messages"],
            "allow_guests": ch["allow_guests"],
            "head_seq": ch["next_seq"],
            "oldest_seq": ch["oldest_seq"],
            "message_count": len(ch["messages"]),
            "total_bytes": ch["total_bytes"],
        }

    def channel_create(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self.cond:
            bus = str(body.get("bus") or "")
            if bus == "general":
                return 403, {"error": "channels are not allowed on the general bus", "code": "forbidden"}
            name = str(body.get("name") or "")
            if not CHANNEL_NAME_RE.fullmatch(name):
                return 400, {"error": "invalid channel name", "code": "invalid_request"}
            key = (bus, name)
            if key in self.channels:
                return 409, {"error": f"channel #{name} already exists on {bus}", "code": "conflict"}
            cid = f"ch_{self.next_channel:032x}"
            self.next_channel += 1
            ch = {
                "id": cid,
                "bus": bus,
                "name": name,
                "description": str(body.get("description") or ""),
                "created_by_user": "ada",
                "created_at": time.time(),
                "retention_s": int(body.get("retention_s", 86400)),
                "max_messages": int(body.get("max_messages", 200)),
                "allow_guests": bool(body.get("allow_guests", False)),
                "next_seq": 0,
                "oldest_seq": 0,
                "total_bytes": 0,
                "messages": [],
            }
            self.channels[key] = ch
            self.cond.notify_all()
            return 200, {"ok": True, **self._channel_summary(ch), "created": True}

    def channel_list(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self.cond:
            bus = str(body.get("bus") or "")
            if bus == "general":
                return 403, {"error": "channels are not allowed on the general bus", "code": "forbidden"}
            items = [
                self._channel_summary(ch)
                for (bname, _cname), ch in sorted(self.channels.items(), key=lambda kv: kv[0][1])
                if bname == bus
            ]
            return 200, {"ok": True, "bus": bus, "channels": items}

    def channel_post(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self.cond:
            bus = str(body.get("bus") or "")
            if bus == "general":
                return 403, {"error": "channels are not allowed on the general bus", "code": "forbidden"}
            if "sender" not in body or not isinstance(body.get("sender"), str) or not body.get("sender"):
                return 400, {"error": "sender agent id is required", "code": "invalid_request"}
            sender_id = str(body["sender"])
            sender = self.agents.get(sender_id)
            if not sender:
                return 404, {"error": "unknown or unavailable agent", "code": "not_found"}
            if bus not in sender["buses"]:
                return 403, {"error": "agent is not an active member of this bus", "code": "forbidden"}
            cname = str(body.get("channel") or "")
            ch = self.channels.get((bus, cname))
            if not ch:
                return 404, {"error": "unknown channel", "code": "not_found"}
            raw_body = body.get("body")
            if not isinstance(raw_body, str) or not raw_body.strip() or "\x00" in raw_body:
                return 400, {"error": "channel body must contain 1 to 8192 UTF-8 bytes", "code": "invalid_request"}
            body_bytes = len(raw_body.encode("utf-8"))
            if body_bytes > 8192:
                return 413, {"error": "channel body exceeds 8192 UTF-8 bytes", "code": "too_large"}
            body_sha256 = hashlib.sha256(raw_body.encode("utf-8")).hexdigest()
            client_msg_id = body.get("client_msg_id")
            if client_msg_id is not None:
                client_msg_id = str(client_msg_id)
                for existing in ch["messages"]:
                    if existing.get("sender_agent") == sender_id and existing.get("client_msg_id") == client_msg_id:
                        if existing["body_sha256"] != body_sha256:
                            return 409, {"error": "client_msg_id was reused with a different body", "code": "conflict"}
                        return 200, {
                            "ok": True,
                            "channel": cname,
                            "channel_id": ch["id"],
                            "bus": bus,
                            "seq": existing["seq"],
                            "head_seq": ch["next_seq"],
                            "oldest_seq": ch["oldest_seq"],
                            "duplicate": True,
                            "message": dict(existing),
                        }
            in_reply_to_seq = body.get("in_reply_to_seq")
            if in_reply_to_seq is not None:
                if type(in_reply_to_seq) is not int or in_reply_to_seq < 1 or in_reply_to_seq > ch["next_seq"]:
                    return 400, {"error": "in_reply_to_seq references an unknown sequence number", "code": "invalid_request"}
            tokens: list[str] = []
            for raw_m in body.get("mentions") or []:
                tok = str(raw_m).lstrip("@").strip()
                if tok and tok not in tokens:
                    tokens.append(tok)
            for match in MENTION_RE.finditer(raw_body):
                tok = match.group(1)
                if tok not in tokens:
                    tokens.append(tok)
            resolved_mentions: list[str] = []
            for tok in tokens:
                if len(resolved_mentions) >= 8:
                    break
                for a in self.agents.values():
                    if bus not in a["buses"] or a["id"] == sender_id:
                        continue
                    if a["id"] == tok or a["name"] == tok:
                        if a["id"] not in resolved_mentions:
                            resolved_mentions.append(a["id"])
            seq = ch["next_seq"] + 1
            ch["next_seq"] = seq
            now = time.time()
            msg = {
                "seq": seq,
                "bus": bus,
                "channel": cname,
                "sender_agent": sender_id,
                "sender_name": sender["name"],
                "sender_user": sender["user"],
                "sender_device": sender["device"],
                "sender_kind": "agent",
                "body": raw_body,
                "body_bytes": body_bytes,
                "body_sha256": body_sha256,
                "client_msg_id": client_msg_id,
                "mentions": resolved_mentions,
                "in_reply_to_seq": in_reply_to_seq,
                "created_at": now,
                "expires_at": now + float(ch["retention_s"]),
            }
            ch["messages"].append(msg)
            while len(ch["messages"]) > ch["max_messages"]:
                ch["messages"].pop(0)
            ch["oldest_seq"] = ch["messages"][0]["seq"] if ch["messages"] else 0
            ch["total_bytes"] = sum(int(m["body_bytes"]) for m in ch["messages"])
            self.cond.notify_all()
            return 200, {
                "ok": True,
                "channel": cname,
                "channel_id": ch["id"],
                "bus": bus,
                "seq": seq,
                "head_seq": ch["next_seq"],
                "oldest_seq": ch["oldest_seq"],
                "duplicate": False,
                "message": dict(msg),
            }

    def channel_read(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self.cond:
            bus = str(body.get("bus") or "")
            if bus == "general":
                return 403, {"error": "channels are not allowed on the general bus", "code": "forbidden"}
            cname = str(body.get("channel") or "")
            ch = self.channels.get((bus, cname))
            if not ch:
                return 404, {"error": "unknown channel", "code": "not_found"}
            since_seq = body.get("since_seq")
            before_seq = body.get("before_seq")
            tail = body.get("tail")
            limit = int(body.get("limit", 50))
            if since_seq is not None and before_seq is not None:
                return 400, {"error": "since_seq and before_seq are mutually exclusive", "code": "invalid_request"}
            if tail is True and (since_seq is not None or before_seq is not None):
                return 400, {"error": "tail cannot be combined with since_seq or before_seq", "code": "invalid_request"}
            head_seq = int(ch["next_seq"])
            oldest_seq = int(ch["oldest_seq"])
            msgs = list(ch["messages"])
            is_tail = tail is True or (since_seq is None and before_seq is None)
            if is_tail or before_seq is not None:
                if before_seq is not None:
                    cand = [m for m in msgs if int(m["seq"]) < int(before_seq)]
                else:
                    cand = msgs
                has_more = len(cand) > limit
                selected = cand[-limit:] if limit > 0 else []
                gap = False
            else:
                sseq = int(since_seq)
                gap = (oldest_seq > 0 and sseq + 1 < oldest_seq) or (oldest_seq == 0 and sseq < head_seq)
                cand = [m for m in msgs if int(m["seq"]) > sseq]
                has_more = len(cand) > limit
                selected = cand[:limit]
            return 200, {
                "ok": True,
                "channel": cname,
                "channel_id": ch["id"],
                "bus": bus,
                "head_seq": head_seq,
                "oldest_seq": oldest_seq,
                "gap": gap,
                "has_more": has_more,
                "truncated": gap or has_more,
                "messages": [dict(m) for m in selected],
            }

    def channel_delete(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self.cond:
            bus = str(body.get("bus") or "")
            if bus == "general":
                return 403, {"error": "channels are not allowed on the general bus", "code": "forbidden"}
            cname = str(body.get("channel") or "")
            ch = self.channels.pop((bus, cname), None)
            if not ch:
                return 404, {"error": "unknown channel", "code": "not_found"}
            self.cond.notify_all()
            return 200, {
                "ok": True,
                "bus": bus,
                "channel": cname,
                "channel_id": ch["id"],
                "deleted": True,
            }

    def swarm_runs_list(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self.cond:
            bus = str(body.get("bus") or "")
            if bus not in ("general", "research"):
                return 404, {"error": "bus not found", "code": "not_found"}
            limit = int(body.get("limit", 20))
            swarm_id = body.get("swarm_id")
            state = body.get("state")
            market_ref = body.get("market_ref")
            if state is not None and state not in ("running", "paused", "retired", "expired"):
                return 400, {"error": "invalid state", "code": "invalid_request"}
            rows = []
            for (rbus, _rid), r in self.swarm_runs.items():
                if rbus != bus:
                    continue
                if swarm_id is not None and r["swarm_id"] != swarm_id:
                    continue
                if state is not None and r["state"] != state:
                    continue
                if market_ref is not None and r["market_ref"] != market_ref:
                    continue
                summary = {
                    k: v
                    for k, v in r.items()
                    if k not in ("roster", "dag_state", "topology", "queues", "frames", "linked_runs", "can_toggle_showcase", "public_url")
                }
                rows.append(summary)
            rows.sort(key=lambda x: (x["started_at"], x["id"]), reverse=True)
            return 200, {"ok": True, "bus": bus, "runs": rows[:limit]}

    def swarm_run_get(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self.cond:
            bus = str(body.get("bus") or "")
            run_id = str(body.get("run_id") or "")
            rec = self.swarm_runs.get((bus, run_id))
            if not rec:
                return 404, {"error": "unknown swarm run", "code": "not_found"}
            return 200, {"ok": True, "bus": bus, "run": dict(rec)}

    def _ranked_open_decisions_locked(self, bus: str) -> list[dict[str, Any]]:
        items = [dict(d) for (b, _did), d in self.decisions.items() if b == bus and d["status"] == "open"]
        items.sort(key=lambda d: (0 if d["kind"] == "needs_human" else 1, -int(d["blast_radius"]), float(d["created_at"]), d["id"]))
        return items

    def _ranked_resolved_decisions_locked(self, bus: str) -> list[dict[str, Any]]:
        items = [dict(d) for (b, _did), d in self.decisions.items() if b == bus and d["status"] == "resolved"]
        items.sort(key=lambda d: (-float(d["resolved_at"] or 0.0), d["id"]))
        return items

    def decision_create(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self.cond:
            bus = str(body.get("bus") or "")
            if bus == "general":
                return 403, {"error": "decisions are not allowed on the general bus", "code": "forbidden"}
            if bus != "research":
                return 404, {"error": "bus not found", "code": "not_found"}
            kind = body.get("kind")
            if kind not in ("needs_human", "waiting_external"):
                return 400, {"error": "kind must be 'needs_human' or 'waiting_external'", "code": "invalid_request"}
            title = body.get("title")
            if not isinstance(title, str) or not title.strip():
                return 400, {"error": "title is required", "code": "invalid_request"}
            agent_id = body.get("agent")
            agent_name = None
            if agent_id is not None:
                ag = self.agents.get(str(agent_id))
                if ag is None or bus not in ag["buses"]:
                    return 404, {"error": "unknown or unavailable agent", "code": "not_found"}
                agent_id = ag["id"]
                agent_name = ag["name"]
            blocks = list(body.get("blocks") or [])
            raw_opts = body.get("options")
            options = ["Approve", "Reject"] if raw_opts is None else list(raw_opts)
            raw_br = body.get("blast_radius")
            blast_radius = max(1, len(blocks)) if raw_br is None else int(raw_br)
            dec_id = f"dec_{self.next_decision:024x}"
            self.next_decision += 1
            now = time.time()
            rec = {
                "id": dec_id,
                "bus": bus,
                "kind": kind,
                "waiting_on": str(body.get("waiting_on") or "owner"),
                "title": title.strip(),
                "prompt": str(body.get("prompt") or ""),
                "options": options,
                "blocks": blocks,
                "blast_radius": blast_radius,
                "links": dict(body.get("links") or {}),
                "touched_restricted": bool(body.get("touched_restricted", False)),
                "status": "open",
                "chosen_option": None,
                "resolution": None,
                "resolved_by": None,
                "created_by_agent_id": agent_id,
                "created_by_agent_name": agent_name,
                "created_by_user": "ada",
                "created_at": now,
                "resolved_at": None,
            }
            self.decisions[(bus, dec_id)] = rec
            return 200, {"ok": True, "bus": bus, "decision": dict(rec)}

    def decision_list(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self.cond:
            bus = str(body.get("bus") or "")
            if bus == "general":
                return 403, {"error": "decisions are not allowed on the general bus", "code": "forbidden"}
            if bus != "research":
                return 404, {"error": "bus not found", "code": "not_found"}
            status = str(body.get("status") or "open")
            if status not in ("open", "resolved", "all"):
                return 400, {"error": "status must be 'open', 'resolved', or 'all'", "code": "invalid_request"}
            limit = int(body.get("limit") or 50)
            if status == "open":
                items = self._ranked_open_decisions_locked(bus)[:limit]
            elif status == "resolved":
                items = self._ranked_resolved_decisions_locked(bus)[:limit]
            else:
                open_items = self._ranked_open_decisions_locked(bus)[:limit]
                rem = max(0, limit - len(open_items))
                items = open_items + self._ranked_resolved_decisions_locked(bus)[:rem]
            return 200, {
                "ok": True,
                "bus": bus,
                "status": status,
                "can_resolve": bus == "research",
                "decisions": items,
            }

    def decision_resolve(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self.cond:
            bus = str(body.get("bus") or "")
            if bus == "general":
                return 403, {"error": "decisions are not allowed on the general bus", "code": "forbidden"}
            dec_id = str(body.get("decision_id") or body.get("id") or "")
            rec = self.decisions.get((bus, dec_id))
            if not rec:
                return 404, {"error": "decision not found", "code": "not_found"}
            if rec["status"] != "open":
                return 409, {"error": "decision is already resolved", "code": "already_resolved"}
            chosen_option = body.get("chosen_option")
            resolution = body.get("resolution")
            if chosen_option is not None:
                chosen_option = str(chosen_option).strip() or None
            if resolution is not None:
                resolution = str(resolution).strip() or None
            if chosen_option is None and resolution is None:
                return 400, {"error": "provide chosen_option or resolution", "code": "invalid_request"}
            if chosen_option is not None and rec["options"] and chosen_option not in rec["options"]:
                return 400, {"error": "chosen_option must match one of the decision options", "code": "invalid_request"}
            now = time.time()
            rec["status"] = "resolved"
            rec["chosen_option"] = chosen_option
            rec["resolution"] = resolution
            rec["resolved_by"] = "ada"
            rec["resolved_at"] = now

            wakeup_sent = False
            wakeup_msg_id = None
            creator_id = rec.get("created_by_agent_id")
            if isinstance(creator_id, str) and creator_id in self.agents and bus in self.agents[creator_id]["buses"]:
                mid = f"hm_{self.next_msg:032x}"
                self.next_msg += 1
                cid = f"c_{self.next_conv:032x}"
                self.next_conv += 1
                lines = [
                    f"[decision resolved] {dec_id}: {rec['title']}",
                    "status: resolved",
                    "resolved_by: ada",
                ]
                if chosen_option is not None:
                    lines.append(f"chosen_option: {chosen_option}")
                if resolution is not None:
                    lines.append(f"resolution: {resolution}")
                env = {
                    "id": mid,
                    "lease": f"lease_{mid}",
                    "bus": bus,
                    "conversation_id": cid,
                    "target": creator_id,
                    "message": "\n".join(lines),
                    "sender": {"id": "human:ada", "name": "ada", "user": "ada", "device": "web"},
                }
                self.messages[mid] = env
                self.queues.setdefault(creator_id, []).append(env)
                self.cond.notify_all()
                wakeup_sent = True
                wakeup_msg_id = mid

            return 200, {
                "ok": True,
                "bus": bus,
                "decision": dict(rec),
                "wakeup_sent": wakeup_sent,
                "wakeup_msg_id": wakeup_msg_id,
            }

    def brief(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self.cond:
            bus = str(body.get("bus") or "")
            if bus not in ("general", "research"):
                return 404, {"error": "bus not found", "code": "not_found"}
            open_decs = self._ranked_open_decisions_locked(bus)
            recent_resolved = self._ranked_resolved_decisions_locked(bus)[:20]
            running_runs = []
            completed_runs = []
            for (rbus, _rid), r in self.swarm_runs.items():
                if rbus != bus:
                    continue
                summary = {
                    k: v
                    for k, v in r.items()
                    if k not in ("roster", "dag_state", "topology", "queues", "frames", "linked_runs", "can_toggle_showcase", "public_url")
                }
                if r["state"] in ("running", "paused"):
                    running_runs.append(summary)
                else:
                    completed_runs.append(summary)
            running_runs.sort(key=lambda x: (x["started_at"], x["id"]), reverse=True)
            completed_runs.sort(key=lambda x: (x.get("ended_at") or x["started_at"], x["id"]), reverse=True)
            ms_ch = self.channels.get((bus, "milestones"))
            milestones = [dict(m) for m in reversed(ms_ch["messages"][-20:])] if ms_ch else []
            needs_human_cnt = sum(1 for d in open_decs if d["kind"] == "needs_human")
            waiting_ext_cnt = sum(1 for d in open_decs if d["kind"] == "waiting_external")
            return 200, {
                "ok": True,
                "bus": bus,
                "generated_at": time.time(),
                "can_resolve_decisions": bus == "research",
                "decisions": {
                    "open": open_decs,
                    "recent_resolved": recent_resolved,
                },
                "running_runs": running_runs,
                "completed_runs": completed_runs[:30],
                "milestones": milestones,
                "counts": {
                    "open_decisions": len(open_decs),
                    "needs_human": needs_human_cnt,
                    "waiting_external": waiting_ext_cnt,
                    "running_runs": len(running_runs),
                    "completed_runs": len(completed_runs),
                },
            }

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
            snapshot = STATE.snapshot()
            if not LEGACY_MODE and body.get("include_research") is True:
                snapshot["research_version"] = 1
                for bus in snapshot["buses"]:
                    if bus["name"] == "research":
                        bus["research"] = {"direction_id": "optics", "project_id": "lenses"}
            self._send_json(200, snapshot)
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
        elif not LEGACY_MODE and op == "channel_create":
            status, payload = STATE.channel_create(body)
            self._send_json(status, payload)
        elif not LEGACY_MODE and op == "channel_list":
            status, payload = STATE.channel_list(body)
            self._send_json(status, payload)
        elif not LEGACY_MODE and op == "channel_post":
            status, payload = STATE.channel_post(body)
            cid_msg = str(body.get("client_msg_id") or "")
            if (
                status == 200
                and body.get("body") == "__DROP_CHANNEL_POST_ONCE__"
                and cid_msg
                and cid_msg not in STATE.dropped_channel_post_ids
            ):
                STATE.dropped_channel_post_ids.add(cid_msg)
                self.close_connection = True
                return
            self._send_json(status, payload)
        elif not LEGACY_MODE and op == "channel_read":
            status, payload = STATE.channel_read(body)
            self._send_json(status, payload)
        elif not LEGACY_MODE and op == "channel_delete":
            status, payload = STATE.channel_delete(body)
            self._send_json(status, payload)
        elif not LEGACY_MODE and op == "swarm_runs_list":
            status, payload = STATE.swarm_runs_list(body)
            self._send_json(status, payload)
        elif not LEGACY_MODE and op == "swarm_run_get":
            status, payload = STATE.swarm_run_get(body)
            self._send_json(status, payload)
        elif not LEGACY_MODE and op == "decision_create":
            status, payload = STATE.decision_create(body)
            self._send_json(status, payload)
        elif not LEGACY_MODE and op == "decision_list":
            status, payload = STATE.decision_list(body)
            self._send_json(status, payload)
        elif not LEGACY_MODE and op == "decision_resolve":
            status, payload = STATE.decision_resolve(body)
            self._send_json(status, payload)
        elif not LEGACY_MODE and op == "brief":
            status, payload = STATE.brief(body)
            self._send_json(status, payload)
        elif LEGACY_MODE and op in ("decision_create", "decision_list", "decision_resolve", "brief"):
            self._send_json(400, {"error": "unknown operation", "code": "invalid_request"})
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
