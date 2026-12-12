"""Additional offline checks against the COM8 native and mailbox wire shapes."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from threading import Barrier
import time
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "skills/bus/scripts/nl-bus"
HUB = "https://synthetic.invalid"
ME, PEER = ("a_" + digit * 32 for digit in "12")
ROOT, REPLY = ("m_" + digit * 32 for digit in "34")
CONVERSATION = "c_" + "5" * 32
OWN, OTHER = ("p_" + digit * 32 for digit in "67")
PRIOR = "task-1"
THREAD = "12345678-1234-4234-8234-123456789abc"
MESSAGE = "Private incoming assignment"
QUESTION = "What does the projected result cover? λ\r\n"
TEXT = "The current record leaves this unresolved.\r\n"
ANSWER = "Reader response\x1b[2m\nλ\u202e"
ERROR = "synthetic native diagnostic"


class ConsultReview(unittest.TestCase):
    """Exercise the real CLI parser and journals, with no real agent, hub or COM8."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.bus = self.root / "mail"
        self.work = self.root / "work"
        self.state = self.root / "native"
        self.tool = self.root / "com8"
        self.work.mkdir()
        self.state.mkdir()
        self.tool.touch(mode=0o700)
        self.install(patch.dict(os.environ, {"HOME": str(self.root), "COMM_STATE": str(self.bus),
                                            "PATH": os.defpath}, clear=True))
        self.install(patch.object(subprocess, "run", self.native))
        self.cli = runpy.run_path(str(SCRIPT))["main"].__globals__
        self.install(patch.object(self.cli["_OPENER"], "open", side_effect=AssertionError("network")))
        self.install(patch.dict(self.cli, {"_get_connection": self.connection, "_v1_call": self.broker}))
        owner = dict(id=ME, user="author", device_id=OWN, device="device A")
        sender = dict(id=PEER, user="reader", device_id=OTHER, device="device B")
        self.account = OWN
        self.view = dict(ok=True, principal=OWN, device_id=OWN, user="author",
                         buses=[dict(name="lab", agents=[owner, sender])])
        self.envelope = dict(id=ROOT, sender=sender, target=ME, bus="lab", conversation_id=CONVERSATION,
                             correlation_version=1, in_reply_to=None, message=MESSAGE)
        rows, _ = self.cli["_mailbox_append_envelopes"](HUB, ME, [self.envelope], fallback_meta={"bus": "lab"})
        self.row = rows[0]
        self.box = self.cli["_mailbox_dir"](HUB, ME)[0]
        now = time.time()
        self.receipt = dict(ok=True, id=ROOT, conversation_id=CONVERSATION, correlation_version=1,
                            status="delivered", in_reply_to=None, created_at=now-30, expires_at=now+1800)
        self.opts = ["--bus", "lab", "--sender", PEER, "--sha256", hashlib.sha256(MESSAGE.encode()).hexdigest(),
                     "--dir", str(self.work), "--resume", PRIOR, "--native-state", str(self.state),
                     "--com8", str(self.tool)]
        self.saved = self.problem = None
        self.requests, self.launched, self.posts = [], [], []
        self.calls, self.submitted = [], []
        self.capabilities = {"submit_version": 1}

    def install(self, context):
        context.start()
        self.addCleanup(context.stop)

    def connection(self, hub):
        self.assertEqual(hub, HUB)
        return dict(url=HUB, token=None, principal=self.account)

    def broker(self, url, token, operation, payload=None):
        self.assertEqual((url, token), (HUB, None))
        if operation == "snapshot":
            return self.view, {}
        if operation == "receipt":
            self.assertEqual(payload, {"id": ROOT})
            return self.receipt, {}
        self.assertEqual(operation, "reply")
        self.assertEqual((payload["sender"], payload["id"]), (ME, ROOT))
        self.assertNotIn(ANSWER, payload["message"])
        self.assertTrue(payload["message"].endswith(TEXT))
        self.posts.append(payload.copy())
        if self.problem == "lost reply":
            raise TimeoutError(ERROR)
        return dict(ok=True, status="accepted", id=REPLY, target=PEER, correlation_version=1, in_reply_to=ROOT,
                    conversation_id=CONVERSATION, conversation_expires_at=self.receipt["expires_at"],
                    expires_at=self.receipt["expires_at"]), {}

    def native(self, argv, *, input, cwd, env, **kwargs):
        self.assertEqual(argv[:3], [str(self.tool), "native", "codex"])
        self.assertEqual(cwd, str(self.work))
        self.assertEqual(env["COMM_STATE"], str(self.state))
        action, key = argv[3], argv[argv.index("--request-id")+1]
        self.calls.append(action)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)

        def done(result, status=0):
            return subprocess.CompletedProcess(argv, status, json.dumps(result).encode())

        if action == "owner":
            self.assertEqual(input, b"")
            thread = "22345678-1234-4234-8234-123456789abc" if self.problem == "changed owner" else THREAD
            return done(dict(ok=True, status="ownership", request_id=key, dir=cwd, thread_id=thread,
                             head_request_id=key, owner="native", workspace_bound=True, **self.capabilities))
        if action == "result":
            self.assertEqual(input, b"")
            if self.problem == "failed result":
                return done(dict(ok=False, status="failed", request_id=key, error=ERROR), 1)
            if not self.saved:
                return done(dict(ok=False, status="failed", request_id=key, error="unknown request ID"), 1)
            self.assertEqual(key, self.saved["request_id"])
            return done(self.saved)
        self.assertIn(action, ("run", "submit"))
        self.assertEqual(argv[argv.index("--resume")+1], PRIOR)
        self.assertEqual(argv[argv.index("--timeout")+1], "150")
        self.assertEqual(argv[argv.index("--dir")+1], cwd)
        self.assertIn("--stdin", argv)
        self.assertNotIn(QUESTION, " ".join(argv))
        self.assertEqual(int(argv[argv.index("--stdin-bytes")+1]), len(input))
        self.assertNotIn(MESSAGE, " ".join(argv) + input.decode())
        self.requests.append(key)
        record = dict(dir=cwd, resume=PRIOR, request_id=key)
        for flag in ("model", "effort"):
            if "--"+flag in argv:
                record["requested_"+flag] = argv[argv.index("--"+flag)+1]
        if self.problem == "workspace":
            return done(dict(record, ok=False, status="failed", error_code="workspace_changed", error=ERROR), 1)
        if self.problem in ("busy", "different busy", "uncertain"):
            refusal = dict(record, ok=False, status="failed", error=ERROR)
            if self.problem != "uncertain":
                refusal["error_code"] = "resume_busy"
            if self.problem == "different busy":
                refusal["request_id"] = "different"
            return done(refusal, 1)
        if action == "submit":
            self.assertEqual(kwargs["timeout"], 20)
            self.submitted.append(input)
            self.saved = dict(record, ok=False, status="running")
            self.completed = dict(record, ok=True, status="completed", reply=ANSWER, thread_id=THREAD)
            if self.problem == "interrupt":
                raise subprocess.TimeoutExpired(argv, 20)
            if self.problem == "old output":
                return done(self.completed)
            return done(dict(record, status="reserved", ok=True))
        self.launched.append(input)
        self.saved = dict(record, status="completed", ok=True, thread_id=THREAD, reply=ANSWER)
        if self.problem == "interrupt":
            raise subprocess.TimeoutExpired(argv, 185)
        if self.problem == "contradiction":
            self.saved["error"] = ERROR
        if self.problem == "surrogate":
            self.saved["reply"] = "\ud800"
        return done(self.saved)

    def step(self, action, *extra, body=None, ok=True):
        args = ["consult", action, ROOT, "--hub", HUB, "--agent", ME, "--json", *extra]
        if body is not None:
            args += ["--stdin"]
        out, err = io.StringIO(), io.StringIO()
        stream = io.TextIOWrapper(io.BytesIO((body or "").encode()))
        with stream, patch.object(sys, "stdin", stream), redirect_stdout(out), redirect_stderr(err):
            status = self.cli["main"](args)
        self.assertEqual(err.getvalue(), "")
        self.assertNotIn("\x1b", out.getvalue())
        self.assertNotIn("\u202e", out.getvalue())
        self.assertNotIn(ERROR, out.getvalue())
        result = json.loads(out.getvalue())
        self.assertEqual(status, 0 if ok else 1, result.get("code"))
        self.assertIs(result["ok"], ok)
        if action != "result" or not ok:
            self.assertNotIn("reply", result)
        return result

    def start(self, *, ok=True, question=QUESTION):
        return self.step("run", *self.opts, body=question, ok=ok)

    def submit(self, *, ok=True, question=QUESTION):
        return self.step("submit", *self.opts, body=question, ok=ok)

    def journal(self):
        path, = (self.bus / "bus/consult").glob("*.json")
        return path.read_bytes()

    def test_unsupported_submit_leaves_a_fresh_assignment_available_for_explicit_run(self):
        versions = (None, False, True, 0, 2, 1.0, "1", [1], {})
        for fields in [{}, *({"submit_version": v} for v in versions)]:
            with self.subTest(fields=fields):
                self.capabilities = fields
                failure = self.submit(ok=False)
                self.assertIn("COM8 native submit v1 unavailable", failure["error"])
                self.assertFalse(any((self.bus / "bus/consult").glob("*.json")))
        self.assertEqual(self.calls, ["owner"] * (len(versions) + 1))
        self.assertFalse(self.requests or self.submitted or self.launched or self.posts)
        self.capabilities = {}
        self.assertEqual(self.start(), dict(ok=True, stage="ready"))
        self.assertEqual(self.step("result")["reply"], ANSWER)
        self.assertEqual(self.launched, [QUESTION.encode()])
        self.assertEqual(json.loads(self.journal())["record"]["version"], 1)

    def test_workspace_observation_before_forwarding_only(self):
        values = (False, None, 1, 0, 1.0, "true", [], {})
        for value in values:
            self.capabilities = {"submit_version": 1, "workspace_current": value}
            for operation in (self.start, self.submit):
                with self.subTest(value=value, operation=operation.__name__):
                    failure = operation(ok=False)
                    self.assertIn("original workspace", failure["error"])
                    self.assertFalse(any((self.bus / "bus/consult").glob("*.json")))
        self.assertEqual(self.calls, ["owner"] * (2 * len(values)))
        self.assertFalse(self.requests or self.submitted or self.launched or self.posts)
        self.capabilities["workspace_current"] = True
        self.assertEqual(self.start(), dict(ok=True, stage="ready"))
        self.capabilities["workspace_current"] = False
        self.assertEqual(self.step("result")["reply"], ANSWER)
        self.assertEqual(self.launched, [QUESTION.encode()])

    def test_background_requires_separate_retrieval_review_and_post(self):
        inbox = (self.box / "inbox.jsonl").read_bytes()
        self.assertEqual(self.submit(), dict(ok=True, stage="reserved"))
        self.assertEqual(self.calls, ["owner", "submit"])
        self.assertEqual(self.submitted, [QUESTION.encode()])
        self.assertFalse(self.launched)
        initial = self.journal()
        record = json.loads(initial)["record"]
        self.assertEqual((record["version"], record["native"]["operation"], record["stage"]),
                         (2, "submit", "reserved"))
        self.assertNotIn("result", record)
        for value in (QUESTION, MESSAGE, ANSWER):
            self.assertNotIn(json.dumps(value).encode(), initial)
        self.start(ok=False)
        self.submit(ok=False)
        for _ in range(2):
            self.assertEqual(self.step("result"), dict(ok=True, stage="running"))
        self.step("preview", "--review", "0"*64, body=TEXT, ok=False)
        self.step("post", "--approve", "0"*64, body=TEXT, ok=False)
        self.assertEqual(self.calls, ["owner", "submit", "result", "result"])
        self.assertEqual(self.journal(), initial)
        running = self.saved
        self.saved = self.completed
        self.problem = "changed owner"
        self.step("result", ok=False)
        self.assertEqual(self.journal(), initial)
        self.problem = None
        result = self.step("result")
        self.assertEqual(result["stage"], "private_review")
        self.assertEqual(result["request_id"], self.requests[0])
        self.assertEqual(result["reply"], ANSWER)
        self.assertEqual(self.calls[-2:], ["result", "owner"])
        self.saved = running  # A reviewed completion cannot go back to running.
        reviewed = self.journal()
        self.step("result", ok=False)
        self.assertEqual(self.journal(), reviewed)
        self.saved = self.completed
        preview = self.step("preview", "--review", result["review_sha256"], body=TEXT)
        approval = preview["preview_sha256"]
        self.step("post", "--approve", approval, body=TEXT+"change", ok=False)
        self.assertFalse(self.posts)
        self.step("post", "--approve", approval, body=TEXT)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.step("result")["stage"], "sent")
        self.assertEqual((self.box / "inbox.jsonl").read_bytes(), inbox)

    def test_submit_busy_requires_original_command_and_unused_id(self):
        self.opts.extend(["--model", "synthetic", "--effort", "high"])
        self.problem = "busy"
        self.submit(ok=False)
        self.problem = None
        self.start(ok=False)
        self.submit(question=QUESTION+"changed", ok=False)
        self.step("submit", *self.opts[:-2], body=QUESTION, ok=False)
        self.assertEqual(self.calls, ["owner", "submit"])
        self.saved = dict(request_id=self.requests[0], status="running", ok=False, dir=str(self.work),
                          resume=PRIOR, requested_model="synthetic", requested_effort="high")
        self.submit(ok=False)
        self.saved = None
        self.problem = "changed owner"
        self.submit(ok=False)
        self.assertFalse(self.submitted)
        self.problem = None
        busy = self.journal()
        self.capabilities = {}
        self.submit(ok=False)
        self.assertEqual(self.journal(), busy)
        self.assertFalse(self.submitted)
        self.capabilities = {"submit_version": 1, "workspace_current": False}
        self.submit(ok=False)
        self.assertEqual(self.journal(), busy)
        self.assertFalse(self.submitted)
        self.capabilities["workspace_current"] = True
        self.submit()
        self.assertEqual(self.calls[-3:], ["result", "owner", "submit"])
        self.assertEqual(self.requests, [self.requests[0]] * 2)
        self.assertEqual(self.submitted, [QUESTION.encode()])
        self.assertEqual(self.step("result")["stage"], "running")
        self.saved = self.completed
        self.assertEqual(self.step("result")["reply"], ANSWER)
        self.assertFalse(self.posts)

    def check_workspace_retry(self, operation, other):
        self.opts.extend(["--model", "synthetic", "--effort", "high"])
        self.capabilities["workspace_current"] = True
        self.problem = "busy"
        operation(ok=False)
        self.problem = "workspace"
        refused = operation(ok=False)
        self.assertEqual(refused["code"], "consult_workspace_changed")
        before = self.journal()
        self.assertEqual(self.step("result", ok=False), refused)
        self.assertNotIn(ERROR.encode(), before)
        self.problem = None
        other(ok=False)
        operation(question=QUESTION+"changed", ok=False)
        self.opts[-1] = "low"
        operation(ok=False)
        self.opts[-1] = "high"
        del self.capabilities["workspace_current"]
        operation(ok=False)
        self.capabilities["workspace_current"] = False
        operation(ok=False)
        self.capabilities["workspace_current"] = True
        self.saved = dict(request_id=self.requests[0], status="running", ok=False, dir=str(self.work), resume=PRIOR)
        operation(ok=False)
        self.saved = None
        self.problem = "changed owner"
        operation(ok=False)
        self.assertEqual(self.journal(), before)
        self.assertEqual(self.requests, [self.requests[0]] * 2)
        self.assertFalse(self.launched or self.submitted)

        # The retry lost its response. Its native record can appear later.
        self.problem = "interrupt"
        operation(ok=False)
        self.assertEqual(json.loads(self.journal())["record"]["stage"], "pending")
        delayed, self.saved, self.problem = self.saved, None, None
        self.step("result", ok=False)
        operation(ok=False)
        self.saved = delayed
        if self.submitted:
            self.assertEqual(self.step("result")["stage"], "running")
            self.saved = self.completed
        self.assertEqual(self.step("result")["reply"], ANSWER)
        self.assertEqual(self.requests, [self.requests[0]] * 3)
        self.assertEqual(self.submitted + self.launched, [QUESTION.encode()])
        self.assertFalse(self.posts)

    def test_run_workspace_retry_and_delayed_result(self):
        self.check_workspace_retry(self.start, self.submit)

    def test_submit_workspace_retry_and_delayed_result(self):
        self.check_workspace_retry(self.submit, self.start)

    def test_lost_workspace_refusal_cannot_reuse_earlier_permission(self):
        self.capabilities["workspace_current"] = True
        self.problem = "workspace"
        self.start(ok=False)

        def lose(*args, **kwargs):
            response = self.native(*args, **kwargs)
            if args[0][3] == "run":
                response.stdout = b""
            return response

        with patch.object(subprocess, "run", lose):
            self.assertEqual(self.start(ok=False)["code"], "consult_unconfirmed")
        self.assertEqual(json.loads(self.journal())["record"]["stage"], "pending")
        self.problem = None
        self.start(ok=False)
        self.step("result", ok=False)
        self.assertEqual(self.requests, [self.requests[0]] * 2)
        self.assertFalse(self.launched or self.posts)

    def test_only_an_exact_workspace_receipt_can_authorize_retry(self):
        self.opts.extend(["--model", "synthetic", "--effort", "high"])
        self.problem = "workspace"
        self.submit(ok=False)
        native = json.loads(self.journal())["record"]["native"]
        refusal = dict(ok=False, status="failed", error="workspace changed, missing or unbound",
                       error_code="workspace_changed", request_id=native["request"], dir=str(self.work),
                       resume=PRIOR, requested_model="synthetic", requested_effort="high")
        legacy = dict(refusal)
        del legacy["error_code"]
        invalid = [legacy, *(dict(refusal, **change) for change in (
            dict(ok=0), dict(status="running"), dict(error_code="unknown"), dict(error=" "),
            dict(request_id="other"), dict(dir="/other"), dict(resume="other"), dict(requested_model=None),
            dict(requested_effort="low"), dict(reply=ANSWER), dict(pending_request_id=native["request"]),
        ))]
        for rc, value in [(1, row) for row in invalid] + [(0, refusal), (2, refusal)]:
            reply = subprocess.CompletedProcess([], rc, json.dumps(value).encode())
            with patch.object(subprocess, "run", return_value=reply), self.assertRaises(self.cli["_ConsultError"]):
                self.cli["_consult_native"](native, "submit", native["request"], QUESTION.encode())

    def test_failed_result_directs_to_reconciliation_without_relaunch(self):
        self.submit()
        before = self.journal()
        self.problem = "failed result"
        response = self.step("result", ok=False)
        self.assertIn("saved request and session owner", response["error"])
        self.assertNotIn("use consult result", response["error"])
        self.assertEqual(self.journal(), before)
        self.submit(ok=False)
        self.start(ok=False)
        self.assertEqual(self.calls, ["owner", "submit", "result"])
        self.assertFalse(self.posts)

    def test_old_or_interrupted_ack_cannot_start_a_fallback(self):
        self.problem = "old output"
        self.submit(ok=False)
        self.assertEqual(json.loads(self.journal())["record"]["stage"], "pending")
        self.submit(ok=False)
        self.start(ok=False)
        self.assertEqual(self.step("result")["stage"], "running")
        self.saved = self.completed
        self.assertEqual(self.step("result")["reply"], ANSWER)
        self.assertEqual(self.submitted, [QUESTION.encode()])
        self.assertFalse(self.launched)

    def test_disconnected_submission_never_retries_on_missing_or_malformed_result(self):
        self.problem = "interrupt"
        self.submit(ok=False)
        self.capabilities = {}  # Recovery only needs the original ownership proof.
        original = self.journal()
        running = self.saved
        self.saved = None
        self.step("result", ok=False)
        self.submit(ok=False)
        for data in (dict(running, ok=0), dict(running, status="reserved"), dict(running, requested_model=None),
                     dict(running, resume="wrong"), dict(running, dir="/other"), dict(running, reply=ANSWER),
                     dict(running, thread_id=THREAD), dict(running, error=ERROR),
                     dict(self.completed, thread_id="22345678-1234-4234-8234-123456789abc"),
                     dict(self.completed, requested_effort=None), dict(self.completed, extra="unsupported")):
            self.saved = data
            self.step("result", ok=False)
        self.assertEqual(self.journal(), original)
        self.assertEqual(self.requests, [running["request_id"]])
        self.saved = self.completed
        self.assertEqual(self.step("result")["reply"], ANSWER)
        self.assertFalse(self.posts)

    def test_native_reservation_is_exact(self):
        self.opts.extend(["--model", "synthetic", "--effort", "high"])
        self.submit()
        native = json.loads(self.journal())["record"]["native"]
        ack = dict(self.saved, status="reserved", ok=True)
        for change in (dict(ok=1), dict(status="running"), dict(dir="wrong"), dict(resume="other"),
                       dict(request_id="wrong"), dict(requested_model=None), dict(requested_effort="low"),
                       dict(thread_id=THREAD), dict(reply=ANSWER), dict(error=ERROR)):
            reply = subprocess.CompletedProcess([], 0, json.dumps(dict(ack, **change)).encode())
            with patch.object(subprocess, "run", return_value=reply), self.assertRaises(self.cli["_ConsultError"]):
                self.cli["_consult_native"](native, "submit", native["request"], QUESTION.encode())

    def test_native_and_installed_mailbox_rows(self):
        # The 0.11.4 writer omitted routing fields that newer writers retain.
        legacy = dict(seq=1, received_at=self.row["received_at"], kind="dm", msg_id=ROOT,
                      bus="lab", hub=HUB, agent_id=ME, conversation_id=CONVERSATION,
                      sender=self.envelope["sender"], message=MESSAGE, verified_user="reader",
                      verified_device_id=OTHER, is_event_guest=False)
        current = dict(legacy, target=ME, correlation_version=1, in_reply_to=None)
        self.assertIn(self.row, (legacy, current))
        inbox = self.box / "inbox.jsonl"
        inbox.write_text(json.dumps(legacy)+"\n")
        self.start()
        self.assertEqual(json.loads(inbox.read_text()), legacy)
        inbox.write_text(json.dumps(current)+"\n")
        before = {p: p.read_bytes() for p in self.box.iterdir() if p.is_file()}
        result = self.step("result")
        self.assertEqual(result["reply"], ANSWER)
        approval = self.step("preview", "--review", result["review_sha256"], body=TEXT)["preview_sha256"]
        first = self.step("post", "--approve", approval, body=TEXT)
        again = self.step("post", "--approve", approval, body=TEXT)
        self.assertEqual(first["reply_id"], again["reply_id"])
        self.assertTrue(again["replayed"])
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.launched, [QUESTION.encode()])
        self.assertEqual(before, {p: p.read_bytes() for p in self.box.iterdir() if p.is_file()})

    def test_peer_principal_can_also_read_the_receipt(self):
        self.account = OTHER
        self.view.update(principal=OTHER, device_id=OTHER, user="reader")
        self.start(ok=False)
        self.assertFalse(self.requests)

    def test_account_moved_before_post(self):
        self.start()
        result = self.step("result")
        approval = self.step("preview", "--review", result["review_sha256"], body=TEXT)["preview_sha256"]
        self.account = OTHER
        self.view.update(principal=OTHER, device_id=OTHER, user="reader")
        self.step("post", "--approve", approval, body=TEXT, ok=False)
        self.assertFalse(self.posts)

    def test_changed_snapshot_device(self):
        self.view["device_id"] = OTHER
        self.start(ok=False)
        self.assertFalse(self.requests)

    def test_exact_prelaunch_busy_retry_preserves_id_and_question(self):
        self.opts.extend(["--model", "synthetic", "--effort", "high"])
        self.problem = "busy"
        self.start(ok=False)
        self.problem = None
        self.submit(ok=False)
        self.assertEqual(self.calls, ["owner", "run"])
        self.start(question=QUESTION+"changed", ok=False)
        self.assertFalse(self.launched)
        self.start()
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[0], self.requests[1])
        self.assertEqual(self.launched, [QUESTION.encode()])

    def test_another_requests_busy_cannot_authorize_replay(self):
        self.problem = "different busy"
        self.start(ok=False)
        self.problem = None
        self.start(ok=False)
        self.assertFalse(self.launched)

    def test_busy_rechecks_that_no_turn_started_and_predecessor_still_matches(self):
        self.problem = "busy"
        self.start(ok=False)
        self.saved = dict(request_id=self.requests[0], status="running", ok=False,
                          dir=str(self.work), resume=PRIOR)
        self.problem = None
        self.start(ok=False)
        self.saved = None
        self.problem = "changed owner"
        self.start(ok=False)
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(self.launched)

    def test_ambiguous_failure_cannot_authorize_replay(self):
        self.problem = "uncertain"
        self.start(ok=False)
        self.problem = None
        self.start(ok=False)
        self.assertFalse(self.launched)

    def test_complete_after_disconnect_and_then_lost_reply(self):
        self.problem = "interrupt"
        self.start(ok=False)
        self.problem = None
        completed = self.saved
        original = self.journal()
        record = json.loads(original)["record"]
        self.assertEqual(record["version"], 1)
        self.assertNotIn("operation", record["native"])
        self.saved = dict(request_id=self.requests[0], status="running", ok=False, dir=str(self.work), resume=PRIOR)
        self.assertEqual(self.step("result"), dict(ok=True, stage="running"))
        self.assertEqual(self.journal(), original)
        self.saved = None
        self.step("result", ok=False)
        self.start(ok=False)
        self.saved = completed
        result = self.step("result")
        self.assertEqual(result["reply"], ANSWER)
        preview = self.step("preview", "--review", result["review_sha256"], body=TEXT)
        self.problem = "lost reply"
        self.step("post", "--approve", preview["preview_sha256"], body=TEXT, ok=False)
        self.problem = None
        self.step("post", "--approve", preview["preview_sha256"], body=TEXT, ok=False)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(len(self.launched), 1)

    def test_post_output_disconnect_replays_persisted_receipt(self):
        class ClosedPipe(io.StringIO):
            def write(self, text):
                raise BrokenPipeError(errno.EPIPE, ERROR)

        self.start()
        result = self.step("result")
        preview = self.step("preview", "--review", result["review_sha256"], body=TEXT)
        approval = preview["preview_sha256"]
        args = ["consult", "post", ROOT, "--hub", HUB, "--agent", ME, "--json", "--approve", approval, "--stdin"]
        stream, err = io.TextIOWrapper(io.BytesIO(TEXT.encode())), io.StringIO()
        with stream, patch.object(sys, "stdin", stream), redirect_stdout(ClosedPipe()), redirect_stderr(err):
            status = self.cli["main"](args)
        self.assertNotEqual(status, 0)
        self.assertNotIn(ERROR, err.getvalue())
        recovered = self.step("post", "--approve", approval, body=TEXT)
        self.assertTrue(recovered["replayed"])
        self.assertEqual(recovered["reply_id"], REPLY)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(len(self.launched), 1)

    def test_simultaneous_callers_share_one_turn_and_one_send(self):
        self.check_simultaneous_callers()

    def test_simultaneous_workspace_retries_share_one_turn_and_one_send(self):
        self.capabilities["workspace_current"] = True
        self.problem = "workspace"
        self.start(ok=False)
        self.problem = None
        self.check_simultaneous_callers()
        self.assertEqual(self.requests, [self.requests[0]] * 2)

    def check_simultaneous_callers(self):
        def race(action, text, *options):
            args = ["consult", action, ROOT, "--hub", HUB, "--agent", ME, "--json", "--stdin", *options]
            request = self.cli["_build_parser"]().parse_args(args)
            outputs, gate = [], Barrier(2)

            def invoke():
                gate.wait(timeout=10)
                try:
                    return self.cli["_cmd_consult"](request)
                except self.cli["BusCliError"] as exc:
                    self.assertEqual(exc.code, "consult_unconfirmed")
                    return 1

            # Only terminal I/O is shared here. Use the CLI's real journal and file locks.
            terminal = {"_read_message_input": lambda args: text, "_print_json": outputs.append}
            with patch.dict(self.cli, terminal), ThreadPoolExecutor(max_workers=2) as pool:
                work = [pool.submit(invoke) for _ in range(2)]
                return sorted(f.result() for f in work), outputs

        statuses, _ = race("run", QUESTION, *self.opts)
        self.assertEqual(statuses, [0, 1])
        self.assertEqual(self.launched, [QUESTION.encode()])
        result = self.step("result")
        preview = self.step("preview", "--review", result["review_sha256"], body=TEXT)
        statuses, outputs = race("post", TEXT, "--approve", preview["preview_sha256"])
        self.assertEqual(statuses, [0, 0])
        self.assertEqual(sorted(r["replayed"] for r in outputs), [False, True])
        self.assertEqual(len(self.posts), 1)

    def test_completed_turn_must_still_match_its_private_review(self):
        self.start()
        self.saved["reply"] = "another completed answer"
        self.step("result", ok=False)
        self.start(ok=False)
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(self.posts)

    def test_conflicting_native_completion(self):
        self.problem = "contradiction"
        self.start(ok=False)
        self.step("result", ok=False)

    def test_non_unicode_native_reply(self):
        self.problem = "surrogate"
        self.start(ok=False)
        self.step("result", ok=False)


if __name__ == "__main__":
    unittest.main()
