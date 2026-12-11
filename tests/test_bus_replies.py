"""Offline send --wait checks for direct, nl-bus and COM8 mailbox delivery."""
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import runpy
import select
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
MAIN = runpy.run_path(str(ROOT / "skills/bus/scripts/nl-bus"))["main"]
CLI = MAIN.__globals__
HUB = "http://127.0.0.1:11111"
LOCAL, PEER, OTHER = ("a_" + str(i)*32 for i in range(1, 4))
PARENT, CHILD = "m_" + "1"*32, "m_" + "2"*32
SENT = {"id": PARENT, "target": PEER, "conversation_id": "c_" + "1"*32,
        "correlation_version": 1, "in_reply_to": None}
ANSWER = {"id": CHILD, "target": LOCAL, "sender": {"id": PEER, "name": "peer"}, "bus": "lab",
          "conversation_id": SENT["conversation_id"], "in_reply_to": PARENT, "reply_to": CHILD,
          "correlation_version": 1, "message": "answer", "lease": "fixture"}


def matches(sent, env, **route):
    return CLI["_matches_reply"](sent, env, sender_id=LOCAL, bus_name="lab", **route)


def without(obj, *fields):
    return {k: v for k, v in obj.items() if k not in fields}


class ReplyTests(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        env = patch.dict(os.environ, {"COMM_STATE": state.name})
        env.start()
        self.addCleanup(env.stop)

    def test_exact_route_and_parent(self):
        self.assertTrue(matches(SENT, ANSWER))
        for key in ("id", "conversation_id", "target"):
            self.assertFalse(matches(without(SENT, key), ANSWER))
        for key in ("id", "target", "sender", "conversation_id", "in_reply_to", "bus"):
            self.assertFalse(matches(SENT, without(ANSWER, key)))
        for changes in [
            {"sender": {"id": OTHER, "name": "peer"}}, {"sender": PEER}, {"target": OTHER},
            {"bus": "other"}, {"conversation_id": "c_" + "3"*32}, {"id": PARENT},
            {"id": "hm_" + "2"*32}, {"in_reply_to": CHILD}, {"in_reply_to": None},
            {"in_reply_to": True}, {"in_reply_to": "", "reply_to": PARENT},
        ]:
            self.assertFalse(matches(SENT, {**ANSWER, **changes}), changes)
        for peer in ("peer", "a_fake", "human.peer", None, []):
            self.assertFalse(matches(dict(SENT, target=peer), dict(ANSWER, sender={"id": peer})))
        for conversation in ("", None, "c_bad", True, []):
            self.assertFalse(matches(dict(SENT, conversation_id=conversation),
                                     dict(ANSWER, conversation_id=conversation)))

    def test_no_version_downgrade(self):
        old_send = without(SENT, "correlation_version")
        old_reply = without(ANSWER, "correlation_version")
        self.assertTrue(matches(old_send, old_reply))
        self.assertTrue(matches(old_send, without(old_reply, "in_reply_to")))
        for bad in (None, False, "", CHILD):
            self.assertFalse(matches(old_send, dict(old_reply, in_reply_to=bad)))
        self.assertFalse(matches(old_send, ANSWER))
        self.assertFalse(matches(SENT, old_reply))
        for version in (True, False, None, 0, -1, 2, 1.0, "1", [], {}):
            sent = dict(SENT, correlation_version=version)
            reply = dict(ANSWER, correlation_version=version)
            for left, right in [(sent, reply), (SENT, reply), (sent, ANSWER),
                                (old_send, reply), (sent, old_reply)]:
                self.assertFalse(matches(left, right), version)

    def append(self, envelopes):
        rows, _ = CLI["_mailbox_append_envelopes"](HUB, LOCAL, envelopes, fallback_meta={"bus": "lab"})
        mdir, _, hhash = CLI["_mailbox_dir"](HUB, LOCAL)
        snap = CLI["_mailbox_read_snapshot"](mdir, hhash, LOCAL)
        self.assertEqual(rows, snap["unread"])
        return mdir, rows

    def test_mailbox_preserves_invalid_as_well_as_valid_wire_values(self):
        values = (True, None, 0, 1.0, "1", [], 1)
        items = [dict(ANSWER, id=f"m_{i+100:032x}", correlation_version=v) for i, v in enumerate(values)]
        for key in ("target", "bus", "correlation_version", "in_reply_to"):
            items.append(without(dict(ANSWER, id=f"m_{len(items)+100:032x}"), key))
        items.append(dict(ANSWER, id="m_" + "9"*32, in_reply_to=False))
        _, rows = self.append(items)
        for env, row in zip(items, rows):
            self.assertNotIn("lease", row)
            for key in ("correlation_version", "in_reply_to"):
                self.assertEqual(key in row, key in env)
                self.assertIs(type(row.get(key)), type(env.get(key)))
                self.assertEqual(row.get(key), env.get(key))
            self.assertEqual(matches(SENT, row, mailbox_hub=HUB), matches(SENT, env))
        self.assertEqual(sum(matches(SENT, r, mailbox_hub=HUB) for r in rows), 1)

    def test_com8_recipient_is_bound_to_origin_owner_and_agent(self):
        _, rows = self.append([ANSWER])
        row = without(rows[0], "target")
        route = {"mailbox_hub": HUB, "com8_owned": True}
        self.assertTrue(matches(SENT, row, **route))
        self.assertFalse(matches(SENT, row, mailbox_hub=HUB))
        self.assertFalse(matches(SENT, without(row, "in_reply_to", "correlation_version"), **route))
        for change in ({"hub": "http://localhost"}, {"agent_id": OTHER}, {"kind": "channel"},
                       {"target": None}, {"target": OTHER}):
            self.assertFalse(matches(SENT, {**row, **change}, **route))

    def send(self, envelopes, managed, rc=0):
        output = io.StringIO()
        ack = Mock()
        with patch.dict(
            CLI, _resolve_hub_for_agent=lambda *_: ({"url": HUB, "token": None}, None),
            _is_any_managed_mailbox=lambda *_: managed,
            _v1_call_idempotent=lambda *_: (SENT, {}), _v1_call=lambda *_: ({}, {}),
            _poll_once=lambda *a, **kw: (envelopes, False, []), _ack_after_print=ack,
        ), redirect_stdout(output):
            result = MAIN(["send", "peer", "--from", LOCAL, "--bus", "lab", "--id", PARENT,
                           "--wait", "0.02", "--json", "-m", "question"])
        self.assertEqual(result, rc)
        return json.loads(output.getvalue()), ack

    def receipt(self, targets, reply, managed=None, wait=False):
        output = io.StringIO()
        post, poll, ack = Mock(return_value=(reply, {})), Mock(return_value=([ANSWER], False, [])), Mock()
        with patch.dict(
            CLI, _resolve_hub_for_agent=lambda *_: ({"url": HUB, "token": None}, None),
            _is_any_managed_mailbox=lambda *_: managed, _v1_call_idempotent=post,
            _v1_call=lambda *_: ({}, {}), _poll_once=poll, _ack_after_print=ack,
        ), redirect_stdout(output):
            rc = MAIN(["send", targets, "--from", LOCAL, "--bus", "lab", "--json",
                       "--wait", "0.025" if wait else "0", "-m", "fixture"])
        post.assert_called_once()
        poll.assert_not_called()
        ack.assert_not_called()
        return rc, json.loads(output.getvalue())

    def test_explicit_id_is_bound_before_reading_any_reply(self):
        mdir, _ = self.append([ANSWER])
        for owner, wait in [(None, False), (None, True), ("nl-bus", True)]:
            for record in [SENT, without(SENT, "target"), dict(SENT, target=None)]:
                with self.subTest(owner=owner, wait=wait, reported=record.get("target")):
                    rc, result = self.receipt(OTHER, record, owner, wait)
                    self.assertEqual(rc, 1)
                    self.assertEqual(result.get("code"), "target_mismatch")
                    self.assertTrue(result["delivery_uncertain"])
                    self.assertNotIn("reply", result)
                    self.assertEqual(CLI["_read_cursor"](mdir), 0)

    def test_exact_and_named_recipients_keep_duplicate_signal(self):
        for target in [PEER, "peer"]:
            rc, result = self.receipt(target, dict(SENT, duplicate=True))
            self.assertEqual(rc, 0)
            self.assertEqual(result["target"], PEER)
            self.assertIs(result["duplicate"], True)

    def test_batch_reports_only_unconfirmed_explicit_ids_as_uncertain(self):
        done = dict(SENT, ok=True)
        refused = {"ok": False, "code": "absent"}
        rc, result = self.receipt(f"peer,{OTHER},{PEER},absent", {"results": [done, done, done, refused]})
        self.assertEqual(rc, 1)
        self.assertEqual((result["sent"], result["failed"]), (2, 2))
        self.assertEqual(result["results"][0], done)
        self.assertEqual(result["results"][1]["code"], "target_mismatch")
        self.assertTrue(result["results"][1]["delivery_uncertain"])
        self.assertEqual(result["results"][2:], [done, refused])

    def test_only_printed_messages_advance_the_cursor_or_receive_delivery_acks(self):
        first = dict(ANSWER, id="m_" + "3"*32, sender={"id": OTHER}, message="unrelated")
        last = dict(ANSWER, id="m_" + "4"*32, message="later")
        batch = [first, ANSWER, last]
        direct, ack = self.send(batch, None)
        self.assertEqual(ack.call_args.args[-1], batch[:2])
        mdir, _ = self.append(batch)
        mailbox, ack = self.send([], "nl-bus")
        self.assertEqual(CLI["_read_cursor"](mdir), 2)
        ack.assert_not_called()
        for result in (direct, mailbox):
            self.assertEqual(result["reply"]["id"], CHILD)
            self.assertEqual([m["id"] for m in result["other_messages"]], [first["id"]])

    def test_com8_versioned_rows_without_redundant_target(self):
        mdir, rows = self.append([ANSWER])
        row = without(rows[0], "target")
        (mdir / "inbox.jsonl").write_text(json.dumps(row) + "\n")
        meta = json.loads((mdir / "meta.json").read_text())
        for owner, hub, rc in [("nl-bus", HUB, 2), ("com8", "http://localhost", 2), ("com8", HUB, 0)]:
            (mdir / "meta.json").write_text(json.dumps(dict(meta, owner=owner, hub=hub)))
            result, _ = self.send([], owner, rc=rc)
            self.assertEqual(result.get("reply", {}).get("id"), CHILD if rc == 0 else None)
            self.assertEqual(CLI["_read_cursor"](mdir), int(rc == 0))

    def test_timeout_leaves_unprinted_mail_unread(self):
        stray = without(ANSWER, "in_reply_to")
        mdir, _ = self.append([stray])
        timed_out, _ = self.send([], "nl-bus", rc=2)
        self.assertTrue(timed_out["timed_out"])
        self.assertNotIn("reply", timed_out)
        self.assertEqual(CLI["_read_cursor"](mdir), 0)
        direct, ack = self.send([stray], None, rc=2)
        self.assertNotIn("reply", direct)
        self.assertEqual(direct["other_messages"], [stray])
        self.assertEqual(ack.call_args.args[-1], [stray])


MCP = runpy.run_path(str(ROOT / "scripts/bus-mcp"))
BODY = "What is the phase at π/2?\nok\n"


class SendFlushTests(unittest.TestCase):
    """Run the MCP tool and its actual CLI subprocess against a loopback fixture."""

    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        env = patch.dict(os.environ, {"COMM_STATE": state.name, "HOME": state.name, "NO_PROXY": "*"})
        env.start()
        self.addCleanup(env.stop)
        self.events = []
        self.messages = [ANSWER]
        events, messages = self.events, self.messages

        class Hub(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                events.append(request)
                response = {"ok": True}
                if request["op"] == "send":
                    response.update(SENT)
                elif request["op"] == "poll_device":
                    response["messages"] = messages
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(response).encode())

        with patch("socket.getfqdn", return_value="localhost"):
            server = HTTPServer(("127.0.0.1", 0), Hub)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.hub = f"http://127.0.0.1:{server.server_port}"
        bdir = CLI["_bus_dir"](create=True)
        CLI["_write_private_json"](bdir / "client.json", {
            "default": self.hub, "connections": {self.hub: {"token": "local-fixture"}},
        })

        self.params = {"name": "bus_send", "arguments": {
            "from": LOCAL, "to": "peer", "hub": self.hub, "bus": "lab",
            "id": PARENT, "wait": 0.1, "message": BODY,
        }}

    def send(self, mode):
        state = MCP["_RequestState"](3)
        events = self.events

        class Sink(io.BytesIO):
            def flush(self):
                events.append({"op": "flush"})
                if mode == "broken":
                    raise BrokenPipeError
                if mode == "cancel":
                    state.cancelled.set()

        sink = Sink()
        with redirect_stdout(Mock(buffer=sink)):
            MCP["_handle_tool_call"](3, self.params, state)
        rpc = json.loads(sink.getvalue())
        self.assertEqual(rpc["id"], 3)
        return json.loads(rpc["result"]["content"][0]["text"])

    def test_message_limit_is_in_utf8_bytes(self):
        self.params["arguments"]["message"] = "π" * 16384
        self.assertEqual(self.send("ok")["reply"]["id"], CHILD)
        self.assertEqual(self.events[0]["message"], self.params["arguments"]["message"])
        self.events.clear()
        self.params["arguments"]["message"] += "!"
        self.assertEqual(self.send("ok")["code"], "message_too_large")
        self.assertEqual([e["op"] for e in self.events], ["flush"])

    def test_pipe_failure_cancellation_then_direct_retry(self):
        for mode in ("broken", "cancel", "ok"):
            self.events.clear()
            result = self.send(mode)
            self.assertEqual(result["reply"]["id"], CHILD)
            send = next(e for e in self.events if e["op"] == "send")
            self.assertEqual(send["message"], BODY)
            self.assertEqual(send["id"], PARENT)
            self.assertNotIn("correlation_version", send)
            ops = [e["op"] for e in self.events if e["op"] in ("flush", "ack")]
            self.assertEqual(ops, ["flush", "ack"] if mode == "ok" else ["flush"])

    def test_mcp_process_closed_stdout_and_retry(self):
        cmd = [sys.executable, "-B", str(ROOT / "scripts/bus-mcp")]
        rpc = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": self.params}
        lock = CLI["_consumer_lock_path"](self.hub, LOCAL)
        for broken in (True, False):
            self.events.clear()
            with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as proc:
                if broken:
                    proc.stdout.close()
                proc.stdin.write((json.dumps(rpc) + "\n").encode())
                proc.stdin.flush()
                if not broken:
                    self.assertTrue(select.select([proc.stdout], [], [], 5)[0])
                    result = json.loads(proc.stdout.readline())["result"]
                    self.assertEqual(json.loads(result["content"][0]["text"])["reply"]["id"], CHILD)
                until = time.monotonic() + 5
                while time.monotonic() < until:
                    if any(e["op"] == "poll_device" for e in self.events) and not CLI["_probe_flock"](lock)[0]:
                        break
                    time.sleep(0.01)
                else:
                    self.fail("send did not poll and release its lock")
                self.assertEqual([e["id"] for e in self.events if e["op"] == "ack"],
                                 [] if broken else [CHILD])
                proc.stdin.close()
                proc.wait(timeout=5)

    def test_mailbox_retry_after_closed_pipe(self):
        CLI["_mailbox_append_envelopes"](self.hub, LOCAL, [ANSWER], fallback_meta={"bus": "lab"})
        mdir, _, hhash = CLI["_mailbox_dir"](self.hub, LOCAL)
        CLI["_save_daemon_registration"]({"agent_id": LOCAL, "hub_hash": hhash})
        for mode in ("broken", "cancel", "ok"):
            result = self.send(mode)
            self.assertEqual(result["reply"]["id"], CHILD)
            self.assertEqual(CLI["_read_cursor"](mdir), int(mode == "ok"))
        self.assertFalse(any(e["op"] in ("poll_device", "ack") for e in self.events))

    def test_timeout_ack_only_after_unrelated_mail_was_printed(self):
        self.messages[:] = [without(ANSWER, "in_reply_to")]
        for mode in ("broken", "ok"):
            self.events.clear()
            result = self.send(mode)
            self.assertTrue(result["timed_out"])
            self.assertNotIn("reply", result)
            self.assertEqual(result["other_messages"], self.messages)
            ops = [e["op"] for e in self.events if e["op"] in ("flush", "ack")]
            self.assertEqual(ops, ["flush", "ack"] if mode == "ok" else ["flush"])


if __name__ == "__main__":
    unittest.main()
