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
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)

        def done(result, status=0):
            return subprocess.CompletedProcess(argv, status, json.dumps(result).encode())

        if action == "owner":
            self.assertEqual(input, b"")
            thread = "22345678-1234-4234-8234-123456789abc" if self.problem == "changed owner" else THREAD
            return done(dict(ok=True, status="ownership", request_id=key, dir=cwd, thread_id=thread,
                             head_request_id=key, owner="native", workspace_bound=True))
        if action == "result":
            self.assertEqual(input, b"")
            if not self.saved:
                return done(dict(ok=False, status="failed", request_id=key, error="unknown request ID"), 1)
            self.assertEqual(key, self.saved["request_id"])
            return done(self.saved)
        self.assertEqual(action, "run")
        self.assertEqual(argv[argv.index("--resume")+1], PRIOR)
        self.assertEqual(int(argv[argv.index("--stdin-bytes")+1]), len(input))
        self.assertNotIn(MESSAGE, " ".join(argv) + input.decode())
        self.requests.append(key)
        record = dict(dir=cwd, resume=PRIOR, request_id=key)
        for flag in ("model", "effort"):
            if "--"+flag in argv:
                record["requested_"+flag] = argv[argv.index("--"+flag)+1]
        if self.problem in ("busy", "different busy", "uncertain"):
            refusal = dict(record, ok=False, status="failed", error=ERROR)
            if self.problem != "uncertain":
                refusal["error_code"] = "resume_busy"
            if self.problem == "different busy":
                refusal["request_id"] = "different"
            return done(refusal, 1)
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
