"""Offline checks: python3 -I -B skills/market/tests/test_capabilities.py"""

import json
import subprocess
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
CHECK = SKILL / "scripts" / "market-capabilities"
POST = "/v1/contracts"
ITEM = POST + "/{contract_id}"
FLAG = {"confirm_public": {"type": "boolean"}}


def obj(*fields, **properties):
    props = {name: {} for name in fields}
    props.update(properties)
    return {"type": "object", "properties": props}


def body(schema):
    return {"content": {"application/json": {"schema": schema}}}


def read(schema):
    return {"get": {"responses": {"200": body(schema)}}}


def write(schema):
    return {"post": {"requestBody": body(schema)}}


def schema():
    paths = {
        POST: write({"$ref": "#/components/schemas/ContractCreate"}),
        ITEM + "/audience": {"patch": {"requestBody": body(obj(**FLAG))}},
    }
    create = obj("targets", "environment_id", "audience")
    return {"paths": paths, "components": {"schemas": {"ContractCreate": create}}}


def check(doc):
    result = subprocess.run(
        [CHECK], input=json.dumps(doc), capture_output=True, text=True, check=True
    )
    return json.loads(result.stdout)


class Capabilities(unittest.TestCase):
    def test_audience_change_does_not_confirm_creation(self):
        advertised = check(schema())
        self.assertEqual(
            [k for k, v in advertised.items() if v], ["audience_confirm_public"]
        )

    def test_mixed_interfaces(self):
        doc = schema()
        schemas = doc["components"]["schemas"]
        schemas["ContractCreate"]["properties"].update(FLAG)
        paths = doc["paths"]
        paths[ITEM + "/reviews"] = write(obj("passes", "reasons"))
        schemas["Gate"] = obj("enabled", "postable", "blocked_by")
        paths[ITEM + "/quality"] = read(
            obj("statement_sha256", gate={"$ref": "#/components/schemas/Gate"})
        )
        advertised = check(doc)
        self.assertTrue(advertised["create_confirm_public"])
        self.assertTrue(advertised["quality_gate"])
        self.assertFalse(advertised["statement_reviews"])
        self.assertFalse(advertised["fee_quotes"])
        paths[ITEM + "/reviews"] = write(obj("passes", "reasons", "statement_sha256"))
        paths["/v1/fees"] = read(obj("charging", "fee", "reward_ok"))
        self.assertTrue(all(check(doc).values()))

    def test_incompatible_shapes(self):
        doc = schema()
        doc["paths"][POST] = write(
            obj(
                "targets",
                "environment_id",
                "audience",
                confirm_public={"type": "string"},
            )
        )
        doc["paths"][ITEM + "/quality"] = read(
            obj("statement_sha256", gate=obj("enabled"))
        )
        flags = check(doc)
        self.assertFalse(flags["create_confirm_public"])
        self.assertFalse(flags["quality_gate"])

    def test_no_capabilities_inferred_from_unreadable_schema(self):
        broken = schema()
        broken["components"] = {}
        for raw in ("", "<html>", json.dumps(broken), "{}"):
            result = subprocess.run(
                [CHECK], input=raw, capture_output=True, text=True, check=False
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertIn("Keep the draft local", result.stderr)

    def test_guide_distinguishes_solver_payout_from_review(self):
        guide = " ".join((SKILL / "SKILL.md").read_text().split())
        for key in check(schema()):
            self.assertIn(f"`{key}`", guide)
        for term in (
            '`"own"`',
            "`paid_amount` is 0",
            "`statement_sha256`",
            "total spend including fees",
        ):
            self.assertIn(term, guide)
        self.assertNotIn("cannot submit to a target you funded", guide)
        self.assertNotIn("audience cannot be changed", guide)


if __name__ == "__main__":
    unittest.main()
