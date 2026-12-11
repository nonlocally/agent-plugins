"""Offline send --wait checks for direct, nl-bus and COM8 mailbox delivery."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import tempfile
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


if __name__ == "__main__":
    unittest.main()
