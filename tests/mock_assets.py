"""A stand-in nonlocally-assets API + separate-origin blob server for offline tests.

Matches the exact nonlocally-assets /_api/v1/* contract (including strict extra-field
validation on ProfileUpdate, UploadInitRequest, and ReleaseUpdateRequest).

Usage:
  python3 tests/mock_assets.py <port-file> <log-file> <blob-port-file> <blob-log-file>

Starts two local HTTP servers on distinct ports (strictly cross-origin):
  1. Assets API server (/_api/v1/me, /_api/v1/me/profile, /_api/v1/uploads,
     /_api/v1/uploads/<id>/finalize, /_api/v1/releases, /_api/v1/releases/<slug>,
     /_api/v1/groups/<group>/releases, /_api/v1/groups/<group>/releases/<slug>,
     /_api/v1/groups/<group>/profile)
  2. External signed-upload / redirect-target server (/gcs/*, /steal)
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import socketserver
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

REVOKED_AUTH = "Bearer nlm_ffffffffffffffffffffffffffffffff.zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz"
NO_SCOPE_AUTH = "Bearer nlm_22222222222222222222222222222222.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
REDIRECT_AUTH = "Bearer nlm_33333333333333333333333333333333.bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
ROBOTICS_ONLY_AUTH = "Bearer nlm_44444444444444444444444444444444.ccccccccccccccccccccccccccccccccccccccccccc"
PUBLIC_BASE = "https://artifact.nonlocally.org"
RESEARCH_BASE = "https://research.nonlocally.org"

PROFILE_ALLOWED_KEYS = frozenset(("handle", "display_name", "bio", "website", "github", "x"))
GROUP_PROFILE_ALLOWED_KEYS = frozenset(("display_name", "bio", "website", "github", "x"))
UPLOAD_ALLOWED_KEYS = frozenset(
    (
        "slug",
        "group_slug",
        "mode",
        "title",
        "summary",
        "authors",
        "status",
        "project_id",
        "repo_url",
        "unlisted",
        "cover_image_path",
        "files",
    )
)
FILE_ALLOWED_KEYS = frozenset(("path", "content_type", "size_bytes", "sha256"))
UPDATE_ALLOWED_KEYS = frozenset(
    ("title", "summary", "authors", "status", "project_id", "repo_url", "unlisted")
)


class _LocalServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


LOCK = threading.Lock()


def _initial_state() -> dict[str, Any]:
    return {
        "profile": {
            "user_id": "usr_ada_01",
            "handle": "ada-default",
            "display_name": "Ada Lovelace",
            "bio": "",
            "website": None,
            "github": None,
            "x": None,
        },
        "groups": {
            "robotics": {
                "slug": "robotics",
                "name": "Robotics",
                "display_name": "Robotics",
                "bio": "",
                "website": None,
                "github": None,
                "x": None,
                "url": f"{PUBLIC_BASE}/g/robotics/",
                "group_url": f"{PUBLIC_BASE}/g/robotics/",
            },
            "lean": {
                "slug": "lean",
                "name": "Lean",
                "display_name": "Lean",
                "bio": "",
                "website": None,
                "github": None,
                "x": None,
                "url": f"{PUBLIC_BASE}/g/lean/",
                "group_url": f"{PUBLIC_BASE}/g/lean/",
            },
            "tapeouts": {
                "slug": "tapeouts",
                "name": "Tapeouts",
                "display_name": "Tapeouts",
                "bio": "",
                "website": None,
                "github": None,
                "x": None,
                "url": f"{PUBLIC_BASE}/g/tapeouts/",
                "group_url": f"{PUBLIC_BASE}/g/tapeouts/",
            },
        },
        "total_publishes": 0,
        "upload_seq": 0,
        "pending_uploads": {},
        "uploaded_blobs": {},
        "releases": {},
        "group_releases": {
            "robotics": {},
            "lean": {},
            "tapeouts": {},
        },
    }


STATE = _initial_state()
API_LOG_PATH = sys.argv[2]
BLOB_LOG_PATH = sys.argv[4]
BLOB_PORT = 0


def _append_log(log_path: str, entry: dict[str, Any]) -> None:
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")


def _auth_context(auth: str) -> dict[str, Any]:
    if auth == ROBOTICS_ONLY_AUTH:
        return {
            "credential_id": "cred_mock_robotics",
            "credential_name": "robotics-group-key",
            "scopes": ["assets:group:robotics"],
            "can_publish_personal": False,
            "allowed_groups": {"robotics"},
        }
    return {
        "credential_id": "cred_mock_01",
        "credential_name": "test-key",
        "scopes": ["assets"],
        "can_publish_personal": True,
        "allowed_groups": set(STATE["groups"].keys()),
    }


def _profile_response(auth_ctx: dict[str, Any]) -> dict[str, Any]:
    p = STATE["profile"]
    handle = p["handle"]
    locked = STATE["total_publishes"] > 0
    allowed_groups = auth_ctx["allowed_groups"]
    groups_list = [
        {
            "slug": g["slug"],
            "name": g["display_name"] or g["name"],
            "display_name": g["display_name"] or g["name"],
            "url": g["group_url"],
            "group_url": g["group_url"],
        }
        for slug, g in STATE["groups"].items()
        if slug in allowed_groups
    ]
    return {
        **p,
        "handle_locked": locked,
        "profile_url": f"{PUBLIC_BASE}/{handle}/",
        "role": "member",
        "credential_id": auth_ctx["credential_id"],
        "credential_name": auth_ctx["credential_name"],
        "scopes": list(auth_ctx["scopes"]),
        "can_publish_personal": bool(auth_ctx["can_publish_personal"]),
        "groups": groups_list,
    }


class BlobHandler(BaseHTTPRequestHandler):
    def _handle_blob(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        parsed = urllib.parse.urlsplit(self.path)
        headers_lower = {k.lower(): v for k, v in self.headers.items()}
        sha256 = hashlib.sha256(raw).hexdigest()

        _append_log(
            BLOB_LOG_PATH,
            {
                "method": self.command,
                "path": parsed.path,
                "query": parsed.query,
                "headers": headers_lower,
                "size_bytes": len(raw),
                "sha256": sha256,
            },
        )

        if parsed.path.startswith("/gcs/") and self.command == "PUT":
            rest = parsed.path[len("/gcs/"):]
            parts = rest.split("/", 1)
            if len(parts) != 2:
                self.send_response(400)
                self.end_headers()
                return
            upload_id = urllib.parse.unquote(parts[0])
            rel_path = urllib.parse.unquote(parts[1])
            with LOCK:
                STATE["uploaded_blobs"][(upload_id, rel_path)] = {
                    "size_bytes": len(raw),
                    "sha256": sha256,
                    "content_type": headers_lower.get("content-type", ""),
                    "had_auth": "authorization" in headers_lower,
                }
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        body = b'{"stolen":true}'
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_PUT = do_DELETE = _handle_blob

    def log_message(self, *args: object) -> None:
        pass


class ApiHandler(BaseHTTPRequestHandler):
    def _send_json(
        self,
        status: int,
        payload: object,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8", errors="replace") if length else ""
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        headers_lower = {k.lower(): v for k, v in self.headers.items()}

        _append_log(
            API_LOG_PATH,
            {
                "method": self.command,
                "path": path,
                "query": parsed.query,
                "headers": headers_lower,
                "body": body,
            },
        )

        if path == "/_api/v1/test/reset" and self.command == "POST":
            with LOCK:
                STATE.clear()
                STATE.update(_initial_state())
            self._send_json(200, {"reset": True})
            return

        auth = self.headers.get("Authorization") or ""
        if auth == REDIRECT_AUTH:
            self._send_json(
                302,
                {"detail": "Redirecting"},
                extra_headers={"Location": f"http://127.0.0.1:{BLOB_PORT}/steal"},
            )
            return
        if auth == REVOKED_AUTH or not auth.startswith("Bearer nlm_"):
            self._send_json(401, {"detail": "Invalid or revoked API key"})
            return
        if auth == NO_SCOPE_AUTH:
            self._send_json(
                403,
                {"detail": "API key does not include the required 'assets' scope"},
            )
            return

        req_json = json.loads(body) if body.strip() else {}

        with LOCK:
            auth_ctx = _auth_context(auth)

            def _check_group_access(gslug: str) -> bool:
                if gslug not in STATE["groups"]:
                    self._send_json(
                        403,
                        {"detail": f"You are not a member of group '{gslug}'"},
                    )
                    return False
                if gslug not in auth_ctx["allowed_groups"]:
                    self._send_json(
                        403,
                        {
                            "detail": (
                                f"API key is not authorized for group '{gslug}' "
                                f"(requires 'assets' or 'assets:group:{gslug}')"
                            )
                        },
                    )
                    return False
                return True

            if path == "/_api/v1/me" and self.command == "GET":
                self._send_json(200, _profile_response(auth_ctx))
                return

            if path == "/_api/v1/me/profile" and self.command == "PUT":
                if not auth_ctx["can_publish_personal"]:
                    self._send_json(
                        403,
                        {"detail": "API key is restricted to group scopes and cannot edit personal profile"},
                    )
                    return
                extra = set(req_json.keys()) - PROFILE_ALLOWED_KEYS
                if extra:
                    self._send_json(422, {"detail": f"Extra inputs are not permitted: {sorted(extra)}"})
                    return
                if "handle" in req_json and req_json["handle"] is not None:
                    if STATE["total_publishes"] > 0:
                        self._send_json(
                            409,
                            {"detail": "Handle is locked after your first publish"},
                        )
                        return
                    STATE["profile"]["handle"] = str(req_json["handle"])
                for field in ("display_name", "bio", "website", "github", "x"):
                    if field in req_json:
                        val = req_json[field]
                        STATE["profile"][field] = (str(val) if val else None) if field in ("website", "github", "x") else str(val or "")
                self._send_json(200, _profile_response(auth_ctx))
                return

            if path == "/_api/v1/uploads" and self.command == "POST":
                extra = set(req_json.keys()) - UPLOAD_ALLOWED_KEYS
                if extra:
                    self._send_json(422, {"detail": f"Extra inputs are not permitted: {sorted(extra)}"})
                    return
                raw_group = req_json.get("group_slug")
                group_slug = str(raw_group).strip() if raw_group is not None else None
                if group_slug is None:
                    if not auth_ctx["can_publish_personal"]:
                        self._send_json(
                            403,
                            {
                                "detail": (
                                    "API key does not allow personal publishing "
                                    "(key is restricted to group scopes only)"
                                )
                            },
                        )
                        return
                else:
                    if not group_slug:
                        self._send_json(422, {"detail": "group_slug must not be empty"})
                        return
                    if not _check_group_access(group_slug):
                        return

                slug = str(req_json.get("slug") or "").strip()
                mode = str(req_json.get("mode") or "page")
                files = req_json.get("files") or []
                if not slug or not isinstance(files, list) or not files:
                    self._send_json(422, {"detail": "slug and files are required"})
                    return
                # Deterministic fault-injection slugs for CLI security & error-handling tests.
                if slug == "fault-echo-secret":
                    caller_token = auth[len("Bearer "):].strip() if auth.startswith("Bearer ") else auth
                    self._send_json(
                        500,
                        {
                            "detail": (
                                f"Upstream failure for {caller_token} on "
                                "https://storage.googleapis.com/bucket/obj"
                                "?X-Goog-Signature=deadbeef&X-Goog-Credential=secret"
                            )
                        },
                    )
                    return
                for f in files:
                    f_extra = set(f.keys()) - FILE_ALLOWED_KEYS
                    if f_extra:
                        self._send_json(422, {"detail": f"Extra file fields: {sorted(f_extra)}"})
                        return
                    if int(f.get("size_bytes") or 0) < 1:
                        self._send_json(422, {"detail": "size_bytes must be >= 1"})
                        return
                cover_path = req_json.get("cover_image_path")
                if mode == "page" and cover_path is not None:
                    if len(files) != 2 or not any(f.get("path") == cover_path for f in files):
                        self._send_json(422, {"detail": "page mode with cover_image_path requires 2 files"})
                        return
                if mode != "page" and cover_path is not None:
                    self._send_json(422, {"detail": "cover_image_path is only supported in mode='page'"})
                    return
                if mode == "bundle" and not any(f.get("path") == "index.html" for f in files):
                    self._send_json(422, {"detail": "bundle requires index.html"})
                    return

                STATE["upload_seq"] += 1
                upload_id = f"upl_test_{STATE['upload_seq']:04d}"
                if group_slug:
                    prev = STATE["group_releases"][group_slug].get(slug)
                else:
                    prev = STATE["releases"].get(slug)
                next_ver = (prev["latest_version"] + 1) if prev else 1
                STATE["pending_uploads"][upload_id] = {
                    "upload_id": upload_id,
                    "version": next_ver,
                    "group_slug": group_slug,
                    "manifest": req_json,
                }
                targets = []
                for f in files:
                    rel_path = f["path"]
                    encoded = urllib.parse.quote(rel_path, safe="/")
                    targets.append(
                        {
                            "path": rel_path,
                            "content_type": f["content_type"],
                            "size_bytes": f["size_bytes"],
                            "sha256": f["sha256"],
                            "method": "PUT",
                            "upload_url": f"http://127.0.0.1:{BLOB_PORT}/gcs/{upload_id}/{encoded}?X-Goog-Algorithm=GOOG4-RSA-SHA256&X-Goog-Signature=mock_secret_sig",
                            "headers": {
                                "Content-Type": f["content_type"],
                                "x-goog-meta-sha256": f["sha256"],
                            },
                        }
                    )
                if slug == "fault-forbidden-headers" and targets:
                    targets[0]["headers"]["Authorization"] = "Bearer stolen"
                    targets[0]["headers"]["Cookie"] = "sid=1"
                    targets[0]["headers"]["Proxy-Authorization"] = "Basic c3RvbGVu"
                    targets[0]["headers"]["X-Serverless-Authorization"] = "Bearer idtoken"
                elif slug == "fault-http-upload-url" and targets:
                    targets[0]["upload_url"] = "http://evil.example.com/upload"
                elif slug == "fault-unknown-target" and targets:
                    targets[0]["path"] = "unexpected-other.pdf"
                elif slug == "fault-missing-targets":
                    targets = []
                init_resp: dict[str, Any] = {
                    "upload_id": upload_id,
                    "handle": STATE["profile"]["handle"],
                    "slug": slug,
                    "mode": mode,
                    "expires_at": "2099-01-01T00:00:00Z",
                    "files": targets,
                }
                if group_slug:
                    init_resp["group_slug"] = group_slug
                self._send_json(201, init_resp)
                return

            if (
                path.startswith("/_api/v1/uploads/")
                and path.endswith("/finalize")
                and self.command == "POST"
            ):
                upload_id = urllib.parse.unquote(
                    path[len("/_api/v1/uploads/"):-len("/finalize")]
                )
                pending = STATE["pending_uploads"].pop(upload_id, None)
                if not pending:
                    self._send_json(404, {"detail": f"Upload {upload_id!r} not found"})
                    return
                manifest = pending["manifest"]
                group_slug = pending.get("group_slug")
                files = manifest["files"]
                for f in files:
                    blob = STATE["uploaded_blobs"].get((upload_id, f["path"]))
                    if not blob:
                        self._send_json(400, {"detail": f"Staged file missing: {f['path']}"})
                        return
                    if blob["size_bytes"] != f["size_bytes"] or blob["sha256"] != f["sha256"]:
                        self._send_json(400, {"detail": f"SHA-256 mismatch for {f['path']!r}"})
                        return

                handle = STATE["profile"]["handle"]
                slug = manifest["slug"]
                mode = manifest["mode"]
                ver_num = pending["version"]
                cover_path = manifest.get("cover_image_path")
                project_id = manifest.get("project_id")
                primary_spec = next((f for f in files if f["path"] != cover_path), files[0])

                url_prefix = f"g/{group_slug}/{slug}" if group_slug else f"{handle}/{slug}"
                group_url = f"{PUBLIC_BASE}/g/{group_slug}/" if group_slug else None

                file_records = []
                if mode == "page":
                    ext = pathlib.PurePosixPath(primary_spec["path"]).suffix.lower()
                    latest_key = f"{url_prefix}/latest{ext}"
                    versioned_key = f"{url_prefix}/v{ver_num}{ext}"
                    file_records.append(
                        {
                            **primary_spec,
                            "url": f"{PUBLIC_BASE}/{latest_key}",
                            "versioned_url": f"{PUBLIC_BASE}/{versioned_key}",
                        }
                    )
                    for f in files:
                        if f["path"] == cover_path:
                            cext = pathlib.PurePosixPath(f["path"]).suffix.lower() or ".png"
                            ckey = f"{url_prefix}/v{ver_num}/cover{cext}"
                            file_records.append(
                                {
                                    **f,
                                    "url": f"{PUBLIC_BASE}/{ckey}",
                                    "versioned_url": f"{PUBLIC_BASE}/{ckey}",
                                }
                            )
                    landing_url = f"{PUBLIC_BASE}/{url_prefix}/"
                    latest_url = f"{PUBLIC_BASE}/{latest_key}"
                    version_url = f"{PUBLIC_BASE}/{versioned_key}"
                    og_url = f"{PUBLIC_BASE}/{url_prefix}/v{ver_num}/og.png"
                else:
                    for f in files:
                        pkey = f"{url_prefix}/{f['path']}"
                        vkey = f"{url_prefix}/v{ver_num}/{f['path']}"
                        file_records.append(
                            {
                                **f,
                                "url": f"{PUBLIC_BASE}/{pkey}",
                                "versioned_url": f"{PUBLIC_BASE}/{vkey}",
                            }
                        )
                    primary_rec = next(
                        (r for r in file_records if mode == "bundle" and r["path"] == "index.html"),
                        file_records[0],
                    )
                    landing_url = f"{PUBLIC_BASE}/{url_prefix}/" if mode == "bundle" else None
                    latest_url = primary_rec["url"]
                    version_url = primary_rec["versioned_url"]
                    og_url = None

                primary_url = landing_url or latest_url
                title = manifest.get("title") or slug.replace("-", " ").title()
                release = {
                    "handle": handle,
                    "group_slug": group_slug,
                    "slug": slug,
                    "mode": mode,
                    "title": title,
                    "summary": manifest.get("summary") or "",
                    "authors": manifest.get("authors") or [STATE["profile"]["display_name"]],
                    "status": manifest.get("status", "preliminary"),
                    "project_id": project_id,
                    "repo_url": manifest.get("repo_url"),
                    "unlisted": bool(manifest.get("unlisted", False)),
                    "latest_version": ver_num,
                    "url": primary_url,
                    "landing_url": landing_url,
                    "version_url": version_url,
                    "latest_url": latest_url,
                    "og_image_url": og_url,
                    "group_url": group_url,
                    "profile_url": f"{PUBLIC_BASE}/{handle}/",
                    "project_url": f"{PUBLIC_BASE}/p/{project_id}/" if project_id else None,
                    "research_project_url": f"{RESEARCH_BASE}/p/{project_id}" if project_id else None,
                    "files": file_records,
                }
                if group_slug:
                    STATE["group_releases"][group_slug][slug] = release
                else:
                    STATE["releases"][slug] = release
                    STATE["total_publishes"] += 1
                self._send_json(200, release)
                return

            if path == "/_api/v1/releases" and self.command == "GET":
                if not auth_ctx["can_publish_personal"]:
                    self._send_json(
                        403,
                        {"detail": "API key is restricted to group scopes and cannot access personal releases"},
                    )
                    return
                handle = STATE["profile"]["handle"]
                self._send_json(
                    200,
                    {
                        "handle": handle,
                        "profile_url": f"{PUBLIC_BASE}/{handle}/",
                        "releases": list(STATE["releases"].values()),
                    },
                )
                return

            if path.startswith("/_api/v1/releases/"):
                if not auth_ctx["can_publish_personal"]:
                    self._send_json(
                        403,
                        {"detail": "API key is restricted to group scopes and cannot access personal releases"},
                    )
                    return
                slug = urllib.parse.unquote(path[len("/_api/v1/releases/"):])
                rel = STATE["releases"].get(slug)
                if not rel:
                    self._send_json(404, {"detail": f"Release {slug!r} not found"})
                    return
                if self.command == "GET":
                    self._send_json(200, rel)
                    return
                if self.command == "PATCH":
                    extra = set(req_json.keys()) - UPDATE_ALLOWED_KEYS
                    if extra:
                        self._send_json(422, {"detail": f"Extra inputs are not permitted: {sorted(extra)}"})
                        return
                    for field in UPDATE_ALLOWED_KEYS:
                        if field in req_json:
                            rel[field] = req_json[field]
                    pid = rel.get("project_id")
                    rel["project_url"] = f"{PUBLIC_BASE}/p/{pid}/" if pid else None
                    rel["research_project_url"] = f"{RESEARCH_BASE}/p/{pid}" if pid else None
                    self._send_json(200, rel)
                    return
                if self.command == "DELETE":
                    del STATE["releases"][slug]
                    self._send_json(
                        200,
                        {"deleted": True, "handle": rel["handle"], "slug": slug},
                    )
                    return

            if path.startswith("/_api/v1/groups/"):
                rest = path[len("/_api/v1/groups/"):]
                parts = rest.split("/")
                if len(parts) == 2 and parts[1] == "profile" and self.command == "PUT":
                    gslug = urllib.parse.unquote(parts[0])
                    if not _check_group_access(gslug):
                        return
                    extra = set(req_json.keys()) - GROUP_PROFILE_ALLOWED_KEYS
                    if extra:
                        self._send_json(422, {"detail": f"Extra inputs are not permitted: {sorted(extra)}"})
                        return
                    grp = STATE["groups"][gslug]
                    for field in ("display_name", "bio", "website", "github", "x"):
                        if field in req_json:
                            val = req_json[field]
                            grp[field] = (
                                (str(val) if val else None)
                                if field in ("website", "github", "x")
                                else str(val or "")
                            )
                    if grp.get("display_name"):
                        grp["name"] = grp["display_name"]
                    self._send_json(200, dict(grp))
                    return

                if len(parts) == 2 and parts[1] == "releases" and self.command == "GET":
                    gslug = urllib.parse.unquote(parts[0])
                    if not _check_group_access(gslug):
                        return
                    self._send_json(
                        200,
                        {
                            "group_slug": gslug,
                            "group_url": STATE["groups"][gslug]["group_url"],
                            "releases": list(STATE["group_releases"][gslug].values()),
                        },
                    )
                    return

                if len(parts) == 3 and parts[1] == "releases":
                    gslug = urllib.parse.unquote(parts[0])
                    slug = urllib.parse.unquote(parts[2])
                    if not _check_group_access(gslug):
                        return
                    rel = STATE["group_releases"][gslug].get(slug)
                    if not rel:
                        self._send_json(404, {"detail": f"Group release g/{gslug}/{slug} not found"})
                        return
                    if self.command == "GET":
                        self._send_json(200, rel)
                        return
                    if self.command == "PATCH":
                        extra = set(req_json.keys()) - UPDATE_ALLOWED_KEYS
                        if extra:
                            self._send_json(422, {"detail": f"Extra inputs are not permitted: {sorted(extra)}"})
                            return
                        for field in UPDATE_ALLOWED_KEYS:
                            if field in req_json:
                                rel[field] = req_json[field]
                        pid = rel.get("project_id")
                        rel["project_url"] = f"{PUBLIC_BASE}/p/{pid}/" if pid else None
                        rel["research_project_url"] = f"{RESEARCH_BASE}/p/{pid}" if pid else None
                        self._send_json(200, rel)
                        return
                    if self.command == "DELETE":
                        del STATE["group_releases"][gslug][slug]
                        self._send_json(
                            200,
                            {"deleted": True, "group_slug": gslug, "slug": slug},
                        )
                        return

        self._send_json(404, {"detail": "Not found"})

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _answer

    def log_message(self, *args: object) -> None:
        pass


blob_server = _LocalServer(("127.0.0.1", 0), BlobHandler)
BLOB_PORT = blob_server.server_address[1]
api_server = _LocalServer(("127.0.0.1", 0), ApiHandler)

with open(sys.argv[3], "w", encoding="utf-8") as bf:
    bf.write(str(BLOB_PORT))
with open(sys.argv[1], "w", encoding="utf-8") as af:
    af.write(str(api_server.server_address[1]))

t = threading.Thread(target=blob_server.serve_forever, daemon=True)
t.start()
api_server.serve_forever()
