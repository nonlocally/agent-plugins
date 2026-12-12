"""Offline catalog edit tests. Run with python3 -IB skills/market/tests/test_edit.py."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

TOOL = Path(__file__).resolve().parents[1] / "scripts" / "market-edit"
BODY = "## Δ\r\nTwo lines. 📈\n"
COMMON = dict(title="Read me", summary="One line", body="Earlier\n", position=120)
PROJECT = dict(
    COMMON, project_id="sample", direction_id="dir", direction_title="Example",
    links=[{"label": "Text", "url": "https://example.org/p"}],
    status="paused", progress={}, solvers=[],
)
DIRECTION = dict(
    COMMON, direction_id="sample", tags=["Open problem", "Autoformalization theory"],
    projects_count=1, projects=[{"project_id": "other"}], progress={},
)


def fixture(kind="project", **extra):
    project = kind == "project"
    view = dict(PROJECT if project else DIRECTION, **extra)
    readonly = ({"direction_title", "solvers"} if project else {"projects", "projects_count"})
    key = kind + "_id"
    readonly.update({key, "progress"})
    save = {k: v for k, v in view.items() if k not in readonly}
    save.update(archived=False, body=BODY)
    record = dict(save, **{key: "sample"}, created_at="", updated_at="")
    schemas = {}

    def obj(suffix, fields):
        name = kind.title() + suffix
        schemas[name] = dict(
            type="object", properties={k: {} for k in fields}, additionalProperties=False
        )
        ref = {"$ref": "#/components/schemas/" + name}
        return {"content": {"application/json": {"schema": ref}}}

    operations = {
        "get": {"responses": {"200": obj("View", view)}},
        "put": {"requestBody": obj("Save", save), "responses": {"200": obj("Record", record)}},
    }
    doc = dict(paths={"/v1/" + kind + "s/{" + key + "}": operations}, components={"schemas": schemas})
    return doc, view, save


def launch(doc, view, body=BODY, kind="project", check=None):
    with tempfile.TemporaryDirectory() as tmp:
        args = [TOOL, kind, "sample"]
        for name, value in (("schema", doc), ("current", view), ("body", body), ("recheck", check)):
            if value is not None:
                path = Path(tmp, name)
                if isinstance(value, dict):
                    value = json.dumps(value)
                path.write_bytes(value.encode())
                args.extend(["--" + name, path])
        return subprocess.run(args, capture_output=True, cwd=tmp)


class Edit(unittest.TestCase):
    def expect(self, result, expected):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), expected)
        self.assertIs(json.loads(result.stdout)["archived"], False)

    def refuse(self, *args, **kwargs):
        result = launch(*args, **kwargs)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout)
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertNotIn(b"Earlier", result.stderr)

    def test_preserve_each_project_revision(self):
        for fields in (
            {}, dict(lean_required=False),
            dict(lean_required=True, default_bus="example_rsi-1"),
            dict(lean_required=False, default_bus=None, project_kind="general"),
            dict(lean_required=True, default_bus="bound", project_kind="paper"),
            dict(lean_required=True, default_bus="bound", project_kind="foundation_library"),
        ):
            with self.subTest(fields=fields):
                doc, view, expected = fixture(**fields)
                self.expect(launch(doc, view), expected)

    def test_preserve_direction_tag_order_and_strip_projects(self):
        for fields in ({}, dict(default_bus="sample"), dict(default_bus=None)):
            doc, view, expected = fixture("direction", **fields)
            self.expect(launch(doc, view, kind="direction"), expected)
            self.refuse(doc, dict(view, tags=["typo"]), kind="direction")

    def test_no_implicit_defaults(self):
        doc, view, _ = fixture(lean_required=False, default_bus=None, project_kind="general")
        for key in view:
            with self.subTest(field=key):
                self.refuse(doc, {k: v for k, v in view.items() if k != key})
        old, legacy, _ = fixture()
        self.refuse(doc, legacy)
        self.refuse(old, view)
        self.refuse(doc, dict(view, archived=True))
        self.refuse(doc, dict(view, archived=False))
        self.refuse(doc, dict(view, project_id="other"))
        self.refuse(doc, {"detail": "not_found"})
        self.refuse(doc, dict(view, extra_setting="new"))

    def test_schema_and_record_must_match(self):
        for suffix in ("View", "Save", "Record"):
            doc, view, _ = fixture(lean_required=True, default_bus="bound")
            del doc["components"]["schemas"]["Project" + suffix]["properties"]["default_bus"]
            self.refuse(doc, view)
        doc, view, _ = fixture(unknown_field=True)
        self.refuse(doc, view)
        doc, view, _ = fixture()
        doc["components"]["schemas"]["ProjectSave"]["additionalProperties"] = True
        self.refuse(doc, view)
        doc, view, _ = fixture()
        doc["paths"]["/v1/projects/{project_id}"]["put"]["requestBody"] = {}
        self.refuse(doc, view)

    def test_bad_data_does_not_print_a_partial_put(self):
        doc, view, _ = fixture(lean_required=True, default_bus="example", project_kind="paper")
        for bad in (
            dict(position=False), dict(position=-1), dict(status="closed"),
            dict(lean_required=1), dict(default_bus=""), dict(project_kind=None),
            dict(direction_id="another/one"), dict(title=" \n "), dict(summary=3),
            dict(links=[{"url": "http://example.org", "label": "Wrong"}]),
            dict(links=[{"url": "https://example.org", "label": "X", "extra": True}]),
        ):
            self.refuse(doc, dict(view, **bad))
        self.refuse(doc, '{"body":"Earlier",' + json.dumps(view)[1:])
        self.refuse(doc, '{"project_id":')
        self.refuse(doc, dict(view, body="\ud800"))
        self.refuse(doc, dict(view, progress={"solved": float("nan")}))
        self.refuse(doc, view, body="x" * 20_001)
        self.refuse(doc, view, body="unusable\0body")

    def test_recheck_catches_even_edits_that_would_be_overwritten(self):
        doc, view, expected = fixture(lean_required=True, default_bus="bound", project_kind="paper")
        self.expect(launch(doc, view, check=dict(view, progress={"solved": 1})), expected)
        for changed in (
            dict(body="someone else's edit"), dict(links=[]), dict(lean_required=False),
            dict(default_bus=None), dict(position=0), dict(project_kind="general"),
        ):
            self.refuse(doc, view, check=dict(view, **changed))


if __name__ == "__main__":
    unittest.main()
