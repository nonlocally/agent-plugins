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

PROJECTS = {
    "system-rsi": {
        "id": "system-rsi",
        "direction_id": "autoformalization",
        "title": "System RSI",
        "summary": "Recursive self-improvement research",
        "body": "Detailed project overview.",
        "links": [{"label": "GitHub", "url": "https://github.com/nonlocally/system-rsi"}],
        "status": "active",
        "position": 2,
        "archived": False,
    },
    "readonly-proj": {
        "id": "readonly-proj",
        "direction_id": "autoformalization",
        "title": "Readonly Project",
        "summary": "Owned by someone else",
        "body": "Not editable by this key.",
        "links": [],
        "status": "active",
        "position": 5,
        "archived": False,
    },
}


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
        if self.headers.get("Authorization") == REVOKED_AUTH:
            self._send_json(
                401,
                {"error": {"code": "unauthorized", "message": "key revoked"}},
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

        if self.path == "/v1/me" and self.headers.get("Authorization") == REVOKED_AUTH:
            self._send_json(401, {"error": {"code": "unauthorized", "message": "key revoked"}})
            return

        if self.path.startswith("/v1/projects/"):
            proj_id = self.path[len("/v1/projects/"):].split("?", 1)[0]
            if self.headers.get("Authorization") == REVOKED_AUTH:
                self._send_json(401, {"error": {"code": "unauthorized", "message": "key revoked"}})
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
                if proj_id in ("forbidden-proj", "readonly-proj"):
                    self._send_json(403, {"error": {"code": "forbidden", "message": "Only creator or editor may update project"}})
                    return
                if proj_id not in PROJECTS:
                    self._send_json(404, {"error": {"code": "not_found", "message": "Project not found"}})
                    return
                updated = json.loads(body) if body else {}
                PROJECTS[proj_id] = {"id": proj_id, **updated}
                self._send_json(200, PROJECTS[proj_id])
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
