"""Loopback-only login/profile parity and credential routing checks for nlprop-api."""
import json
import os
from pathlib import Path
import secrets
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer


SCRIPTS = Path(__file__).resolve().parents[1] / "skills/compute/scripts"


class LocalServer(HTTPServer):
    def server_bind(self):
        # No reverse DNS lookup.
        socketserver.TCPServer.server_bind(self)


class ControlPlane(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        handle = self.server.accounts.get(self.headers.get("Authorization"))
        iam = self.headers.get("X-Serverless-Authorization") == self.server.iam
        self.server.calls.append((self.path, handle, iam))
        if not handle:
            code, payload = 401, {"error": "unauthorized"}
        elif self.path == "/v1/whoami":
            code, payload = 200, {"handle": handle, "scopes": []}
        elif self.path.startswith("/v1/jobs?"):
            code, payload = 200, {"jobs": [{"job_id": f"job_{i}"} for i in range(20)]}
        elif self.path == "/v1/jobs/earlier":
            code, payload = 200, {"job_id": "earlier", "state": "completed"}
        else:
            code, payload = 404, {"error": "not_found"}
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())


class ConfigTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.keys = {name: "nlprop_" + secrets.token_hex(18) for name in ("saved", "json", "env")}
        self.iam = secrets.token_hex(24)
        self.first, self.second = self.start_server(), self.start_server()
        self.bin = self.home / "bin"
        self.bin.mkdir()
        # Even the unfixed wrapper must never contact a non-loopback URL during these tests.
        curl = self.bin / "curl"
        curl.write_text(f"""#!{sys.executable}
import os,sys
allowed = {self.first.origin!r} + "/", {self.second.origin!r} + "/"
if not sys.argv[-1].startswith(allowed) or any("Bearer " in a or "nlprop_" in a for a in sys.argv[1:]):
    sys.exit(89)
os.execv({shutil.which("curl")!r}, sys.argv)
""")
        curl.chmod(0o700)
        self.env = {
            "HOME": str(self.home), "NO_PROXY": "*", "PYTHONDONTWRITEBYTECODE": "1",
            "PATH": os.pathsep.join([str(self.bin), str(Path(sys.executable).parent), "/usr/bin", "/bin"]),
        }

    def start_server(self):
        server = LocalServer(("127.0.0.1", 0), ControlPlane)
        server.origin = f"http://127.0.0.1:{server.server_address[1]}"
        server.accounts = {"Bearer " + key: user for user, key in self.keys.items()}
        server.iam = "Bearer " + self.iam
        server.calls = []
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 1)
        self.addCleanup(server.shutdown)
        return server

    def command(self, *argv, stdin="", fail=False, **env):
        result = subprocess.run([SCRIPTS / argv[0], *argv[1:]], cwd=self.home, env={**self.env, **env},
                                input=stdin, text=True, capture_output=True, timeout=8)
        self.assertTrue(all(v not in result.stderr + result.stdout for v in (*self.keys.values(), self.iam)))
        if fail:
            self.assertIn(result.returncode, (1, 2))
            return
        self.assertEqual(result.returncode, 0)
        return json.loads(result.stdout)

    def login(self, server, account, **env):
        result = self.command("nlprop", "login", "--url", server.origin, "--key-stdin", "--json",
                              stdin=self.keys[account] + "\n", **env)
        self.assertEqual(result["whoami"]["handle"], account)

    def parity(self, account, **env):
        cli = self.command("nlprop", "whoami", "--json", **env)
        self.assertEqual(cli["handle"], account)
        self.assertEqual(self.command("nlprop-api", "GET", "/v1/whoami", **env), cli)

    def test_explicit_config_login(self):
        env = {"NLPROP_CONFIG_PATH": str(self.home / "profile with spaces/config.json")}
        self.login(self.first, "json", **env)
        self.parity("json", **env)
        self.assertEqual(len(self.first.calls), 3)

    def test_legacy_json_and_xdg(self):
        xdg = self.home / "config with spaces"
        profile = xdg / "nlprop/config.json"
        profile.parent.mkdir(parents=True)
        profile.write_text(json.dumps({"url": self.first.origin, "api_key": self.keys["json"]}))
        self.parity("json", XDG_CONFIG_HOME=str(xdg))

    def test_saved_url_and_profile_precedence(self):
        self.login(self.first, "saved")
        profile = str(self.home / ".config/nlprop/config.json")
        self.login(self.second, "json", NLPROP_CONFIG_PATH=profile)
        self.parity("saved")
        self.parity("json", NLPROP_CONFIG_PATH=profile)
        self.assertEqual([c[1] for c in self.first.calls], ["saved"] * 3)
        self.assertEqual([c[1] for c in self.second.calls], ["json"] * 3)

    def test_env_and_iam(self):
        self.login(self.first, "saved")
        self.parity("env", NLPROP_API_KEY=self.keys["env"], NLPROP_URL=self.second.origin,
                    PROP_SERVERLESS_ID_TOKEN=self.iam)
        self.assertEqual(self.second.calls, [("/v1/whoami", "env", True)] * 2)

    def test_existing_url_precedence_with_explicit_key(self):
        # Keep the established URL override order of each command.
        options = dict(NLPROP_API_KEY=self.keys["env"], NLPROP_URL=self.first.origin,
                       PROPAGATOR_URL=self.second.origin)
        self.command("nlprop", "whoami", "--json", **options)
        self.command("nlprop-api", "GET", "/v1/whoami", **options)
        self.assertEqual(self.first.calls, [("/v1/whoami", "env", False)])
        self.assertEqual(self.second.calls, self.first.calls)

    def test_reject_unexpected_origin_and_partial_profiles(self):
        self.login(self.first, "saved")
        call = ("nlprop-api", "GET", "/v1/whoami")
        self.command(*call, fail=True, PROPAGATOR_URL=self.second.origin)
        profile = self.home / "partial.json"
        for raw in ("{", json.dumps({"url": self.second.origin}), json.dumps({"api_key": "bad"}),
                    json.dumps({"api_key": self.keys["json"]})):
            profile.write_text(raw)
            self.command(*call, fail=True, NLPROP_CONFIG_PATH=str(profile))
        self.assertFalse(self.second.calls)
        self.assertEqual(len(self.first.calls), 1)

    def test_plain_shell_fallback(self):
        self.login(self.first, "saved")
        for cmd in ("tr", "sed", "grep", "cat"):
            (self.bin / cmd).symlink_to(shutil.which(cmd))
        self.assertFalse(shutil.which("python3", path=str(self.bin)))
        args = ("nlprop-api", "GET", "/v1/whoami")
        self.assertEqual(self.command(*args, PATH=str(self.bin))["handle"], "saved")
        self.command(*args, PATH=str(self.bin), PROPAGATOR_URL=self.second.origin, fail=True)
        self.assertFalse(self.second.calls)
        self.command(*args, PATH=str(self.bin), NLPROP_CONFIG_PATH="config.json", fail=True)
        self.assertEqual(len(self.first.calls), 2)
        result = self.command(*args, PATH=str(self.bin), NLPROP_API_KEY=self.keys["env"],
                              NLPROP_URL=self.second.origin)
        self.assertEqual(result["handle"], "env")

    def test_exact_status_outside_ps_page(self):
        self.login(self.first, "saved")
        page = self.command("nlprop", "ps", "--json")
        self.assertEqual(len(page), 20)
        self.assertNotIn("earlier", [job["job_id"] for job in page])
        status = self.command("nlprop-api", "GET", "/v1/jobs/earlier")
        self.assertEqual(status, {"job_id": "earlier", "state": "completed"})


if __name__ == "__main__":
    unittest.main()
