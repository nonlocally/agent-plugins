"""Offline exercise of the bundled nlprop command through urllib's opener boundary."""

import contextlib
import http.client
import io
import json
import os
import runpy
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

CLI = Path(__file__).resolve().parents[1] / "skills" / "compute" / "scripts" / "nlprop"
URL = "https://compute.invalid"
KEY = "nlprop_synthetic_fixture"
TOKEN = "synthetic-serverless-token"
SECRET = "never-print-this"
BASE = {"version": 1, "scope": "terminal_lease", "execution_verified": False}
MATCH = {
    **BASE, "status": "match", "reason": "same_chunks", "chunks": 2, "bytes": 3,
    "sha256": "78168cb4b85188fea0bebe6482cfb85f4644074add60801f232fa9d669078c6b",
}
EMPTY = {
    **MATCH, "chunks": 0, "bytes": 0,
    "sha256": "1a77a74df1f437d85531e0d55ac63ebfee199ebb3d9da2715baa23a613d39dbc",
}
MISMATCH = {**BASE, "status": "mismatch", "reason": "content"}
UNAVAILABLE = {**BASE, "status": "unavailable", "reason": "missing"}


class LogCheckTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        env = patch.dict(os.environ, {
            "HOME": home.name, "NLPROP_API_KEY": KEY, "PROP_SERVERLESS_ID_TOKEN": TOKEN,
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.cli = runpy.run_path(str(CLI))

    def invoke(
        self, response, job="job-2.1_xyz", *, as_json=True, code=200,
        mime="application/json", length=None, url=URL,
    ):
        if isinstance(response, Exception):
            reply = response
        else:
            body = response if isinstance(response, bytes) else json.dumps(response).encode()
            headers = http.client.HTTPMessage()
            headers["Content-Type"] = mime
            headers["Content-Length"] = str(len(body) if length is None else length)
            reply = io.BytesIO(body)
            reply.status, reply.headers = code, headers
            if code >= 300:
                reply = urllib.error.HTTPError(URL, code, SECRET, headers, reply)
        out, err = io.StringIO(), io.StringIO()
        args = ["log-check", job, "--url", url]
        if as_json:
            args.append("--json")
        http_open = patch.object(self.cli["_OPENER"], "open", side_effect=[reply])
        with http_open as opener, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = self.cli["main"](args)
        self.assertEqual(list(self.home.iterdir()), [])
        for secret in (KEY, TOKEN, SECRET):
            self.assertNotIn(secret, out.getvalue() + err.getvalue())
        self.opener = opener
        if as_json:
            self.assertEqual(err.getvalue(), "")
            return rc, json.loads(out.getvalue())
        self.assertIn("Execution is unverified", out.getvalue() + err.getvalue())
        return rc, out.getvalue(), err.getvalue()

    def assert_error(self, reason, *args, **kwargs):
        rc, result = self.invoke(*args, **kwargs)
        self.assertEqual(rc, 1)
        self.assertEqual(result, {"status": "error", "reason": reason, "execution_verified": False})

    def test_one_authenticated_get_only(self):
        self.assertEqual(self.invoke(MATCH, mime="application/json; charset=utf-8"), (0, MATCH))
        self.opener.assert_called_once()
        request = self.opener.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.full_url, URL + "/v1/jobs/job-2.1_xyz/log-check")
        self.assertIsNone(request.data)
        self.assertEqual(request.get_header("Authorization"), "Bearer " + KEY)
        self.assertEqual(request.get_header("X-serverless-authorization"), "Bearer " + TOKEN)

    def test_all_result_reasons_and_empty_sequence(self):
        self.assertEqual(self.invoke(EMPTY), (0, EMPTY))
        for reason in ("sequence", "content", "invalid_row"):
            result = {**MISMATCH, "reason": reason}
            self.assertEqual(self.invoke(result), (3, result))
        for reason in (
            "ineligible", "no_terminal_completion", "truncated", "missing",
            "ambiguous", "invalid_declaration", "wrong_lease",
        ):
            result = {**UNAVAILABLE, "reason": reason}
            self.assertEqual(self.invoke(result), (4, result))

    def test_human_output_includes_limit_on_every_outcome(self):
        for code, result in ((0, EMPTY), (3, MISMATCH), (4, UNAVAILABLE)):
            rc, out, err = self.invoke(result, as_json=False)
            self.assertEqual((rc, err), (code, ""))
            self.assertIn(result["status"], out)
            self.assertIn(result["reason"], out)
        rc, out, err = self.invoke({"error": SECRET}, code=403, as_json=False)
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("403", err)

    def test_http_and_network_failures_do_not_become_observations(self):
        for code, reason in (
            (401, "unauthorized"), (403, "forbidden"), (404, "unsupported_or_not_found"),
            (405, "unsupported"), (501, "unsupported"), (503, "http_error"),
        ):
            self.assert_error(reason, {"code": "same_chunks", "error": SECRET}, code=code)
            self.opener.assert_called_once()
        self.assert_error("network_error", urllib.error.URLError(SECRET + TOKEN))
        self.assert_error("forbidden", b"[" * 2000, code=403)
        self.assert_error("invalid_response", MATCH, code=206)
        self.assert_error("invalid_response", MATCH, mime="text/html")
        self.assert_error("invalid_response", MATCH, length=1000)

    def test_rejects_contradictions_wrong_scope_and_unknown_fields(self):
        for change in (
            {"version": True}, {"version": 1.0}, {"version": 2}, {"scope": "job"},
            {"execution_verified": True}, {"execution_verified": 0}, {"reason": "sequence"},
            {"status": []}, {"status": "success"}, {"worker": SECRET}, {"chunks": True},
            {"chunks": -1}, {"chunks": 2**63}, {"bytes": False}, {"bytes": -1},
            {"bytes": 3.0}, {"bytes": 131073}, {"chunks": 300, "bytes": 16 * 1024**2 + 1},
            {"sha256": MATCH["sha256"].upper()}, {"sha256": EMPTY["sha256"]},
            {"chunks": 0, "bytes": 0}, {"sha256": "a" * 63},
        ):
            with self.subTest(change=change):
                self.assert_error("invalid_response", {**MATCH, **change})
        for key in MATCH:
            self.assert_error("invalid_response", {k: v for k, v in MATCH.items() if k != key})
        self.assert_error("invalid_response", {**MISMATCH, "chunks": 0})
        self.assert_error("invalid_response", {**UNAVAILABLE, "reason": "sequence"})
        self.assert_error("invalid_response", {**EMPTY, "bytes": 1})

    def test_malformed_and_reflected_responses(self):
        for body in (
            [MATCH], SECRET, b"\xff", b"[" * 2000, b" " * 65536 + json.dumps(MATCH).encode(),
            b'{"execution_verified":true,' + json.dumps(MATCH)[1:].encode(),
        ):
            self.assert_error("invalid_response", body)
        os.environ["PROP_SERVERLESS_ID_TOKEN"] = MATCH["sha256"]
        self.assert_error("invalid_response", MATCH)

    def test_local_errors_make_no_request(self):
        for job in (
            "", ".", "..", "a/b", "%2F", "job?x", "job#", " x", "x\n", "a" * 129,
            KEY, TOKEN, "sk-" + SECRET, "bnty_" + SECRET, "nlm_" + SECRET,
        ):
            self.assert_error("invalid_job_id", MATCH, job)
            self.opener.assert_not_called()
        self.assert_error("configuration", MATCH, url=URL + "?token=" + SECRET)
        self.opener.assert_not_called()
        del os.environ["NLPROP_API_KEY"]
        self.assert_error("configuration", MATCH)
        self.opener.assert_not_called()


if __name__ == "__main__":
    unittest.main()
