"""Offline regression cases for the CLI and the MCP's shared Research lookup."""
import io
import json
from pathlib import Path
import runpy
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch


MAIN = runpy.run_path(str(Path(__file__).parents[1] / "skills/bus/scripts/nl-bus"))["main"]
HUB = "https://example.org"


def linked(name, **ids):
    return {"name": name, "visibility": "private", "research": ids, "agents": [{"name": "hidden"}]}


class ResearchTest(unittest.TestCase):
    def setUp(self):
        self.buses = [
            linked("z-wide", direction_id="optics"),
            linked("sibling", project_id="mirrors", direction_id="optics"),
            linked("known", project_id="lenses", direction_id="optics"),
            linked("unknown", project_id="lenses"),
            linked("conflict", project_id="lenses", direction_id="glass"),
            linked("x-wide", direction_id="optics"),
        ]
        self.snapshot = {"ok": True, "research_version": 1, "buses": self.buses}
        self.connection = Mock(return_value={"url": HUB, "token": "fake"})
        self.request = Mock(return_value=(self.snapshot, {}))
        patches = patch.dict(MAIN.__globals__, _get_connection=self.connection, _v1_call=self.request)
        patches.start()
        self.addCleanup(patches.stop)

    def command(self, *flags, rc=0):
        output = io.StringIO()
        with redirect_stdout(output):
            result = MAIN(["research", *flags])
        self.assertEqual(result, rc, output.getvalue())
        return output.getvalue()

    def matches(self, *flags):
        result = json.loads(self.command("--json", *flags))
        self.assertEqual(set(result), {"ok", "hub", "research_version", "matches"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["hub"], HUB)
        self.assertEqual(result["research_version"], 1)
        return result["matches"]

    def pairs(self, *flags):
        return [(item["bus"], item["match"]) for item in self.matches(*flags)]

    def test_exact_project_parent_conflict_ties_and_revocation(self):
        self.assertEqual(self.pairs("--project", "lenses"), [
            ("conflict", "project"), ("known", "project"), ("unknown", "project")
        ])
        flags = ("--direction", "optics", "--project", "lenses")
        expected = [("known", "project"), ("unknown", "project")]
        self.assertEqual(self.pairs(*flags), expected)
        self.buses.reverse()
        self.assertEqual(self.pairs(*flags), expected)
        text = self.command(*flags)
        self.assertIn("2 matches", text)
        self.assertIn("direction=optics", text)
        self.assertIn("Multiple matches", text)
        self.buses.clear()
        self.assertEqual(self.matches(*flags), [])

    def test_bus_first_direction_fallback_never_sibling(self):
        flags = ("--direction", "optics", "--project", "lenses")
        self.assertEqual(self.pairs(*flags, "--bus", "z-wide"), [("z-wide", "direction_fallback")])
        for bus in ("sibling", "conflict", "invisible"):
            self.assertEqual(self.matches(*flags, "--bus", bus), [])
        self.assertEqual(self.matches("--project", "missing"), [])
        self.assertEqual(self.pairs("--project", "missing", "--direction", "optics"), [
            ("x-wide", "direction_fallback"), ("z-wide", "direction_fallback")
        ])

    def test_direction_browse_order_and_projection(self):
        self.assertEqual(self.pairs("--direction", "optics"), [
            ("x-wide", "direction"), ("z-wide", "direction"),
            ("known", "project_in_direction"), ("sibling", "project_in_direction")
        ])
        self.assertEqual(self.matches("--bus", "x-wide"), [{
            "bus": "x-wide", "match": "linked", "direction_id": "optics",
            "bus_url": HUB + "/b/x-wide", "research_url": "https://research.nonlocally.org/d/optics",
        }])
        self.assertEqual(self.matches("--bus", "unknown"), [{
            "bus": "unknown", "match": "linked", "project_id": "lenses",
            "bus_url": HUB + "/b/unknown", "research_url": "https://research.nonlocally.org/p/lenses",
        }])

    def test_all_excludes_unlinked_general_open_and_malformed(self):
        good = sorted((b["name"], "linked") for b in self.buses)
        self.buses.extend([
            None, [], {}, {"name": "optics", "visibility": "private"},
            linked("general", direction_id="optics"),
            {**linked("open", project_id="lenses"), "visibility": "open"},
            {**linked("public", project_id="lenses"), "visibility": "public"},
            {"name": "missing", "research": {"project_id": "lenses"}},
            {**linked("bad"), "research": ["optics"]},
            linked("bad/name", project_id="lenses"), linked([], direction_id="optics"),
            linked("extra", project_id="lenses", description="hidden"), linked("empty"),
            linked("bad-parent", project_id="lenses", direction_id=None),
        ])
        self.buses.extend(linked("bad-id", project_id=p) for p in [False, [], "none", "a--b", "A", "a"*65])
        self.assertEqual(self.pairs(), good)
        self.assertNotIn("hidden", self.command())

    def test_validate_before_network(self):
        for flag in ("--project", "--direction"):
            for value in ("", "none", "a_b", "x-", "-x", "t--x", "01\n", "A", "a"*65):
                with self.subTest(flag=flag, value=value):
                    error = json.loads(self.command("--json", f"{flag}={value}", rc=1))
                    self.assertEqual(error["code"], "invalid_argument")
        for flag in ("--bus=", "--bus=bad/name", "--hub="):
            self.command("--json", flag, rc=1)
        self.connection.assert_not_called()
        self.request.assert_not_called()
        valid = "42-" + "x"*61
        self.buses.append(linked("new", project_id=valid))
        self.assertEqual(self.pairs("--project", valid, "--hub", HUB), [("new", "project")])
        self.connection.assert_called_once_with(HUB)
        self.request.assert_called_once_with(HUB, "fake", "snapshot", {"include_research": True})

    def test_unsupported_version_and_bad_snapshot_are_not_empty_matches(self):
        self.snapshot.pop("research_version")
        for version in (None, True, 1.0, 2, "1"):
            if version is not None:
                self.snapshot["research_version"] = version
            error = json.loads(self.command("--json", rc=1))
            self.assertEqual(error["code"], "unsupported_hub")
            self.assertNotIn("matches", error)
        self.snapshot["research_version"] = 1
        self.snapshot["ok"] = False
        self.assertEqual(json.loads(self.command("--json", rc=1))["code"], "bad_response")
        self.snapshot["ok"] = True
        self.snapshot["buses"] = {}
        self.assertEqual(json.loads(self.command("--json", rc=1))["code"], "bad_response")

    def test_authorization_failure_stays_an_error_without_retry(self):
        self.request.side_effect = MAIN.__globals__["BusCliError"]("unauthorized", code="unauthorized", status=401)
        error = json.loads(self.command("--json", "--project", "lenses", rc=1))
        self.assertEqual(error["code"], "unauthorized")
        self.assertNotIn("matches", error)
        self.request.assert_called_once()


if __name__ == "__main__":
    unittest.main()
