"""A stand-in market for the script tests: records each request and answers by path.

Usage: python3 mock_market.py <port-file> <log-file>. Writes the port it bound to <port-file>,
then appends one JSON line per request (method, path, headers, body) to <log-file>.
Supports both REST (/v1/*) and Streamable HTTP MCP (/mcp/).
"""

import json
import socketserver
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _LocalServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

REVOKED_AUTH = "Bearer bnty_zzzzzzzzzzzz_zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz"
REVOKED_NLM_AUTH = "Bearer nlm_ffffffffffffffffffffffffffffffff.zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz"
NO_MARKET_SCOPE_AUTH = "Bearer nlm_55555555555555555555555555555555.ddddddddddddddddddddddddddddddddddddddddddd"
NO_SCOPE_AUTH = "Bearer nlm_22222222222222222222222222222222.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

PROJECT_SAVE_FIELDS = frozenset(
    (
        "direction_id",
        "title",
        "summary",
        "body",
        "links",
        "status",
        "position",
        "archived",
        "lean_required",
        "default_bus",
        "project_kind",
    )
)

_DEFAULT_PROGRESS = {
    "contracts": 3,
    "targets": 5,
    "solved": 2,
    "open": 3,
    "checking": 0,
    "void": 0,
    "escrow_held": 100,
    "paid_out": 50,
    "solved_7d": 1,
    "last_activity_at": "2026-10-01T00:00:00Z",
}

PROJECTS = {
    "system-rsi": {
        "project_id": "system-rsi",
        "direction_id": "autoformalization",
        "direction_title": "Autoformalization",
        "title": "System RSI",
        "summary": "Recursive self-improvement research",
        "body": "Detailed project overview.",
        "links": [{"label": "GitHub", "url": "https://github.com/nonlocally/system-rsi"}],
        "status": "active",
        "position": 2,
        "archived": False,
        "lean_required": True,
        "default_bus": "system-rsi",
        "project_kind": "paper",
        "progress": dict(_DEFAULT_PROGRESS),
        "solvers": [],
        "created_at": "2026-09-01T00:00:00Z",
        "updated_at": "2026-10-01T00:00:00Z",
    },
    "readonly-proj": {
        "project_id": "readonly-proj",
        "direction_id": "autoformalization",
        "direction_title": "Autoformalization",
        "title": "Readonly Project",
        "summary": "Owned by someone else",
        "body": "Not editable by this key.",
        "links": [],
        "status": "active",
        "position": 5,
        "archived": False,
        "lean_required": False,
        "default_bus": None,
        "project_kind": "general",
        "progress": dict(_DEFAULT_PROGRESS),
        "solvers": [],
        "created_at": "2026-09-01T00:00:00Z",
        "updated_at": "2026-10-01T00:00:00Z",
    },
    "future-schema-proj": {
        "project_id": "future-schema-proj",
        "direction_id": "autoformalization",
        "direction_title": "Autoformalization",
        "title": "Future Schema Project",
        "summary": "Has an unrecognized future server setting",
        "body": "Must not have settings reset by older clients.",
        "links": [],
        "status": "active",
        "position": 7,
        "archived": False,
        "lean_required": True,
        "default_bus": "future-bus",
        "project_kind": "paper",
        "future_setting": True,
        "progress": dict(_DEFAULT_PROGRESS),
        "solvers": [],
        "created_at": "2026-09-01T00:00:00Z",
        "updated_at": "2026-10-01T00:00:00Z",
    },
    "racy-proj": {
        "project_id": "racy-proj",
        "direction_id": "autoformalization",
        "direction_title": "Autoformalization",
        "title": "Racy Project",
        "summary": "Simulates a concurrent writer racing the first PUT",
        "body": "Tests post-PUT re-GET verification and single retry.",
        "links": [],
        "status": "active",
        "position": 9,
        "archived": False,
        "lean_required": True,
        "default_bus": "racy-bus",
        "project_kind": "paper",
        "progress": dict(_DEFAULT_PROGRESS),
        "solvers": [],
        "created_at": "2026-09-01T00:00:00Z",
        "updated_at": "2026-10-01T00:00:00Z",
    },
    "nlm-fallback-proj": {
        "project_id": "nlm-fallback-proj",
        "direction_id": "autoformalization",
        "direction_title": "Autoformalization",
        "title": "NLM Fallback Project",
        "summary": "Tests nlm_ fallback auto-linking precedence",
        "body": "Used by nl-asset auto-linking fallback tests.",
        "links": [],
        "status": "active",
        "position": 10,
        "archived": False,
        "lean_required": False,
        "default_bus": None,
        "project_kind": "general",
        "progress": dict(_DEFAULT_PROGRESS),
        "solvers": [],
        "created_at": "2026-09-01T00:00:00Z",
        "updated_at": "2026-10-01T00:00:00Z",
    },
}

RACY_PUT_COUNT = 0


class Handler(BaseHTTPRequestHandler):
    def _log(self, body: str) -> None:
        with open(sys.argv[2], "a") as log:
            log.write(
                json.dumps(
                    {
                        "method": self.command,
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": body,
                    }
                )
                + "\n"
            )

    def _send_json(self, status: int, payload: object, extra_headers: dict[str, str] | None = None) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _answer_mcp(self, body: str) -> None:
        auth = self.headers.get("Authorization")
        if auth in (REVOKED_AUTH, REVOKED_NLM_AUTH):
            self._send_json(
                401,
                {"error": {"code": "unauthorized", "message": "key revoked"}},
            )
            return
        if auth in (NO_MARKET_SCOPE_AUTH, NO_SCOPE_AUTH):
            self._send_json(
                403,
                {"error": {"code": "forbidden", "message": "API key lacks the 'market' scope"}},
            )
            return

        msg = json.loads(body) if body else {}
        method = msg.get("method")
        msg_id = msg.get("id")

        if method == "initialize":
            proto = (msg.get("params") or {}).get("protocolVersion") or "2025-03-26"
            self._send_json(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "protocolVersion": proto,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "mock-market", "version": "0.1.0"},
                    },
                },
                extra_headers={"Mcp-Session-Id": "sess_test_123"},
            )
            return

        if msg_id is None:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if method == "tools/list":
            self._send_json(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"tools": [{"name": "my_account", "description": "Account"}]},
                },
            )
            return

        if method == "tools/call":
            note = json.dumps({"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 1}})
            res = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"content": [{"type": "text", "text": '{"handle":"ada","balance":7}'}]},
                }
            )
            sse = f": keepalive\nevent: message\ndata: {note}\n\nevent: message\ndata: {res}\n\n".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(sse)))
            self.end_headers()
            self.wfile.write(sse)
            return

        self._send_json(200, {"jsonrpc": "2.0", "id": msg_id, "result": {"ok": True}})

    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode() if length else ""
        self._log(body)

        if self.path == "/mcp/":
            self._answer_mcp(body)
            return

        auth = self.headers.get("Authorization")
        if self.path == "/v1/me":
            if auth in (REVOKED_AUTH, REVOKED_NLM_AUTH):
                self._send_json(401, {"error": {"code": "unauthorized", "message": "key revoked"}})
                return
            if auth in (NO_MARKET_SCOPE_AUTH, NO_SCOPE_AUTH):
                self._send_json(
                    403,
                    {"error": {"code": "forbidden", "message": "API key lacks the 'market' scope"}},
                )
                return

        if self.path.startswith("/v1/projects/"):
            proj_id = self.path[len("/v1/projects/"):].split("?", 1)[0]
            if auth in (REVOKED_AUTH, REVOKED_NLM_AUTH):
                self._send_json(401, {"error": {"code": "unauthorized", "message": "key revoked"}})
                return
            if auth in (NO_MARKET_SCOPE_AUTH, NO_SCOPE_AUTH):
                self._send_json(
                    403,
                    {"error": {"code": "forbidden", "message": "API key lacks the 'market' scope"}},
                )
                return
            if self.command == "GET":
                if proj_id == "forbidden-proj":
                    self._send_json(403, {"error": {"code": "forbidden", "message": "Access denied"}})
                elif proj_id in PROJECTS:
                    self._send_json(200, PROJECTS[proj_id])
                else:
                    self._send_json(404, {"error": {"code": "not_found", "message": "Project not found"}})
                return
            if self.command == "PUT":
                global RACY_PUT_COUNT
                if proj_id in ("forbidden-proj", "readonly-proj"):
                    self._send_json(403, {"error": {"code": "forbidden", "message": "Only creator or editor may update project"}})
                    return
                if proj_id not in PROJECTS:
                    self._send_json(404, {"error": {"code": "not_found", "message": "Project not found"}})
                    return
                updated = json.loads(body) if body else {}
                extra = sorted(set(updated.keys()) - PROJECT_SAVE_FIELDS)
                if extra:
                    self._send_json(
                        422,
                        {"error": {"code": "invalid", "message": f"extra fields not allowed: {extra}"}},
                    )
                    return
                for req_key in ("direction_id", "title", "summary"):
                    if not updated.get(req_key):
                        self._send_json(
                            422,
                            {"error": {"code": "invalid", "message": f"missing required field: {req_key}"}},
                        )
                        return
                cur = PROJECTS[proj_id]
                # Mimic real market ProjectSave defaults for any omitted optional field.
                saved_links = list(updated.get("links", []))
                if proj_id == "racy-proj":
                    RACY_PUT_COUNT += 1
                    if RACY_PUT_COUNT == 1:
                        # Simulate a concurrent writer overwriting links right after the first PUT.
                        saved_links = [
                            {
                                "label": "Concurrent Other",
                                "url": "https://artifact.nonlocally.org/bob/other/",
                            }
                        ]
                saved = {
                    "project_id": proj_id,
                    "direction_id": updated["direction_id"],
                    "direction_title": cur.get("direction_title", "Autoformalization"),
                    "title": updated["title"],
                    "summary": updated["summary"],
                    "body": updated.get("body", ""),
                    "links": saved_links,
                    "status": updated.get("status", "active"),
                    "position": updated.get("position", 0),
                    "archived": updated.get("archived", False),
                    "lean_required": updated.get("lean_required", False),
                    "default_bus": updated.get("default_bus", None),
                    "project_kind": (
                        updated["project_kind"]
                        if updated.get("project_kind") is not None
                        else "general"
                    ),
                    "progress": cur.get("progress", dict(_DEFAULT_PROGRESS)),
                    "solvers": cur.get("solvers", []),
                    "created_at": cur.get("created_at", "2026-09-01T00:00:00Z"),
                    "updated_at": "2026-10-02T00:00:00Z",
                }
                PROJECTS[proj_id] = saved
                self._send_json(200, saved)
                return

        if self.path.startswith("/v1/missing"):
            status, payload = 404, {"error": {"code": "not_found", "message": "Not found"}}
        elif self.path == "/v1/me":
            status, payload = 200, {"handle": "ada", "account_id": "ac_test", "balance": 7}
        else:
            status, payload = 200, {"ok": True}
        self._send_json(status, payload)

    do_GET = do_POST = do_PUT = do_DELETE = _answer

    def log_message(self, *args) -> None:  # keep test output quiet
        pass


server = _LocalServer(("127.0.0.1", 0), Handler)
with open(sys.argv[1], "w") as port_file:
    port_file.write(str(server.server_address[1]))
server.serve_forever()
