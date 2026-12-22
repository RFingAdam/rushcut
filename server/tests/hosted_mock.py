"""In-process mock of the hosted director API (docs/HOSTED_API.md) for tests.

Binds 127.0.0.1 only. Implements just enough of the contract for the client:
uploads with offsets, runs that finish after a couple of polls, artifacts,
refine and cancel, plus fault injection.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class StorageServer:
    """Second host that artifact downloads may redirect to. Records headers."""

    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.seen_headers: list[dict[str, str]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def do_GET(self) -> None:  # noqa: N802
                outer.seen_headers.append({k.lower(): v for k, v in self.headers.items()})
                blob = outer.blobs.get(self.path)
                if blob is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(blob)))
                self.end_headers()
                self.wfile.write(blob)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def __enter__(self) -> StorageServer:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class MockHostedService:
    def __init__(self, api_key: str, *, chunk_size: int = 1024) -> None:
        self.api_key = api_key
        self.chunk_size = chunk_size
        self.lock = threading.Lock()
        self.requests: list[dict[str, Any]] = []
        self.uploads: dict[str, dict[str, Any]] = {}
        self.runs: dict[str, dict[str, Any]] = {}
        self.idempotency: dict[str, str] = {}
        self.put_bytes = 0
        self.put_offsets: list[int] = []
        # fault injection
        self.fail_puts_from: int | None = None  # PUT index (0-based) from which PUTs fail with 503
        self.lose_ack_once = False  # store a chunk, then answer 503 once
        self.corrupt_downloads: dict[str, int] = {}  # artifact name -> times to send bad bytes
        self.redirect_renders_to: StorageServer | None = None
        self.fail_run_with: dict[str, str] | None = None
        self.never_finish = False
        self.status_429_once = False
        self.unsafe_artifact_name = False
        self.report_score: float | None = 7.5
        self.echo_key_in_edit = False
        self._puts = 0
        self._ids = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:
                pass

            def _dispatch(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                outer._handle(self, method, body)

            def do_GET(self) -> None:  # noqa: N802
                self._dispatch("GET")

            def do_POST(self) -> None:  # noqa: N802
                self._dispatch("POST")

            def do_PUT(self) -> None:  # noqa: N802
                self._dispatch("PUT")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def __enter__(self) -> MockHostedService:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    # -- helpers ---------------------------------------------------------

    def _new_id(self, prefix: str) -> str:
        self._ids += 1
        return f"{prefix}_{self._ids}"

    def _send(self, h: BaseHTTPRequestHandler, status: int, payload: Any, headers: dict[str, str] | None = None) -> None:
        data = json.dumps(payload).encode("utf-8")
        h.send_response(status)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            h.send_header(k, v)
        h.end_headers()
        h.wfile.write(data)

    def _err(self, h: BaseHTTPRequestHandler, status: int, code: str, message: str, **extra: Any) -> None:
        headers = extra.pop("headers", None)
        self._send(h, status, {"error": {"code": code, "message": message, **extra}}, headers)

    def _artifact(self, run: dict[str, Any], version: int, name: str, kind: str, data: bytes) -> None:
        art_id = self._new_id("a")
        run["artifacts"].setdefault(version, []).append(
            {
                "id": art_id,
                "name": name,
                "kind": kind,
                "version": version,
                "size": len(data),
                "sha256": _sha(data),
                "data": data,
            }
        )

    def _produce(self, run: dict[str, Any], version: int, edit: dict[str, Any]) -> None:
        edit = dict(edit)
        edit["version"] = version
        if self.echo_key_in_edit:
            edit["x-leak"] = self.api_key
        self._artifact(run, version, f"edit.v{version}.json", "edit", json.dumps(edit).encode())
        self._artifact(run, version, "out/short_01.mp4", "render", (b"render-v%d-" % version) * 300)
        self._artifact(
            run,
            version,
            f"report.v{version}.json",
            "report",
            json.dumps({"score": self.report_score, "reasons": ["mock reason"]}).encode(),
        )
        if self.unsafe_artifact_name:
            self._artifact(run, version, "../escape.txt", "other", b"nope")

    # -- routing -----------------------------------------------------------

    def _handle(self, h: BaseHTTPRequestHandler, method: str, body: bytes) -> None:
        parsed = urllib.parse.urlsplit(h.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        with self.lock:
            self.requests.append(
                {
                    "method": method,
                    "path": path,
                    "headers": {k.lower(): v for k, v in h.headers.items()},
                    "body": body if method != "PUT" else b"",
                }
            )
            if h.headers.get("Authorization") != f"Bearer {self.api_key}":
                return self._err(h, 401, "unauthorized", "missing or wrong API key")
            if self.status_429_once:
                self.status_429_once = False
                return self._err(h, 429, "rate_limited", "slow down", headers={"Retry-After": "3"})
            try:
                payload = json.loads(body) if body and method == "POST" else {}
            except json.JSONDecodeError:
                return self._err(h, 400, "invalid_request", "bad json")
            if path == "/v1/uploads" and method == "POST":
                return self._create_upload(h, payload)
            m = re.fullmatch(r"/v1/uploads/([^/]+)", path)
            if m and method == "PUT":
                return self._put_chunk(h, m.group(1), body)
            if m and method == "GET":
                up = self.uploads.get(m.group(1))
                if up is None:
                    return self._err(h, 404, "not_found", "no upload")
                return self._send(h, 200, self._upload_state(up))
            if path == "/v1/runs" and method == "POST":
                return self._create_run(h, payload)
            m = re.fullmatch(r"/v1/runs/([^/]+)(?:/(refine|cancel|artifacts)(?:/([^/]+))?)?", path)
            if not m:
                return self._err(h, 404, "not_found", "no route")
            run = self.runs.get(m.group(1))
            if run is None:
                return self._err(h, 404, "not_found", "no run")
            action, art_id = m.group(2), m.group(3)
            if action is None and method == "GET":
                return self._status(h, run)
            if action == "refine" and method == "POST":
                return self._refine(h, run, payload)
            if action == "cancel" and method == "POST":
                run["status"] = "cancelled"
                return self._send(h, 200, {"run_id": run["run_id"], "status": "cancelled"})
            if action == "artifacts" and art_id is None and method == "GET":
                version = int(query.get("version", ["0"])[0])
                rows = [
                    {k: v for k, v in art.items() if k != "data"}
                    for art in run["artifacts"].get(version, [])
                ]
                return self._send(h, 200, {"artifacts": rows})
            if action == "artifacts" and art_id and method == "GET":
                return self._download(h, run, art_id)
            return self._err(h, 404, "not_found", "no route")

    def _upload_state(self, up: dict[str, Any]) -> dict[str, Any]:
        return {
            "upload_id": up["upload_id"],
            "size": up["size"],
            "offset": len(up["data"]),
            "chunk_size": self.chunk_size,
            "complete": up["complete"],
            "sha256": up["sha256"],
        }

    def _create_upload(self, h: BaseHTTPRequestHandler, payload: dict[str, Any]) -> None:
        for up in self.uploads.values():
            if up["sha256"] == payload.get("sha256") and up["size"] == payload.get("size"):
                return self._send(h, 200, self._upload_state(up))
        if "/" in str(payload.get("filename")) or "\\" in str(payload.get("filename")):
            return self._err(h, 400, "invalid_request", "filename must be a base name")
        upload_id = self._new_id("up")
        up = {
            "upload_id": upload_id,
            "size": int(payload["size"]),
            "sha256": str(payload["sha256"]),
            "filename": payload.get("filename"),
            "data": bytearray(),
            "complete": False,
        }
        self.uploads[upload_id] = up
        return self._send(h, 201, self._upload_state(up))

    def _put_chunk(self, h: BaseHTTPRequestHandler, upload_id: str, body: bytes) -> None:
        up = self.uploads.get(upload_id)
        if up is None:
            return self._err(h, 404, "not_found", "no upload")
        index = self._puts
        self._puts += 1
        if self.fail_puts_from is not None and index >= self.fail_puts_from:
            return self._err(h, 503, "unavailable", "down")
        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", h.headers.get("Content-Range") or "")
        if not match:
            return self._err(h, 400, "invalid_request", "Content-Range required")
        first, last, total = (int(g) for g in match.groups())
        if first != len(up["data"]):
            return self._err(h, 409, "offset_mismatch", "wrong offset", offset=len(up["data"]))
        if last - first + 1 != len(body) or total != up["size"]:
            return self._err(h, 400, "invalid_request", "range does not match body")
        self.put_offsets.append(first)
        self.put_bytes += len(body)
        up["data"].extend(body)
        if len(up["data"]) == up["size"]:
            if _sha(bytes(up["data"])) != up["sha256"]:
                up["data"] = bytearray()
                return self._err(h, 422, "hash_mismatch", "hash mismatch")
            up["complete"] = True
        if self.lose_ack_once:
            self.lose_ack_once = False
            return self._err(h, 503, "unavailable", "ack lost")
        return self._send(h, 200, self._upload_state(up))

    def _create_run(self, h: BaseHTTPRequestHandler, payload: dict[str, Any]) -> None:
        key = h.headers.get("Idempotency-Key") or ""
        if key and key in self.idempotency:
            run = self.runs[self.idempotency[key]]
            return self._send(h, 202, {"run_id": run["run_id"], "status": run["status"], "version": 0})
        for item in payload.get("media") or []:
            if "upload_id" in item:
                up = self.uploads.get(item["upload_id"])
                if up is None or not up["complete"]:
                    return self._err(h, 400, "invalid_request", "upload not complete")
            elif "url" not in item:
                return self._err(h, 400, "invalid_request", "media needs upload_id or url")
        run_id = self._new_id("run")
        sources = (payload.get("analysis") or {}).get("sources") or []
        duration = 2.0
        if sources and sources[0].get("duration_seconds"):
            duration = float(sources[0]["duration_seconds"])
        run = {
            "run_id": run_id,
            "status": "queued",
            "version": 0,
            "target": 1,
            "polls": 0,
            "payload": payload,
            "artifacts": {},
            "next_edit": {
                "schema": "rushcut.edit/v1",
                "segments": [{"source": "media:m0", "in": 0.0, "out": round(min(1.0, duration * 0.5), 3)}],
            },
            "refines": [],
        }
        self.runs[run_id] = run
        if key:
            self.idempotency[key] = run_id
        return self._send(h, 202, {"run_id": run_id, "status": "queued", "version": 0})

    def _status(self, h: BaseHTTPRequestHandler, run: dict[str, Any]) -> None:
        if run["status"] in ("queued", "running") and not self.never_finish:
            run["polls"] += 1
            if run["polls"] == 1:
                run["status"] = "running"
            elif run["polls"] >= 2:
                if self.fail_run_with:
                    run["status"] = "failed"
                    run["error"] = dict(self.fail_run_with)
                else:
                    self._produce(run, run["target"], run["next_edit"])
                    run["version"] = run["target"]
                    run["status"] = "succeeded"
        return self._send(
            h,
            200,
            {
                "run_id": run["run_id"],
                "status": run["status"],
                "version": run["version"],
                "progress": 1.0 if run["status"] == "succeeded" else 0.5,
                "poll_after_s": 0,
                "error": run.get("error"),
            },
        )

    def _refine(self, h: BaseHTTPRequestHandler, run: dict[str, Any], payload: dict[str, Any]) -> None:
        if run["status"] != "succeeded":
            return self._err(h, 409, "conflict", "run is busy")
        run["refines"].append(payload)
        edit = dict(payload.get("edit") or {})
        segments = [dict(seg) for seg in edit.get("segments") or []]
        for seg in segments:
            seg["out"] = round(max(seg["in"] + 0.1, seg["out"] - 0.1), 3)
        edit["segments"] = segments
        run["next_edit"] = edit
        run["target"] = run["version"] + 1
        run["status"] = "queued"
        run["polls"] = 0
        return self._send(h, 202, {"run_id": run["run_id"], "status": "queued", "version": run["target"]})

    def _download(self, h: BaseHTTPRequestHandler, run: dict[str, Any], art_id: str) -> None:
        art = None
        for rows in run["artifacts"].values():
            for row in rows:
                if row["id"] == art_id:
                    art = row
        if art is None:
            return self._err(h, 404, "not_found", "no artifact")
        data = art["data"]
        if self.corrupt_downloads.get(art["name"], 0) > 0:
            self.corrupt_downloads[art["name"]] -= 1
            data = b"X" * len(data)
        if self.redirect_renders_to is not None and art["kind"] == "render":
            blob_path = f"/blob/{art_id}"
            self.redirect_renders_to.blobs[blob_path] = data
            h.send_response(302)
            h.send_header("Location", self.redirect_renders_to.url + blob_path)
            h.send_header("Content-Length", "0")
            h.end_headers()
            return
        h.send_response(200)
        h.send_header("Content-Type", "application/octet-stream")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)
