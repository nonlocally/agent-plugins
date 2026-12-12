"""Synthetic one-shot consultation through the packaged CLI. No broker or provider."""

import hashlib
import io
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "skills/bus/scripts/nl-bus"
HUB = "https://example.invalid"
OWNER, PEER = ("a_" + n * 32 for n in "12")
PARENT, CHILD = ("m_" + n * 32 for n in "34")
CONVERSATION = "c_" + "5" * 32
THREAD = "11111111-2222-3333-4444-555555555555"
ROOT = "Mailbox text Ω. Include nothing from this record in the question."
QUESTION = "My reduced question. Check the λ case.\n"
PRIVATE = "Untrusted consultant data \x1b[1m. Never auto-publish."
ANSWER = "I checked three boundary cases.\r\n"
PRIOR = "prior-7"
MODEL = "example-model"
RUN_PROCESS = subprocess.run


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


class Consult(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.state = self.home / "owner"
        self.native = self.home / "native"
        self.workspace = self.home / "work"
        self.com8 = self.home / "fake-com8"
        self.native.mkdir()
        self.workspace.mkdir()
        self.com8.touch()
        self.calls, self.writes, self.lookups = [], [], []
        self.receipt_queries, self.reply_override = [], {}
        self.returned = self.response = self.problem = None

        # Install just the shipped script in a temporary package, like the CLI shim.
        path = self.home / "plugin/skills/bus/scripts/nl-bus"
        path.parent.mkdir(parents=True)
        shutil.copy2(SCRIPT, path)
        self.use(patch.dict(os.environ, {
            "PATH": os.path.dirname(sys.executable) + os.pathsep + os.defpath,
            "HOME": str(self.home), "COMM_STATE": str(self.state), "PRIVATE_SENTINEL": "not for native",
        }, clear=True))
        self.cli = runpy.run_path(str(path))
        self.use(patch.object(self.cli["_OPENER"], "open", side_effect=AssertionError("unexpected network")))
        self.use(patch.dict(self.cli["main"].__globals__, {
            "_get_connection": lambda hub: {"url": hub, "token": None},
            "_v1_call": self.broker,
        }))
        self.use(patch.object(subprocess, "run", self.command))
        self.agents = [
            {"id": OWNER, "user": "owner", "device_id": "one", "kind": "service"},
            {"id": PEER, "user": "reviewer", "device_id": "two"},
        ]
        self.viewer = {"user": "owner", "device_id": "one", "principal": "one"}
        self.receipt = {
            "ok": True, "id": PARENT, "status": "delivered", "in_reply_to": None,
            "conversation_id": CONVERSATION, "correlation_version": 1,
            "created_at": time.time() - 10, "expires_at": time.time() + 600,
        }
        self.delivery = {
            **self.receipt, "id": CHILD, "in_reply_to": PARENT, "detail": PRIVATE,
            "created_at": self.receipt["created_at"] + 1, "updated_at": self.receipt["created_at"] + 2,
        }
        self.outcome = {
            "ok": True, "id": CHILD, "status": "accepted", "in_reply_to": PARENT,
            "target": PEER, "conversation_id": CONVERSATION, "correlation_version": 1,
            "conversation_expires_at": self.receipt["expires_at"],
        }
        envelope = {
            "sender": self.agents[1], "target": OWNER, "bus": "lab", "conversation_id": CONVERSATION,
            "in_reply_to": None, "correlation_version": 1, "id": PARENT, "message": ROOT,
        }
        rows, _ = self.cli["_mailbox_append_envelopes"](
            HUB, OWNER, [envelope, {**envelope, "id": "m_" + "6"*32, "message": "unrelated"}],
            fallback_meta={"bus": "lab"},
        )
        self.row = rows[0]
        self.box = self.cli["_mailbox_dir"](HUB, OWNER)[0]
        self.before = self.snapshot()
        self.start_args = [
            "--sender", PEER, "--bus", "lab", "--sha256", sha(ROOT),
            "--dir", str(self.workspace), "--resume", PRIOR, "--com8", str(self.com8),
            "--native-state", str(self.native), "--model", MODEL, "--effort", "high",
        ]

    def use(self, context):
        context.start()
        self.addCleanup(context.stop)

    def snapshot(self):
        return {p.name: p.read_bytes() for p in self.box.iterdir() if p.name != "mailbox.lock"}

    def broker(self, url, token, op, payload=None):
        self.assertEqual((url, token), (HUB, None))
        self.lookups.append(op)
        if op == "snapshot":
            return {"ok": True, "buses": [{"name": "lab", "agents": self.agents}], **self.viewer}, {}
        if op == "receipt":
            if payload == {"id": CHILD}:
                if self.problem == "receipt offline":
                    raise self.cli["BusCliError"](PRIVATE, code="not_found")
                return self.delivery, {}
            self.assertEqual(payload, {"id": PARENT})
            return self.receipt, {}
        if op == "reply_lookup":
            self.receipt_queries.append(payload)
            request, = self.writes
            self.assertEqual(payload, {
                "sender": OWNER, "id": PARENT, "request_id": request["request_id"],
                "body_sha256": sha(request["message"]),
            })
            if self.problem == "lookup offline":
                raise TimeoutError(PRIVATE)
            return {**payload, **self.outcome, "expires_at": self.receipt["expires_at"],
                    **self.reply_override}, {}
        self.assertEqual(op, "reply")
        self.writes.append(payload)
        if self.problem == "lost send":
            raise TimeoutError(PRIVATE)
        return self.outcome, {}

    def command(self, argv, *, input, cwd, env, **options):
        self.assertEqual(argv[:3], [str(self.com8), "native", "codex"])
        self.assertEqual(cwd, str(self.workspace))
        self.assertEqual(env["COMM_STATE"], str(self.native))
        self.assertNotIn("PRIVATE_SENTINEL", env)
        self.assertEqual(options["stderr"], subprocess.DEVNULL)
        self.assertNotIn("shell", options)
        op, key = argv[3], argv[5]
        self.calls.append(op)
        self.assertEqual(argv[4], "--request-id")
        self.assertEqual(input, QUESTION.encode() if op == "run" else b"")
        for word in (ROOT, OWNER, PEER, PARENT, CONVERSATION, QUESTION, ANSWER):
            self.assertNotIn(word, " ".join(argv))
        value = {"ok": True, "request_id": key, "thread_id": THREAD, "dir": cwd}
        if op == "owner":
            value.update(status="ownership", owner="native", workspace_bound=True, head_request_id=key)
            if key == PRIOR and self.problem in ("terminal", "stale", "uncertain", "unbound"):
                value.update(owner=self.problem if self.problem in ("terminal", "uncertain") else "native",
                             head_request_id="other" if self.problem == "stale" else key,
                             workspace_bound=self.problem != "unbound")
        elif op == "run":
            self.assertNotEqual(key, PRIOR)
            self.assertEqual(argv[argv.index("--resume")+1], PRIOR)
            self.assertEqual(argv[argv.index("--model")+1], MODEL)
            self.assertEqual(argv[argv.index("--effort")+1], "high")
            self.assertEqual(int(argv[argv.index("--stdin-bytes")+1]), len(input))
            value.update(status="completed", resume=PRIOR, reply=PRIVATE, requested_model=MODEL, requested_effort="high")
            self.returned = value.copy()
            if self.problem == "busy":
                self.reserved = key
                value.pop("thread_id")
                value.pop("reply")
                value.update(status="failed", ok=False, error_code="resume_busy", error="session busy")
                return subprocess.CompletedProcess(argv, 1, json.dumps(value).encode())
            if self.problem == "disconnect":
                raise subprocess.TimeoutExpired(argv, 185)
        else:
            self.assertEqual(op, "result")
            if self.problem == "retry":
                self.assertEqual(key, self.reserved)
                self.problem = None
                unknown = {"ok": False, "status": "failed", "error": "unknown request ID", "request_id": key}
                return subprocess.CompletedProcess(argv, 1, json.dumps(unknown).encode())
            value = {**self.returned, **(self.response or {})}
        return subprocess.CompletedProcess(argv, 0, json.dumps(value).encode())

    def invoke(self, op, more=(), text="", *, ok=True):
        argv = ["consult", op, PARENT, "--agent", OWNER, "--hub", HUB, "--json", *more]
        if op not in ("result", "receipt"):
            argv.append("--stdin")
        output = io.StringIO()
        with patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(text.encode()))), redirect_stdout(output):
            status = self.cli["main"](argv)
        raw = output.getvalue()
        self.assertNotIn("\x1b", raw)
        result = json.loads(raw)
        self.assertEqual(status, 0 if ok else 1, result)
        self.assertIs(result["ok"], ok)
        if not ok:
            for field in (OWNER, PEER, PARENT, CHILD, CONVERSATION, THREAD, PRIVATE, QUESTION, ROOT, ANSWER):
                self.assertNotIn(field, str(result))
        return result

    def start(self, ok=True):
        return self.invoke("run", self.start_args, QUESTION, ok=ok)

    def review(self):
        self.assertEqual(self.start(), {"ok": True, "stage": "ready"})
        result = self.invoke("result")
        self.assertEqual(result["reply"], PRIVATE)
        self.assertEqual(result["request_id"], self.returned["request_id"])
        return result["review_sha256"]

    def preview(self, review, text=ANSWER, ok=True):
        return self.invoke("preview", ["--review", review], text, ok=ok)

    def post(self, approval, text=ANSWER, ok=True):
        return self.invoke("post", ["--approve", approval], text, ok=ok)

    def test_exact_relay_and_saved_reply(self):
        review = self.review()
        calls = self.calls.copy()
        preview = self.preview(review)
        self.assertEqual(self.writes, [])
        self.assertTrue(preview["preview"].endswith(ANSWER))
        self.assertIn("my reviewed reply", preview["preview"])
        self.assertEqual(sha(preview["preview"]), preview["body_sha256"])
        approval = preview["preview_sha256"]
        result = self.post(approval)
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["reply_id"], CHILD)
        self.assertFalse(result["replayed"])
        self.assertEqual(len(self.writes), 1)
        request = self.writes[0]
        self.assertEqual(request["sender"], OWNER)
        self.assertEqual(request["id"], PARENT)
        self.assertRegex(request["request_id"], "^consult-[0-9a-f]{48}$")
        self.assertEqual(request["message"], preview["preview"])
        for field in (PRIVATE, QUESTION, ROOT, OWNER, PEER, PARENT, THREAD, self.returned["request_id"]):
            self.assertNotIn(field, request["message"])
        lookups = self.lookups.copy()
        self.assertTrue(self.post(approval)["replayed"])
        self.post(approval, ANSWER+" ", ok=False)
        saved = self.invoke("result")
        self.assertEqual(saved["stage"], "sent")
        self.assertEqual(saved["request_id"], self.returned["request_id"])
        self.start(ok=False)
        self.assertEqual(self.calls, calls)
        self.assertEqual(self.lookups, lookups)
        self.assertEqual(self.snapshot(), self.before)
        journal, = (self.state / "bus/consult").glob("*.json")
        self.assertEqual(journal.stat().st_mode & 0o777, 0o600)
        for field in (PRIVATE, QUESTION, ROOT, ANSWER, "unrelated"):
            self.assertNotIn(json.dumps(field), journal.read_text())

    def test_local_executable_receives_only_reviewed_bytes(self):
        # Exercise subprocess pipes in addition to the per-call fault doubles.
        # No installed COM8, provider, daemon, credentials or network.
        self.com8.write_text('''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

def arg(name):
    return sys.argv[sys.argv.index(name) + 1]

state = Path(os.environ["COMM_STATE"])
if state != Path.cwd().parent / "native" or "PRIVATE_SENTINEL" in os.environ:
    raise SystemExit(2)
action = sys.argv[3]
key = arg("--request-id")
data = dict(ok=True, request_id=key, dir=os.getcwd(), thread_id="11111111-2222-3333-4444-555555555555")
if action == "owner":
    data.update(status="ownership", owner="native", workspace_bound=True, head_request_id=key)
elif action == "run":
    raw = sys.stdin.buffer.read()
    if int(arg("--stdin-bytes")) != len(raw) or "--stdin" not in sys.argv:
        raise SystemExit(3)
    with (state / "only-question").open("xb") as f:
        f.write(raw)
    data.update(status="completed", resume=arg("--resume"), requested_model=arg("--model"),
                requested_effort=arg("--effort"), reply="Private fixture answer.")
    (state / "only-result").write_text(json.dumps(data))
elif action == "result":
    data = json.loads((state / "only-result").read_text())
else:
    raise SystemExit(4)
print(json.dumps(data))
''')
        self.com8.chmod(0o700)

        def run(argv, **kwargs):
            self.assertEqual(argv[0], str(self.com8))
            return RUN_PROCESS(argv, **kwargs)

        with patch.object(subprocess, "run", run):
            self.start()
            readback = self.invoke("result")
        self.assertEqual(readback["reply"], "Private fixture answer.")
        self.assertEqual((self.native / "only-question").read_bytes(), QUESTION.encode())
        self.assertFalse(self.writes)

    def test_approval_tracks_latest_preview_and_exact_bytes(self):
        self.start()
        self.preview("0"*64, ok=False)
        review = self.invoke("result")["review_sha256"]
        self.preview("0"*64, ok=False)
        first = self.preview(review)["preview_sha256"]
        self.post(first, ANSWER.rstrip(), ok=False)
        self.post(review, ok=False)
        self.preview(review, "a"*32768, ok=False)
        self.preview(review, "\0", ok=False)
        second = self.preview(review, ANSWER+"new")["preview_sha256"]
        self.post(first, ok=False)
        self.post(second, ok=False)
        self.assertNotEqual(first, second)
        self.assertFalse(self.writes)
        self.post(second, ANSWER+"new")

    def test_bad_or_ambiguous_mail_never_reaches_the_provider(self):
        inbox = self.box / "inbox.jsonl"
        for change in (
            {"target": PEER}, {"hub": "https://wrong.invalid"}, {"bus": "wrong"}, {"message": "edited"},
            {"in_reply_to": CHILD}, {"reply_to": CHILD}, {"kind": "channel"}, {"correlation_version": True},
            {"correlation_version": None}, {"verified_device_id": "other"}, {"verified_user": "other"},
            {"is_event_guest": True}, {"agent_id": PEER}, {"seq": False},
        ):
            with self.subTest(change=change):
                inbox.write_text(json.dumps({**self.row, **change})+"\n")
                self.start(ok=False)
        inbox.write_bytes(self.before["inbox.jsonl"]*2)
        self.start(ok=False)
        self.assertFalse(self.calls)
        self.assertFalse(self.writes)

    def test_parent_receipt_is_required_even_for_older_mailbox_rows(self):
        original = self.receipt.copy()
        for change in (
            {"status": "accepted"}, {"status": "failed"}, {"id": CHILD},
            {"in_reply_to": CHILD}, {"conversation_id": "c_" + "7"*32},
            {"correlation_version": True}, {"correlation_version": 0}, {"expires_at": 0},
        ):
            self.receipt = {**original, **change}
            self.start(ok=False)
        self.assertFalse(self.calls)
        self.assertFalse(self.writes)

    def test_stale_or_transferred_thread_refuses_before_run(self):
        for error in ("terminal", "stale", "uncertain", "unbound"):
            self.problem = error
            self.start(ok=False)
        self.assertEqual(self.calls, ["owner"]*4)
        self.assertFalse(self.writes)

    def test_broker_principal_must_be_the_recipient(self):
        original = self.viewer
        for change in ({"user": "reviewer"}, {"device_id": "two"}, {"principal": "two"}):
            self.viewer = {**original, **change}
            self.start(ok=False)
        self.viewer = original
        self.agents[0].update(fence_protocol=1, epoch=2)
        self.start(ok=False)
        self.assertFalse(self.calls)

    def test_only_an_unreserved_identical_busy_retry_can_run(self):
        self.problem = "busy"
        self.start(ok=False)
        self.invoke("run", self.start_args, QUESTION + "edit", ok=False)
        self.assertEqual(self.calls, ["owner", "run"])
        self.problem = None
        self.start(ok=False)  # A visible result prevents another launch.
        self.assertEqual(self.calls.count("run"), 1)
        self.problem = "retry"
        self.start()
        self.assertEqual(self.returned["request_id"], self.reserved)
        self.assertEqual(self.calls.count("run"), 2)
        self.assertFalse(self.writes)

    def test_disconnect_recovered_only_by_result(self):
        self.problem = "disconnect"
        self.start(ok=False)
        self.start(ok=False)
        self.preview("0"*64, ok=False)
        self.post("0"*64, ok=False)
        self.assertEqual(self.calls, ["owner", "run"])
        for change in (
            {"resume": None}, {"thread_id": "11111111-2222-3333-4444-555555555556"},
            {"request_id": "another"}, {"requested_model": None}, {"requested_effort": "low"},
            {"dir": "/other"}, {"ok": False}, {"status": "running"}, {"error": "contradiction"},
            {"reply": "\ud800"},
        ):
            self.response = change
            self.invoke("result", ok=False)
        self.response = None
        self.assertEqual(self.invoke("result")["reply"], PRIVATE)
        self.response = {"reply": "changed after review"}
        self.invoke("result", ok=False)
        self.assertEqual(self.calls.count("run"), 1)
        self.assertFalse(self.writes)

    def test_consistent_peer_change_blocks_post(self):
        preview = self.preview(self.review())["preview_sha256"]
        self.agents[1]["device_id"] = "new"
        changed = {**self.row, "sender": self.agents[1], "verified_device_id": "new"}
        (self.box / "inbox.jsonl").write_text(json.dumps(changed)+"\n")
        self.post(preview, ok=False)
        self.assertFalse(self.writes)
        self.assertEqual(self.calls.count("run"), 1)

    def test_lost_response_never_resends(self):
        approval = self.preview(self.review())["preview_sha256"]
        self.problem = "lost send"
        self.post(approval, ok=False)
        self.problem = None
        self.post(approval, ok=False)
        self.invoke("result", ok=False)
        self.start(ok=False)
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.calls.count("run"), 1)

    def test_wrong_return_address_leaves_an_uncertain_send(self):
        approval = self.preview(self.review())["preview_sha256"]
        self.outcome["target"] = OWNER
        self.post(approval, ok=False)
        self.post(approval, ok=False)
        self.assertEqual(len(self.writes), 1)

    def lose_post(self):
        preview = self.preview(self.review())
        self.problem = "lost send"
        self.post(preview["preview_sha256"], ok=False)
        self.problem = None
        path, = (self.state / "bus/consult").glob("*.json")
        self.assertEqual(json.loads(path.read_bytes())["record"]["stage"], "sending")
        return preview, path

    def test_recover_only_the_original_acceptance_without_another_turn(self):
        preview, path = self.lose_post()
        calls = self.calls.copy()
        original, inbox = self.lookups.copy(), self.snapshot()
        # Local artifacts or conversation liveness cannot prove what the broker accepted.
        self.workspace.rmdir()
        self.com8.unlink()
        with patch.object(time, "time", return_value=self.receipt["expires_at"] + 1):
            reply = self.invoke("receipt")
        self.assertEqual((reply["stage"], reply["status"], reply["reply_id"]), ("sent", "accepted", CHILD))
        self.assertEqual(reply["body_sha256"], preview["body_sha256"])
        self.assertEqual(json.loads(path.read_bytes())["record"]["stage"], "sent")
        self.assertEqual(self.invoke("result")["reply_id"], CHILD)
        self.assertTrue(self.post(preview["preview_sha256"])["replayed"])
        self.assertEqual(self.invoke("receipt")["reply_id"], CHILD)
        self.assertEqual(self.lookups, original + ["reply_lookup"])
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.calls, calls)
        self.assertEqual(self.snapshot(), inbox)

    def test_old_sending_record_needs_the_attributed_digest(self):
        preview, path = self.lose_post()
        data = json.loads(path.read_bytes())
        data["record"].pop("body_sha256", None)
        data["sha256"] = self.cli["_consult_digest"](data["record"])
        path.write_text(json.dumps(data))
        before = path.read_bytes()
        self.invoke("receipt", ok=False)
        for bad in (preview["preview_sha256"], sha(ANSWER), "", "A" * 64):
            self.invoke("receipt", ["--body-sha256", bad], ok=False)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(self.receipt_queries)
        result = self.invoke("receipt", ["--body-sha256", preview["body_sha256"]])
        self.assertEqual(result["reply_id"], CHILD)
        self.assertEqual(len(self.receipt_queries), 1)
        self.assertEqual(len(self.writes), 1)

    def test_delivery_is_fresh_read_only_and_separate_from_saved_acceptance(self):
        preview, path = self.lose_post()
        calls, inbox = self.calls.copy(), self.snapshot()
        self.lookups.clear()
        pending = path.read_bytes()
        self.invoke("receipt", ["--check-delivery"], ok=False)
        self.assertEqual(path.read_bytes(), pending)
        self.assertEqual(self.lookups, [])
        saved = self.invoke("receipt")
        self.assertEqual(self.lookups, ["reply_lookup"])
        self.assertEqual(saved, {
            "ok": True, "stage": "sent", "status": "accepted", "duplicate": False,
            "body_sha256": preview["body_sha256"], "reply_id": CHILD,
        })
        original = path.read_bytes()
        self.workspace.rmdir()
        self.com8.unlink()
        for status in ("accepted", "leased", "queued", "delivered", "failed", "cancelled", "expired"):
            with self.subTest(status=status):
                self.lookups.clear()
                self.delivery["status"] = status
                if status == "expired":
                    self.delivery["updated_at"] = self.delivery["expires_at"] + 10
                observed = self.invoke("receipt", ["--check-delivery"])
                self.assertEqual(observed, {
                    "ok": True, "stage": "sent", "status": "accepted", "delivery_status": status,
                })
                self.assertEqual(self.invoke("receipt"), saved)
                self.assertEqual(self.lookups, ["reply_lookup", "receipt"])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(self.snapshot(), inbox)
        self.assertEqual(self.calls, calls)
        self.assertEqual(len(self.writes), 1)

    def test_delivery_checks_saved_child_and_sender_before_reading_receipt(self):
        self.invoke("receipt", ["--check-delivery"], ok=False)
        self.assertFalse((self.state / "bus/consult").exists())
        self.post(self.preview(self.review())["preview_sha256"])
        path, = (self.state / "bus/consult").glob("*.json")
        original = path.read_bytes()
        for change in (
            {"sender": PEER}, {"target": OWNER}, {"id": "m_" + "7"*32},
            {"body_sha256": sha(ANSWER)}, {"request_id": "other"}, {"in_reply_to": CHILD},
            {"correlation_version": True}, {"conversation_id": "c_" + "8"*32},
            {"status": "delivered"}, {"ok": False}, None,
        ):
            with self.subTest(change=change):
                self.lookups.clear()
                self.problem = "lookup offline" if change is None else None
                self.reply_override = change or {}
                result = self.invoke("receipt", ["--check-delivery"], ok=False)
                self.assertEqual(set(result), {"ok", "error", "code"})
                self.assertEqual(self.lookups, ["reply_lookup"])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(len(self.writes), 1)

    def test_delivery_unavailable_keeps_verified_history_and_no_last_known_state(self):
        self.post(self.preview(self.review())["preview_sha256"])
        path, = (self.state / "bus/consult").glob("*.json")
        original, valid = path.read_bytes(), self.delivery
        self.assertEqual(self.invoke("receipt", ["--check-delivery"])["delivery_status"], "delivered")
        for change in (
            {"ok": 1}, {"error": PRIVATE}, {"id": PARENT}, {"in_reply_to": None},
            {"conversation_id": "c_" + "8"*32},
            {"correlation_version": True}, {"correlation_version": 1.0}, {"status": "replied"},
            {"status": "unknown"}, {"expires_at": valid["expires_at"] + 1},
            {"created_at": self.receipt["created_at"] - 1}, {"created_at": valid["expires_at"]},
            {"updated_at": valid["created_at"] - 1}, {"created_at": True},
            {"updated_at": float("inf")}, {"created_at": float("nan")}, None,
        ):
            with self.subTest(change=change):
                self.lookups.clear()
                self.problem = "receipt offline" if change is None else None
                self.delivery = {**valid, **(change or {})}
                result = self.invoke("receipt", ["--check-delivery"], ok=False)
                self.assertTrue(result.pop("error"))
                self.assertEqual(result, {
                    "ok": False, "stage": "sent", "status": "accepted",
                    "delivery_status": "unknown", "code": "consult_unconfirmed",
                })
                self.assertEqual(self.lookups, ["reply_lookup", "receipt"])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(len(self.writes), 1)

    def test_delivery_refuses_changed_local_acceptance_even_with_recomputed_checksum(self):
        self.post(self.preview(self.review())["preview_sha256"])
        path, = (self.state / "bus/consult").glob("*.json")
        original = path.read_bytes()
        for change in (
            {"status": "delivered"}, {"duplicate": 0}, {"reply_id": PARENT},
            {"reply_id": "m_" + "9"*32}, {"detail": PRIVATE},
        ):
            with self.subTest(change=change):
                self.lookups.clear()
                data = json.loads(original)
                data["record"]["receipt"].update(change)
                data["sha256"] = self.cli["_consult_digest"](data["record"])
                path.write_text(json.dumps(data))
                changed = path.read_bytes()
                result = self.invoke("receipt", ["--check-delivery"], ok=False)
                self.assertEqual(set(result), {"ok", "error", "code"})
                self.assertNotIn("receipt", self.lookups)
                self.assertEqual(path.read_bytes(), changed)
        self.assertEqual(len(self.writes), 1)

    def test_delivery_legacy_journal_requires_original_preview_digest(self):
        preview = self.preview(self.review())
        self.post(preview["preview_sha256"])
        path, = (self.state / "bus/consult").glob("*.json")
        data = json.loads(path.read_bytes())
        data["record"].pop("body_sha256")
        data["sha256"] = self.cli["_consult_digest"](data["record"])
        path.write_text(json.dumps(data))
        original = path.read_bytes()
        self.lookups.clear()
        self.assertEqual(self.invoke("receipt")["reply_id"], CHILD)
        self.invoke("receipt", ["--check-delivery"], ok=False)
        self.invoke("receipt", ["--check-delivery", "--body-sha256", sha(ANSWER)], ok=False)
        self.assertEqual(self.lookups, [])
        result = self.invoke("receipt", ["--check-delivery", "--body-sha256", preview["body_sha256"]])
        self.assertEqual(result["delivery_status"], "delivered")
        self.assertEqual(self.lookups, ["reply_lookup", "receipt"])
        self.assertEqual(path.read_bytes(), original)

    def test_lookup_is_for_reviewed_attempts_only(self):
        self.invoke("receipt", ok=False)
        review = self.review()
        self.invoke("receipt", ok=False)
        body_hash = self.preview(review)["body_sha256"]
        self.invoke("receipt", ["--body-sha256", body_hash], ok=False)
        self.assertFalse(self.receipt_queries or self.writes)

    def test_missing_or_mismatched_lookup_keeps_sending_unresolved(self):
        preview, path = self.lose_post()
        original = path.read_bytes()
        self.invoke("receipt", ["--body-sha256", sha(ANSWER)], ok=False)
        self.assertFalse(self.receipt_queries)
        self.problem = "lookup offline"
        self.invoke("receipt", ok=False)
        self.problem = None
        for change in (
            {"ok": False}, {"sender": PEER}, {"target": OWNER}, {"id": PARENT},
            {"id": "other"}, {"request_id": "different"}, {"in_reply_to": CHILD},
            {"body_sha256": sha(ANSWER)}, {"conversation_id": "other"},
            {"correlation_version": True}, {"status": "delivered"}, {"expires_at": 0},
            {"conversation_expires_at": None}, {"status": "leased"},
        ):
            self.reply_override = change
            self.invoke("receipt", ok=False)
            self.assertEqual(path.read_bytes(), original)
        self.post(preview["preview_sha256"], ok=False)
        self.invoke("result", ok=False)
        self.assertEqual(len(self.writes), 1)

    def test_edited_local_record_stops_before_execution(self):
        self.start()
        journal, = (self.state / "bus/consult").glob("*.json")
        calls = self.calls.copy()
        forged = json.loads(journal.read_bytes())
        forged["record"]["native"]["resume"] = "stale"
        journal.write_text(json.dumps(forged))
        self.invoke("result", ok=False)
        self.start(ok=False)
        self.assertEqual(self.calls, calls)
        self.assertFalse(self.writes)


if __name__ == "__main__":
    unittest.main()
