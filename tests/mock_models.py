"""A stand-in mit.nonlocally.org gateway + status feed for offline script tests.

Usage: python3 mock_models.py <port-file> <log-file>. Writes the port it bound to
<port-file>, then appends one JSON line per request to <log-file>.
Supports /model-status/status.json, /v1/models, and /v1/chat/completions.
"""

from __future__ import annotations

import json
import pathlib
import socketserver
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CURRENT_VERSION = json.loads(
    (pathlib.Path(__file__).resolve().parent.parent / "plugin.json").read_text(encoding="utf-8")
)["version"]


class _LocalServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

REVOKED_API_AUTH = "Bearer nlm_ffffffffffffffffffffffffffffffff.zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz"
NON_INFERENCE_API_AUTH = "Bearer nlm_55555555555555555555555555555555.ddddddddddddddddddddddddddddddddddddddddddd"
EMPTY_MODELS_API_AUTH = "Bearer nlm_77777777777777777777777777777777.fffffffffffffffffffffffffffffffffffffffffff"


class Handler(BaseHTTPRequestHandler):
    def _log(self, body: str) -> None:
        with open(sys.argv[2], "a", encoding="utf-8") as log:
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
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8", errors="replace") if length else ""
        self._log(body)

        if self.path == "/update/newer.json":
            self._send_json(200, {"name": "nonlocally", "version": "9.9.9"})
            return
        if self.path == "/update/current.json":
            self._send_json(200, {"name": "nonlocally", "version": CURRENT_VERSION})
            return
        if self.path == "/update/redirect.json":
            self._send_json(302, {"error": "redirect"}, extra_headers={"Location": "https://evil.example.com/plugin.json"})
            return
        if self.path == "/update/redirect-loopback.json":
            self._send_json(302, {"error": "redirect"}, extra_headers={"Location": "/update/newer.json"})
            return
        if self.path == "/update/evil-ver.json":
            self._send_json(200, {"name": "nonlocally", "version": "9.9.9\x1b[31mBOOM"})
            return
        if self.path == "/update/huge-ver.json":
            self._send_json(200, {"name": "nonlocally", "version": ("9" * 5000) + ".0.0"})
            return
        if self.path == "/update/oversized.json":
            self._send_json(200, {"name": "nonlocally", "version": "9.9.9", "pad": "x" * 70000})
            return
        if self.path == "/update/error.json":
            self._send_json(500, {"error": "boom"})
            return

        if self.path == "/model-status/status.json":
            self._send_json(
                200,
                {
                    "generated_at": "2026-12-06T03:50:00+00:00",
                    "models": [
                        {"id": "glm", "hosting": "OpenRouter ZDR", "status": "operational", "response_seconds": 3.2},
                        {
                            "id": "deepseek-v4-1-flash",
                            "hosting": "OpenRouter ZDR",
                            "status": "operational",
                            "response_seconds": 4.1,
                        },
                        {
                            "id": "kimi-k3-1-pro",
                            "hosting": "OpenRouter ZDR",
                            "status": "operational",
                            "response_seconds": 5.5,
                        },
                        {
                            "id": "atarray-scientist-v2",
                            "hosting": "AICR",
                            "status": "operational",
                            "response_seconds": 2.1,
                        },
                    ],
                    "components": [
                        {"id": "website", "name": "Website", "group": "website", "status": "operational", "reason": "responding"},
                        {"id": "api-gateway", "name": "API gateway", "group": "api", "status": "operational", "reason": "responding"},
                        {"id": "api-chat-completions", "name": "Chat Completions", "group": "api", "status": "operational", "reason": "responding"},
                        {"id": "api-messages", "name": "Messages", "group": "api", "status": "operational", "reason": "responding"},
                        {"id": "api-responses", "name": "Responses", "group": "api", "status": "operational", "reason": "responding"},
                    ],
                },
            )
            return

        auth = self.headers.get("Authorization")
        if auth == REVOKED_API_AUTH:
            self._send_json(401, {"error": {"message": "Model access denied"}})
            return

        if self.path == "/v1/models":
            if auth == NON_INFERENCE_API_AUTH:
                self._send_json(403, {"error": {"message": "Inference not enabled on this credential"}})
                return
            if auth == EMPTY_MODELS_API_AUTH:
                self._send_json(200, {"object": "list", "data": []})
                return
            if not auth or not auth.startswith("Bearer nlm_"):
                self._send_json(401, {"error": {"message": "A named inference credential is required"}})
                return
            self._send_json(
                200,
                {
                    "object": "list",
                    "data": [
                        {"id": "glm"},
                        {"id": "deepseek-v4.1-flash"},
                        {"id": "inkling-2-mini"},
                        {"id": "atarray-scientist-v2"},
                    ],
                },
            )
            return

        if self.path == "/v1/chat/completions":
            if not auth or not auth.startswith("Bearer nlm_"):
                self._send_json(401, {"error": {"message": "A named inference credential is required"}})
                return
            req = json.loads(body) if body else {}
            model = req.get("model", "")
            if model == "forbidden-model":
                self._send_json(403, {"error": {"message": "Model access denied"}})
                return
            if model == "capped-user":
                self._send_json(429, {"error": {"message": "Daily cap reached"}}, extra_headers={"Retry-After": "120"})
                return
            if model == "capped-site":
                self._send_json(503, {"error": {"message": "Site cap reached"}}, extra_headers={"Retry-After": "2"})
                return
            messages = req.get("messages") or []
            user_msg = messages[-1]["content"] if messages else ""
            if isinstance(user_msg, list):
                has_img = any(p.get("type") == "image_url" for p in user_msg if isinstance(p, dict))
                text_parts = [p.get("text", "") for p in user_msg if isinstance(p, dict) and p.get("type") == "text"]
                reply = f"VISION({has_img}): {' '.join(text_parts)}"
            else:
                reply = f"ECHO[{model}]: {user_msg}"
            self._send_json(
                200,
                {
                    "id": "chatcmpl_test",
                    "model": f"upstream/{model}",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": reply}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                },
                extra_headers={"X-Model-Access-Served-By": "openrouter"},
            )
            return

        self._send_json(404, {"error": {"message": "Not found"}})

    do_GET = do_POST = _answer

    def log_message(self, *args) -> None:
        pass


server = _LocalServer(("127.0.0.1", 0), Handler)
with open(sys.argv[1], "w", encoding="utf-8") as port_file:
    port_file.write(str(server.server_address[1]))
server.serve_forever()
