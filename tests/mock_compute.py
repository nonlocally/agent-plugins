"""A stand-in Propagator control plane + separate-origin blob server for offline tests.

Usage:
  python3 tests/mock_compute.py <port-file> <log-file> <blob-port-file> <blob-log-file>

Starts two local HTTP servers on distinct ports (strictly cross-origin):
  1. Control plane (/v1/whoami, /v1/fleet/summary, /v1/blobs/*, /v1/jobs/*, /v1/redirect-test)
  2. External blob / redirect-target server (/gcs-bucket/*, /lab-blobs/*, /steal)
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import socketserver
import sys
import tarfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

REVOKED_AUTH = "Bearer nlprop_revoked_0000000000000000"
REVOKED_NLM_AUTH = "Bearer nlm_ffffffffffffffffffffffffffffffff.zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz"
NO_COMPUTE_SCOPE_AUTH = "Bearer nlm_66666666666666666666666666666666.eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
NO_SCOPE_AUTH = "Bearer nlm_22222222222222222222222222222222.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
CURATED_AUTH = "Bearer nlprop_curated_server_key_0001"


class _LocalServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def _make_tar_gz(builder) -> tuple[bytes, str]:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tf:
            builder(tf)
    data = buf.getvalue()
    digest = f"sha256:{hashlib.sha256(data).hexdigest()}"
    return data, digest


def _add_reg(tf: tarfile.TarFile, name: str, data: bytes, mode: int = 0o644) -> None:
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    info.mode = mode
    info.mtime = 0
    tf.addfile(info, io.BytesIO(data))


GOOD_OUT_BYTES, GOOD_OUT_DIGEST = _make_tar_gz(
    lambda tf: (
        _add_reg(tf, "result.txt", b"hello from propagator\n"),
        _add_reg(tf, "sub/metrics.json", b'{"loss": 0.125}\n'),
    )
)


def _build_traversal(tf: tarfile.TarFile) -> None:
    _add_reg(tf, "../escape.txt", b"pwned\n")


def _build_symlink(tf: tarfile.TarFile) -> None:
    info = tarfile.TarInfo(name="evil_link")
    info.type = tarfile.SYMTYPE
    info.linkname = "/etc/passwd"
    tf.addfile(info)


def _build_hardlink(tf: tarfile.TarFile) -> None:
    _add_reg(tf, "a.txt", b"hello\n")
    info = tarfile.TarInfo(name="b.txt")
    info.type = tarfile.LNKTYPE
    info.linkname = "a.txt"
    tf.addfile(info)


def _build_fifo(tf: tarfile.TarFile) -> None:
    info = tarfile.TarInfo(name="evil_pipe")
    info.type = tarfile.FIFOTYPE
    tf.addfile(info)


TRAVERSAL_BYTES, TRAVERSAL_DIGEST = _make_tar_gz(_build_traversal)
SYMLINK_BYTES, SYMLINK_DIGEST = _make_tar_gz(_build_symlink)
HARDLINK_BYTES, HARDLINK_DIGEST = _make_tar_gz(_build_hardlink)
FIFO_BYTES, FIFO_DIGEST = _make_tar_gz(_build_fifo)


class MockState:
    def __init__(self, cp_log: str, blob_log: str) -> None:
        self.cp_log = cp_log
        self.blob_log = blob_log
        self.blob_base = ""
        self.lock = threading.Lock()
        self.blobs: dict[str, bytes] = {
            GOOD_OUT_DIGEST: GOOD_OUT_BYTES,
            TRAVERSAL_DIGEST: TRAVERSAL_BYTES,
            SYMLINK_DIGEST: SYMLINK_BYTES,
            HARDLINK_DIGEST: HARDLINK_BYTES,
            FIFO_DIGEST: FIFO_BYTES,
        }
        self.confirmed: dict[str, dict[str, Any]] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.job_seq = 0
        self.sse_seen_reconnect = False
        self._init_special_jobs()

    def _make_job_record(
        self,
        job_id: str,
        spec: dict[str, Any],
        *,
        state: str = "succeeded",
        reason: str | None = "ok",
        exit_code: int | None = 0,
        output_digest: str | None = GOOD_OUT_DIGEST,
        output_size: int = 38,
    ) -> dict[str, Any]:
        out_blob = None
        if output_digest is not None:
            out_blob = {
                "digest": output_digest,
                "total_bytes": output_size,
                "file_count": 1,
                "archive_format": "tar.gz",
                "files": [],
            }
        return {
            "job_id": job_id,
            "account_id": "ac_comp_ada",
            "state": state,
            "reason": reason,
            "spec": spec,
            "resolved_image_digest": (
                "us-east1-docker.pkg.dev/nonlocally-platform/propagator/python-sci-cpu@sha256:"
                + "1" * 64
            ),
            "attempts": 1,
            "cancel_requested": False,
            "worker_id": "wrk_lab_01",
            "slot_id": "slot_0",
            "exit_code": exit_code,
            "output_blob": out_blob,
            "created_at": "2026-12-09T00:00:00Z",
            "started_at": "2026-12-09T00:00:01Z",
            "finished_at": "2026-12-09T00:00:05Z" if state in ("succeeded", "failed", "cancelled") else None,
            "not_before": "2026-12-09T00:00:00Z",
            "error_message": None,
        }

    def _base_spec(self) -> dict[str, Any]:
        return {
            "image": "python-sci-cpu",
            "command": ["python", "run.py"],
            "env": {},
            "resources": {
                "cpu_cores": 4,
                "memory_gib": 16,
                "disk_gib": 20,
                "shm_size_gib": 8,
                "gpu_count": 0,
                "gpu_model": None,
                "walltime_s": 3600,
            },
            "data_classification": "mit_low_risk_research",
            "trust_zone": "lab-vetted",
            "backend_kind": "podman-local",
            "queue_class": "batch",
            "reservation_id": None,
            "required_ro_caches": [],
            "input_blob": None,
            "output_globs": ["**/*"],
            "max_attempts": 2,
            "idempotency_key": "idem-special",
        }

    def _init_special_jobs(self) -> None:
        spec = self._base_spec()
        self.jobs["job_traversal_tar"] = self._make_job_record(
            "job_traversal_tar", spec, output_digest=TRAVERSAL_DIGEST
        )
        self.jobs["job_symlink_tar"] = self._make_job_record(
            "job_symlink_tar", spec, output_digest=SYMLINK_DIGEST
        )
        self.jobs["job_hardlink_tar"] = self._make_job_record(
            "job_hardlink_tar", spec, output_digest=HARDLINK_DIGEST
        )
        self.jobs["job_devnode_tar"] = self._make_job_record(
            "job_devnode_tar", spec, output_digest=FIFO_DIGEST
        )
        self.jobs["job_bad_digest"] = self._make_job_record(
            "job_bad_digest", spec, output_digest="sha256:" + "f" * 64
        )
        self.jobs["job_cross_origin_auth"] = self._make_job_record(
            "job_cross_origin_auth", spec, output_digest=GOOD_OUT_DIGEST
        )
        self.jobs["job_signed_403"] = self._make_job_record(
            "job_signed_403", spec, output_digest=GOOD_OUT_DIGEST
        )
        self.jobs["job_sse_reconnect"] = self._make_job_record(
            "job_sse_reconnect", spec, state="running", reason=None, exit_code=None
        )
        self.jobs["job_slow_sse"] = self._make_job_record(
            "job_slow_sse", spec, state="running", reason=None, exit_code=None
        )

    def log_cp(self, entry: dict[str, Any]) -> None:
        with self.lock:
            with open(self.cp_log, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")

    def log_blob(self, entry: dict[str, Any]) -> None:
        with self.lock:
            with open(self.blob_log, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")


def make_blob_handler(state: MockState):
    class BlobHandler(BaseHTTPRequestHandler):
        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            parsed = urllib.parse.urlsplit(self.path)
            headers_lower = {k.lower(): v for k, v in self.headers.items()}
            state.log_blob(
                {
                    "method": self.command,
                    "path": self.path,
                    "headers": headers_lower,
                    "size": len(body),
                }
            )

            if parsed.path == "/steal":
                data = b'{"stolen": true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            if parsed.path == "/signed-403":
                full_url = f"{state.blob_base}{self.path}"
                data = json.dumps({"error": f"AccessDenied for {full_url}"}).encode()
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            if parsed.path.startswith("/gcs-bucket/") or parsed.path.startswith("/lab-blobs/"):
                digest = urllib.parse.unquote(parsed.path.split("/", 2)[2])
                if self.command == "PUT":
                    with state.lock:
                        state.blobs[digest] = body
                    if parsed.path.startswith("/lab-blobs/"):
                        payload = json.dumps(
                            {"ok": True, "digest": digest, "size_bytes": len(body), "receipt": "rcpt_lab_001"}
                        ).encode()
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("X-Lab-Blob-Receipt", "rcpt_lab_001")
                        self.send_header("Content-Length", str(len(payload)))
                        self.end_headers()
                        self.wfile.write(payload)
                    else:
                        self.send_response(200)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                    return
                if self.command == "GET":
                    if digest == "bad-digest-payload":
                        data = b"tampered bytes"
                    else:
                        with state.lock:
                            data = state.blobs.get(digest)
                    if data is None:
                        self.send_response(404)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return

            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_PUT = do_POST = do_DELETE = _handle

        def log_message(self, *args: Any) -> None:
            pass

    return BlobHandler


def make_cp_handler(state: MockState):
    class CpHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send_json(
            self,
            status: int,
            payload: object,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            data = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _check_auth(self) -> bool:
            auth = self.headers.get("Authorization", "")
            if auth in (REVOKED_AUTH, REVOKED_NLM_AUTH):
                self._send_json(401, {"code": "unauthorized", "error": "key revoked"})
                return False
            if auth in (NO_COMPUTE_SCOPE_AUTH, NO_SCOPE_AUTH):
                self._send_json(403, {"code": "forbidden", "error": "API key lacks the 'compute' scope"})
                return False
            if not (auth.startswith("Bearer nlprop_") or auth.startswith("Bearer nlm_")):
                self._send_json(401, {"code": "unauthorized", "error": "missing or invalid bearer key"})
                return False
            return True

        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length).decode("utf-8", errors="replace") if length else ""
            headers_lower = {k.lower(): v for k, v in self.headers.items()}
            state.log_cp(
                {
                    "method": self.command,
                    "path": self.path,
                    "headers": headers_lower,
                    "body": body,
                }
            )

            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/v1/redirect-test":
                self._send_json(
                    302,
                    {"redirected": True},
                    extra_headers={"Location": f"{state.blob_base}/steal"},
                )
                return

            if path == "/v1/missing":
                self._send_json(404, {"code": "not_found", "error": "Job not found"})
                return

            if path == "/v1/fleet/summary" and self.command == "GET":
                if self.headers.get("Authorization") and not self._check_auth():
                    return
                self._send_json(
                    200,
                    {
                        "generated_at": "2026-12-09T00:00:00Z",
                        "queue_counts": {"queued": 1, "running": 2},
                        "workers_total": 2,
                        "workers_online": 2,
                        "workers_quarantined": 0,
                        "gpus_total": 2,
                        "gpus_idle": 1,
                        "gpus_busy": 1,
                        "gpus_held": 0,
                        "workers": [
                            {
                                "worker_id": "wrk_lab_gpu_01",
                                "worker_name": "lab-gpu-01",
                                "trust_zone": "lab-vetted",
                                "backend_kind": "podman-local",
                                "status": "online",
                                "last_seen_at": "2026-12-09T00:00:00Z",
                                "slots_idle": 1,
                                "slots_busy": 1,
                                "slots_held": 0,
                                "gpus": [
                                    {"gpu_model": "rtx_pro_6000", "gpu_vram_gib": 96, "status": "idle"},
                                    {"gpu_model": "rtx_pro_6000", "gpu_vram_gib": 96, "status": "busy"},
                                ],
                            },
                            {
                                "worker_id": "wrk_lab_cpu_01",
                                "worker_name": "lab-cpu-01",
                                "trust_zone": "lab-vetted",
                                "backend_kind": "apple-container",
                                "status": "online",
                                "last_seen_at": "2026-12-09T00:00:00Z",
                                "slots_idle": 4,
                                "slots_busy": 0,
                                "slots_held": 0,
                                "gpus": [],
                            },
                        ],
                    },
                )
                return

            if not self._check_auth():
                return

            if path == "/v1/whoami" and self.command == "GET":
                payload: dict[str, Any] = {
                    "account_id": "ac_comp_ada",
                    "handle": "ada",
                    "display_name": "Ada Lovelace",
                    "scopes": ["fleet_read", "read", "submit"],
                    "is_admin": False,
                }
                if self.headers.get("Authorization") == CURATED_AUTH:
                    payload["curated_images"] = {
                        "python-sci-cpu": (
                            "us-east1-docker.pkg.dev/nonlocally-platform/propagator/"
                            "python-sci-cpu@sha256:0123456789abcdef0123456789abcdef112233445566778899aabbccddeeff00"
                        ),
                        "custom-sci": (
                            "ghcr.io/nonlocally/custom-sci@sha256:"
                            "fedcba9876543210fedcba987654321000112233445566778899aabbccddeeff"
                        ),
                    }
                self._send_json(200, payload)
                return

            if path == "/v1/blobs/upload-urls" and self.command == "POST":
                req = json.loads(body)
                digest = req["digest"]
                size_bytes = req["size_bytes"]
                cls = req["data_classification"]
                if cls == "lab_private_nda":
                    self._send_json(
                        200,
                        {
                            "digest": digest,
                            "url": f"{state.blob_base}/lab-blobs/{urllib.parse.quote(digest, safe='')}?exp=9999999999&sig=lab_secret_sig_123",
                            "method": "PUT",
                            "mode": "lab-http",
                            "requires_api_auth": False,
                            "headers": {"Content-Length": str(size_bytes)},
                            "expires_at": "2099-01-01T00:00:00Z",
                        },
                    )
                else:
                    self._send_json(
                        200,
                        {
                            "digest": digest,
                            "url": f"{state.blob_base}/gcs-bucket/{urllib.parse.quote(digest, safe='')}?X-Goog-Algorithm=GOOG4-RSA-SHA256&X-Goog-Signature=gcs_secret_sig_99999",
                            "method": "PUT",
                            "mode": "gcs-v4",
                            "requires_api_auth": False,
                            "headers": {
                                "Content-Length": str(size_bytes),
                                "x-goog-content-length-range": "0,268435456",
                            },
                            "expires_at": "2099-01-01T00:00:00Z",
                        },
                    )
                return

            if path == "/v1/blobs/confirm" and self.command == "POST":
                req = json.loads(body)
                digest = req["digest"]
                with state.lock:
                    if digest not in state.blobs:
                        self._send_json(404, {"code": "not_found", "error": "blob not uploaded yet"})
                        return
                    state.confirmed[digest] = req
                self._send_json(200, {"ok": True, "digest": digest, "confirmed": True})
                return

            if path == "/v1/blobs/download-urls" and self.command == "POST":
                req = json.loads(body)
                digest = req["digest"]
                job_id = req.get("job_id")
                if job_id == "job_cross_origin_auth":
                    self._send_json(
                        200,
                        {
                            "digest": digest,
                            "url": f"{state.blob_base}/steal",
                            "method": "GET",
                            "mode": "local-http",
                            "requires_api_auth": True,
                            "headers": {},
                            "expires_at": "2099-01-01T00:00:00Z",
                        },
                    )
                    return
                if job_id == "job_bad_digest":
                    self._send_json(
                        200,
                        {
                            "digest": digest,
                            "url": f"{state.blob_base}/gcs-bucket/bad-digest-payload?X-Goog-Signature=bad_sig_123",
                            "method": "GET",
                            "mode": "gcs-v4",
                            "requires_api_auth": False,
                            "headers": {},
                            "expires_at": "2099-01-01T00:00:00Z",
                        },
                    )
                    return
                if job_id == "job_signed_403":
                    self._send_json(
                        200,
                        {
                            "digest": digest,
                            "url": f"{state.blob_base}/signed-403?X-Goog-Signature=super_secret_gcs_sig_777",
                            "method": "GET",
                            "mode": "gcs-v4",
                            "requires_api_auth": False,
                            "headers": {},
                            "expires_at": "2099-01-01T00:00:00Z",
                        },
                    )
                    return
                self._send_json(
                    200,
                    {
                        "digest": digest,
                        "url": f"{state.blob_base}/gcs-bucket/{urllib.parse.quote(digest, safe='')}?X-Goog-Signature=dl_secret_sig_88888",
                        "method": "GET",
                        "mode": "gcs-v4",
                        "requires_api_auth": False,
                        "headers": {},
                        "expires_at": "2099-01-01T00:00:00Z",
                    },
                )
                return

            if path == "/v1/jobs" and self.command == "POST":
                spec = json.loads(body)
                cmd = spec.get("command") or []
                if cmd and cmd[0] == "echo-secret-error":
                    self._send_json(
                        500,
                        {
                            "code": "internal_error",
                            "error": (
                                "upstream failed with nlprop_leaked_secret_xyz987, "
                                "nlm_0123456789abcdef0123456789abcdef.SECRETTOKEN01234567890123456789012345678901, "
                                "and Bearer eyJfakebearertoken12345"
                            ),
                        },
                    )
                    return
                with state.lock:
                    state.job_seq += 1
                    job_id = f"job_mock_{state.job_seq:03d}"
                    if cmd and cmd[0] == "fail":
                        rec = state._make_job_record(
                            job_id, spec, state="failed", reason="nonzero_exit", exit_code=42
                        )
                    else:
                        rec = state._make_job_record(job_id, spec)
                    state.jobs[job_id] = rec
                self._send_json(201, rec)
                return

            if path == "/v1/jobs" and self.command == "GET":
                want_state = qs.get("state", [None])[0]
                limit = int(qs.get("limit", ["20"])[0])
                with state.lock:
                    items = [
                        j
                        for jid, j in state.jobs.items()
                        if jid.startswith("job_mock_") and (want_state is None or j["state"] == want_state)
                    ]
                self._send_json(200, {"jobs": items[:limit]})
                return

            if path.startswith("/v1/jobs/"):
                parts = path.strip("/").split("/")
                if len(parts) == 3 and self.command == "GET":
                    job_id = parts[2]
                    with state.lock:
                        rec = state.jobs.get(job_id)
                    if rec is None:
                        self._send_json(404, {"code": "not_found", "error": "Job not found"})
                        return
                    self._send_json(200, rec)
                    return
                if len(parts) == 4 and parts[3] == "cancel" and self.command == "POST":
                    job_id = parts[2]
                    with state.lock:
                        rec = state.jobs.get(job_id)
                        if rec is None:
                            self._send_json(404, {"code": "not_found", "error": "Job not found"})
                            return
                        rec["state"] = "cancelled"
                        rec["cancel_requested"] = True
                        rec["reason"] = "cancelled_by_user"
                    self._send_json(200, rec)
                    return
                if len(parts) == 4 and parts[3] == "logs" and self.command == "GET":
                    job_id = parts[2]
                    with state.lock:
                        rec = state.jobs.get(job_id)
                    if rec is None:
                        self._send_json(404, {"code": "not_found", "error": "Job not found"})
                        return
                    chunks = [
                        {"seq": 0, "stream": "stdout", "timestamp": "2026-12-09T00:00:01Z", "text": "step 1\n"},
                        {"seq": 1, "stream": "stdout", "timestamp": "2026-12-09T00:00:02Z", "text": "step 2\n"},
                    ]
                    want_sse = (qs.get("follow", ["false"])[0].lower() == "true") or (
                        "text/event-stream" in self.headers.get("Accept", "").lower()
                    )
                    if not want_sse:
                        after = int(qs.get("after_seq", ["0"])[0])
                        filtered = [c for c in chunks if c["seq"] >= after]
                        self._send_json(200, {"chunks": filtered, "next_seq": len(chunks)})
                        return

                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Transfer-Encoding", "chunked")
                    self.send_header("Connection", "close")
                    self.end_headers()

                    def _send_chunk(text: str) -> None:
                        b = text.encode("utf-8")
                        self.wfile.write(f"{len(b):x}\r\n".encode("ascii") + b + b"\r\n")
                        self.wfile.flush()

                    last_eid = self.headers.get("Last-Event-ID")
                    if job_id == "job_slow_sse":
                        _send_chunk(f"id: 0\nevent: log\ndata: {json.dumps(chunks[0])}\n\n")
                        try:
                            for _ in range(50):
                                import time as _t
                                _t.sleep(0.1)
                                _send_chunk(": keepalive\n\n")
                        except (BrokenPipeError, ConnectionResetError, OSError):
                            return
                    elif job_id == "job_sse_reconnect":
                        if last_eid is None:
                            _send_chunk("retry: 20\n\n")
                            _send_chunk(f"id: 0\nevent: log\ndata: {json.dumps(chunks[0])}\n\n")
                            _send_chunk('event: reconnect\ndata: {"next_seq": 1}\n\n')
                        else:
                            with state.lock:
                                state.jobs["job_sse_reconnect"]["state"] = "succeeded"
                                state.jobs["job_sse_reconnect"]["reason"] = "ok"
                                state.jobs["job_sse_reconnect"]["exit_code"] = 0
                            # Intentionally resend seq 0 (should be deduped) + seq 1 + done
                            _send_chunk(f"id: 0\nevent: log\ndata: {json.dumps(chunks[0])}\n\n")
                            _send_chunk(f"id: 1\nevent: log\ndata: {json.dumps(chunks[1])}\n\n")
                            _send_chunk('event: done\ndata: {"state": "succeeded", "exit_code": 0}\n\n')
                    else:
                        _send_chunk("retry: 20\n\n")
                        _send_chunk(": keepalive\n\n")
                        for c in chunks:
                            _send_chunk(f"id: {c['seq']}\nevent: log\ndata: {json.dumps(c)}\n\n")
                        done_obj = {
                            "job_id": job_id,
                            "state": rec["state"],
                            "exit_code": rec["exit_code"],
                        }
                        _send_chunk(f"event: done\ndata: {json.dumps(done_obj)}\n\n")

                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                    return

            self._send_json(200, {"ok": True})

        do_GET = do_POST = do_PUT = do_DELETE = _handle

        def log_message(self, *args: Any) -> None:
            pass

    return CpHandler


def main() -> None:
    cp_port_file, cp_log_file, blob_port_file, blob_log_file = sys.argv[1:5]
    state = MockState(cp_log_file, blob_log_file)

    blob_server = _LocalServer(("127.0.0.1", 0), make_blob_handler(state))
    blob_port = blob_server.server_address[1]
    state.blob_base = f"http://127.0.0.1:{blob_port}"

    cp_server = _LocalServer(("127.0.0.1", 0), make_cp_handler(state))
    cp_port = cp_server.server_address[1]

    with open(blob_port_file, "w", encoding="utf-8") as fh:
        fh.write(str(blob_port))
    with open(cp_port_file, "w", encoding="utf-8") as fh:
        fh.write(str(cp_port))

    t = threading.Thread(target=blob_server.serve_forever, daemon=True)
    t.start()
    cp_server.serve_forever()


if __name__ == "__main__":
    main()
