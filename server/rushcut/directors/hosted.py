"""``hosted`` director: a thin client for a hosted director service.

The contract is ``docs/HOSTED_API.md``. This module uploads media, starts a
run, polls it and downloads the artifacts. It holds no editing logic and no
prompts: ``plan`` maps to *create run*, ``refine`` to *refine*, and ``score``
to the run's report.

Configuration comes from the environment only:

* ``RUSHCUT_HOSTED_URL``: service root (``https://``; ``http://`` only for
  a loopback host).
* ``RUSHCUT_HOSTED_API_KEY``: bearer token. It is sent in the
  ``Authorization`` header and nowhere else: never written to the run dir,
  never logged, never put in an error message or report, and never
  forwarded on a redirect.
* ``RUSHCUT_HOSTED_TIMEOUT_S``: optional cap on one run (default 3600 s).

Only the stdlib is used (``urllib``), so there are no new dependencies.
"""
from __future__ import annotations

import copy
import hashlib
import http.client
import ipaddress
import json
import logging
import mimetypes
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from ..director.errors import DirectorError
from ..director.protocol import DIRECTOR_PROTOCOL
from ..edit.schema import EditError, validate_edit

ENV_URL = "RUSHCUT_HOSTED_URL"
ENV_KEY = "RUSHCUT_HOSTED_API_KEY"
ENV_TIMEOUT = "RUSHCUT_HOSTED_TIMEOUT_S"

API_PREFIX = "/v1"
HOSTED_FIELD = "x-hosted"
MEDIA_SCHEME = "media:"
RUN_SUBDIR = "hosted"

DEFAULT_TIMEOUT_S = 3600.0
DEFAULT_CHUNK = 8 * 1024 * 1024
MAX_CHUNK = 64 * 1024 * 1024
MAX_JSON_BYTES = 32 * 1024 * 1024
TRANSIENT_STATUS = frozenset({408, 429, 500, 502, 503, 504})
TERMINAL_STATUS = frozenset({"succeeded", "failed", "cancelled"})

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_NAME_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")

log = logging.getLogger("rushcut.directors.hosted")

Sleep = Callable[[float], None]


class HostedError(DirectorError):
    """A hosted-service failure. ``code`` is the API error code (HOSTED_API.md)."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "error",
        status: int | None = None,
        details: Mapping[str, Any] | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = dict(details or {})
        self.retry_after = retry_after


# --------------------------------------------------------------------------- config


def _is_loopback(host: str) -> bool:
    if host in ("localhost",):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _url_allowed(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "https" and parts.hostname:
        return True
    return parts.scheme == "http" and bool(parts.hostname) and _is_loopback(parts.hostname or "")


def hosted_config() -> tuple[str, str]:
    """Base URL and API key from the environment, or a clear ``HostedError``."""
    base = (os.environ.get(ENV_URL) or "").strip().rstrip("/")
    if not base:
        raise HostedError(
            f"{ENV_URL} is not set. Set it to the hosted director service URL "
            "(see docs/HOSTED_API.md), or use director.provider: basic.",
            code="not_configured",
        )
    parts = urllib.parse.urlsplit(base)
    if parts.username or parts.password:
        raise HostedError(
            f"{ENV_URL} must not contain credentials; put the key in {ENV_KEY}",
            code="not_configured",
        )
    if parts.query or parts.fragment:
        raise HostedError(f"{ENV_URL} must not contain a query or fragment", code="not_configured")
    if not _url_allowed(base):
        raise HostedError(
            f"{ENV_URL} must be an https:// URL (http:// is allowed only for localhost)",
            code="not_configured",
        )
    key = (os.environ.get(ENV_KEY) or "").strip()
    if not key:
        raise HostedError(
            f"{ENV_KEY} is not set. The hosted director reads its API key from the "
            "environment only, never from the profile.",
            code="not_configured",
        )
    return base, key


def _timeout_from_env(default: float) -> float:
    raw = (os.environ.get(ENV_TIMEOUT) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise HostedError(f"{ENV_TIMEOUT} must be a number of seconds", code="not_configured") from exc
    if value <= 0:
        raise HostedError(f"{ENV_TIMEOUT} must be > 0", code="not_configured")
    return value


def _client_version() -> str:
    try:
        from importlib import metadata

        return metadata.version("rushcut-mcp")
    except Exception:
        return "0"


# --------------------------------------------------------------------------- http


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to https (or loopback http). Auth is never forwarded."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        if not _url_allowed(newurl):
            raise HostedError(
                "hosted director: refusing a redirect to a non-https URL",
                code="bad_redirect",
                status=code,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _check_id(value: Any, what: str) -> str:
    text = str(value or "")
    if not _ID.match(text):
        raise HostedError(f"hosted service returned an invalid {what}", code="bad_response")
    return text


def _retry_after(headers: Any) -> float | None:
    raw = headers.get("Retry-After") if headers is not None else None
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return None


class HostedClient:
    """HTTP calls for the contract in ``docs/HOSTED_API.md``."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        sleep: Sleep = time.sleep,
        retries: int = 4,
        request_timeout_s: float = 60.0,
        backoff_s: float = 0.5,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._key = api_key
        self._sleep = sleep
        self.retries = max(0, int(retries))
        self.request_timeout_s = request_timeout_s
        self.backoff_s = backoff_s
        self._opener = urllib.request.build_opener(_SafeRedirect())
        self._agent = f"rushcut-hosted/{_client_version()}"

    # -- helpers -----------------------------------------------------------

    def redact(self, text: str) -> str:
        return text.replace(self._key, "***") if self._key else text

    def _url(self, path: str) -> str:
        return f"{self.base_url}{API_PREFIX}{path}"

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None,
        headers: Mapping[str, str] | None,
        accept: str = "application/json",
    ) -> urllib.request.Request:
        req = urllib.request.Request(self._url(path), data=body, method=method)
        req.add_header("Accept", accept)
        req.add_header("User-Agent", self._agent)
        for name, value in (headers or {}).items():
            req.add_header(name, value)
        # Unredirected: urllib must not copy the key to a redirect target.
        req.add_unredirected_header("Authorization", f"Bearer {self._key}")
        return req

    def _error(self, exc: urllib.error.HTTPError) -> HostedError:
        try:
            raw = exc.read(65536)
        except Exception:
            raw = b""
        code = "http_error"
        message = exc.reason if isinstance(exc.reason, str) else ""
        details: dict[str, Any] = {}
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = {}
        err = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(err, dict):
            code = str(err.get("code") or code)
            message = str(err.get("message") or message)
            details = {k: v for k, v in err.items() if k not in ("code", "message")}
        text = self.redact(f"hosted director: {code}: {message} (HTTP {exc.code})")
        return HostedError(
            text,
            code=code,
            status=exc.code,
            details=details,
            retry_after=_retry_after(exc.headers),
        )

    def _wait(self, attempt: int, retry_after: float | None) -> None:
        delay = self.backoff_s * (2**attempt)
        if retry_after is not None:
            delay = max(delay, min(retry_after, 60.0))
        self._sleep(delay)

    def call(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """One JSON call with retries on transient failures. Returns the JSON object."""
        hdrs = dict(headers or {})
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        attempt = 0
        while True:
            req = self._request(method, path, body=body, headers=hdrs)
            try:
                with self._opener.open(req, timeout=self.request_timeout_s) as resp:
                    raw = resp.read(MAX_JSON_BYTES + 1)
            except urllib.error.HTTPError as exc:
                err = self._error(exc)
                if exc.code in TRANSIENT_STATUS and attempt < self.retries:
                    log.debug("hosted %s %s: HTTP %s, retrying", method, path, exc.code)
                    self._wait(attempt, err.retry_after)
                    attempt += 1
                    continue
                raise err from None
            except HostedError:
                raise
            except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
                if attempt < self.retries:
                    log.debug("hosted %s %s: %s, retrying", method, path, type(exc).__name__)
                    self._wait(attempt, None)
                    attempt += 1
                    continue
                reason = getattr(exc, "reason", exc)
                raise HostedError(
                    self.redact(f"hosted director: cannot reach {self.base_url}: {reason}"),
                    code="unreachable",
                ) from None
            if len(raw) > MAX_JSON_BYTES:
                raise HostedError("hosted service response is too large", code="bad_response")
            if not raw:
                return {}
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise HostedError("hosted service returned invalid JSON", code="bad_response") from None
            if not isinstance(payload, dict):
                raise HostedError("hosted service returned a non-object JSON body", code="bad_response")
            return payload

    # -- uploads -------------------------------------------------------------

    def upload(self, path: Path) -> str:
        """Resumable chunked upload. Returns the upload id once the server verified it."""
        size = path.stat().st_size
        if size <= 0:
            raise HostedError(f"media file is empty: {path.name}", code="invalid_request")
        digest = sha256_file(path)
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        state = self.call(
            "POST",
            "/uploads",
            json_body={"filename": path.name, "size": size, "sha256": digest, "content_type": content_type},
        )
        upload_id = _check_id(state.get("upload_id"), "upload_id")
        chunk = _chunk_size(state.get("chunk_size"))
        offset = _offset(state.get("offset"), size)
        complete = bool(state.get("complete"))
        resyncs = 0
        quoted = urllib.parse.quote(upload_id, safe="")
        with path.open("rb") as fh:
            while not complete and offset < size:
                fh.seek(offset)
                data = fh.read(min(chunk, size - offset))
                end = offset + len(data) - 1
                try:
                    state = self.call(
                        "PUT",
                        f"/uploads/{quoted}",
                        body=data,
                        headers={
                            "Content-Type": "application/octet-stream",
                            "Content-Range": f"bytes {offset}-{end}/{size}",
                        },
                    )
                except HostedError as exc:
                    if exc.code != "offset_mismatch" or resyncs >= 8:
                        raise
                    resyncs += 1
                    state = self.call("GET", f"/uploads/{quoted}")
                    offset = _offset(state.get("offset"), size)
                    complete = bool(state.get("complete"))
                    continue
                new_offset = _offset(state.get("offset", offset + len(data)), size)
                if new_offset <= offset:
                    resyncs += 1
                    if resyncs > 8:
                        raise HostedError("upload made no progress", code="upload_stalled")
                offset = new_offset
                complete = bool(state.get("complete"))
        if not complete:
            state = self.call("GET", f"/uploads/{quoted}")
            complete = bool(state.get("complete"))
        if not complete:
            raise HostedError(f"upload of {path.name} did not complete", code="upload_incomplete")
        if str(state.get("sha256") or digest) != digest:
            raise HostedError(f"server hash for {path.name} does not match", code="hash_mismatch")
        return upload_id

    # -- downloads -----------------------------------------------------------

    def download(self, run_id: str, artifact: Mapping[str, Any], dest: Path | None) -> bytes | None:
        """Fetch one artifact, verifying size and SHA-256. Writes to ``dest`` or returns bytes."""
        art_id = _check_id(artifact.get("id"), "artifact id")
        size = artifact.get("size")
        digest = str(artifact.get("sha256") or "").lower()
        if not isinstance(size, int) or isinstance(size, bool) or size < 0 or not _HEX64.match(digest):
            raise HostedError(
                f"artifact {art_id} has no size/sha256; cannot verify it", code="bad_response"
            )
        if dest is None and size > MAX_JSON_BYTES:
            raise HostedError(f"artifact {art_id} is too large to read in memory", code="bad_response")
        path = f"/runs/{urllib.parse.quote(run_id, safe='')}/artifacts/{urllib.parse.quote(art_id, safe='')}"
        attempt = 0
        while True:
            req = self._request("GET", path, body=None, headers=None, accept="*/*")
            tmp = dest.with_name(dest.name + ".part") if dest is not None else None
            try:
                with self._opener.open(req, timeout=self.request_timeout_s) as resp:
                    data = _read_verified(resp, size=size, sha256=digest, art_id=art_id, sink=tmp)
                if dest is not None and tmp is not None:
                    os.replace(tmp, dest)
                    return None
                return data
            except urllib.error.HTTPError as exc:
                err = self._error(exc)
                if exc.code in TRANSIENT_STATUS and attempt < self.retries:
                    self._wait(attempt, err.retry_after)
                    attempt += 1
                    continue
                raise err from None
            except HostedError as exc:
                if exc.code == "artifact_mismatch" and attempt < self.retries:
                    self._wait(attempt, None)
                    attempt += 1
                    continue
                raise
            except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
                if attempt < self.retries:
                    self._wait(attempt, None)
                    attempt += 1
                    continue
                reason = getattr(exc, "reason", exc)
                raise HostedError(
                    self.redact(f"hosted director: download of {art_id} failed: {reason}"),
                    code="unreachable",
                ) from None
            finally:
                if tmp is not None and tmp.exists():
                    tmp.unlink()


def _read_verified(resp: Any, *, size: int, sha256: str, art_id: str, sink: Path | None) -> bytes:
    """Stream a response, to ``sink`` or memory, and check its size and SHA-256."""
    hasher = hashlib.sha256()
    written = 0
    chunks: list[bytes] = []
    out = None
    if sink is not None:
        sink.parent.mkdir(parents=True, exist_ok=True)
        out = sink.open("wb")
    try:
        while True:
            block = resp.read(1024 * 1024)
            if not block:
                break
            written += len(block)
            if written > size:
                break
            hasher.update(block)
            if out is not None:
                out.write(block)
            else:
                chunks.append(block)
    finally:
        if out is not None:
            out.close()
    if written != size or hasher.hexdigest() != sha256:
        raise HostedError(
            f"artifact {art_id} failed verification (size or sha256 mismatch)",
            code="artifact_mismatch",
        )
    return b"".join(chunks)


def sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def _chunk_size(raw: Any) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_CHUNK
    if value <= 0 or value > MAX_CHUNK:
        return DEFAULT_CHUNK
    return value


def _offset(raw: Any, size: int) -> int:
    try:
        value = int(raw or 0)
    except (TypeError, ValueError):
        raise HostedError("hosted service returned an invalid upload offset", code="bad_response") from None
    if value < 0 or value > size:
        raise HostedError("hosted service returned an invalid upload offset", code="bad_response")
    return value


def _safe_relpath(name: Any) -> Path:
    """Artifact names are ``a/b.ext`` with plain segments; anything else is refused."""
    text = str(name or "")
    parts = text.split("/")
    if not text or any(not _NAME_PART.match(part) or part in (".", "..") for part in parts):
        raise HostedError("hosted service returned an unsafe artifact name", code="bad_response")
    return Path(*parts)


# --------------------------------------------------------------------------- media refs


def _replace_strings(obj: Any, table: Mapping[str, str]) -> Any:
    if isinstance(obj, str):
        return table.get(obj, obj)
    if isinstance(obj, dict):
        return {key: _replace_strings(value, table) for key, value in obj.items()}
    if isinstance(obj, list):
        return [_replace_strings(value, table) for value in obj]
    return obj


def _scrub_paths(obj: Any, table: Mapping[str, str]) -> Any:
    """Replace local paths with ``media:<id>`` anywhere in a string (longest first)."""
    order = sorted((item for item in table.items() if item[0]), key=lambda kv: len(kv[0]), reverse=True)

    def fix(text: str) -> str:
        for path, ref in order:
            if path in text:
                text = text.replace(path, ref)
        return text

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            return fix(value)
        if isinstance(value, dict):
            return {key: walk(item) for key, item in value.items()}
        if isinstance(value, list):
            return [walk(item) for item in value]
        return value

    return walk(obj)


def _inputs(ctx: Mapping[str, Any], analysis: Mapping[str, Any]) -> list[str]:
    raw = ctx.get("inputs") or ctx.get("media") or []
    if isinstance(raw, str):
        raw = [raw]
    items = [str(item) for item in raw if str(item or "").strip()]
    if not items:
        for source in analysis.get("sources") or []:
            if isinstance(source, Mapping) and source.get("path"):
                items.append(str(source["path"]))
    if not items and analysis.get("path"):
        items.append(str(analysis["path"]))
    seen: list[str] = []
    for item in items:
        if item not in seen:
            seen.append(item)
    return seen


def _is_url(text: str) -> bool:
    return urllib.parse.urlsplit(text).scheme in ("http", "https")


def _as_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if hasattr(value, "model_dump"):
        value = value.model_dump(by_alias=True, mode="json")
    if isinstance(value, Mapping):
        return json.loads(json.dumps(dict(value), default=str))
    raise HostedError("expected an object", code="invalid_request")


# --------------------------------------------------------------------------- director


class HostedDirector:
    """Director that delegates plan / refine / score to a hosted service."""

    name = "hosted"

    def __init__(
        self,
        *,
        sleep: Sleep = time.sleep,
        poll_interval_s: float = 2.0,
        max_poll_interval_s: float = 30.0,
        timeout_s: float | None = None,
        retries: int = 4,
        backoff_s: float = 0.5,
    ) -> None:
        self._sleep = sleep
        self.poll_interval_s = poll_interval_s
        self.max_poll_interval_s = max_poll_interval_s
        self._timeout_s = timeout_s
        self._retries = retries
        self._backoff_s = backoff_s

    # -- protocol ------------------------------------------------------------

    def capabilities(self) -> dict[str, Any]:
        # Static and offline so `rushcut directors` never touches the network.
        return {
            "name": self.name,
            "protocol": DIRECTOR_PROTOCOL,
            "outputs": ["short", "longform"],
            "can_plan": True,
            "can_refine": True,
            "can_score": True,
            "remote": True,
            "configured": bool(
                (os.environ.get(ENV_URL) or "").strip() and (os.environ.get(ENV_KEY) or "").strip()
            ),
        }

    def plan(
        self,
        ctx: Mapping[str, Any],
        analysis: Mapping[str, Any],
        profile: Mapping[str, Any],
    ) -> dict[str, Any]:
        client = self._client()
        ctx_map = dict(ctx or {})
        analysis_map = _as_dict(analysis)
        profile_map = _as_dict(profile)
        self._guard_profile(profile_map, client)
        sources = _inputs(ctx_map, analysis_map)
        if not sources:
            raise HostedError("plan needs ctx.inputs or analysis.sources[].path", code="invalid_request")
        media: list[dict[str, Any]] = []
        media_map: dict[str, str] = {}
        to_remote: dict[str, str] = {}
        for index, source in enumerate(sources):
            media_id = f"m{index}"
            ref = f"{MEDIA_SCHEME}{media_id}"
            media_map[media_id] = source
            to_remote[source] = ref
            if _is_url(source):
                media.append({"id": media_id, "url": source})
                continue
            path = Path(source)
            if not path.is_file():
                raise HostedError(f"media not found: {source}", code="invalid_request")
            to_remote[os.path.abspath(source)] = ref
            to_remote[str(path.resolve())] = ref
            log.debug("hosted: uploading %s", path.name)
            media.append({"id": media_id, "upload_id": client.upload(path)})
        payload = {
            "protocol": DIRECTOR_PROTOCOL,
            "profile": profile_map,
            "analysis": _scrub_paths(analysis_map, to_remote),
            "media": media,
            "client": {"name": "rushcut", "version": _client_version()},
        }
        created = client.call(
            "POST", "/runs", json_body=payload, headers={"Idempotency-Key": uuid.uuid4().hex}
        )
        run_id = _check_id(created.get("run_id"), "run_id")
        log.debug("hosted: run %s created", run_id)
        status = self._wait(client, run_id, min_version=1)
        version = int(status.get("version") or 1)
        return self._collect(client, ctx_map, run_id, version, media_map)

    def refine(
        self,
        ctx: Mapping[str, Any],
        edit: Mapping[str, Any],
        feedback: Mapping[str, Any],
    ) -> dict[str, Any]:
        client = self._client()
        ctx_map = dict(ctx or {})
        current = _as_dict(edit)
        run_id, version, media_map = self._run_ref(current)
        to_remote = {path: f"{MEDIA_SCHEME}{mid}" for mid, path in media_map.items()}
        for mid, path in media_map.items():
            if not _is_url(path):
                to_remote[os.path.abspath(path)] = f"{MEDIA_SCHEME}{mid}"
                to_remote[str(Path(path).resolve())] = f"{MEDIA_SCHEME}{mid}"
        body = dict(current)
        body.pop(HOSTED_FIELD, None)
        payload = {
            "version": version,
            "edit": _scrub_paths(body, to_remote),
            "feedback": _scrub_paths(_as_dict(feedback), to_remote),
        }
        quoted = urllib.parse.quote(run_id, safe="")
        started = client.call(
            "POST",
            f"/runs/{quoted}/refine",
            json_body=payload,
            headers={"Idempotency-Key": uuid.uuid4().hex},
        )
        target = int(started.get("version") or version + 1)
        if target <= version:
            raise HostedError("hosted refine did not start a new version", code="bad_response")
        status = self._wait(client, run_id, min_version=target)
        new_version = int(status.get("version") or target)
        return self._collect(client, ctx_map, run_id, new_version, media_map)

    def score(
        self,
        ctx: Mapping[str, Any],
        edit: Mapping[str, Any],
        renders: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any] | None:
        client = self._client()
        ctx_map = dict(ctx or {})
        run_id, version, _ = self._run_ref(_as_dict(edit))
        artifacts = self._artifacts(client, run_id, version)
        report_art = next(
            (
                art
                for art in artifacts
                if art.get("kind") == "report" and str(art.get("name") or "").endswith(".json")
            ),
            None,
        )
        if report_art is None:
            return None
        raw = client.download(run_id, report_art, None) or b""
        report = self._json_artifact(raw, client, what="report")
        run_dir = self._run_dir(ctx_map)
        if run_dir is not None:
            self._write(run_dir / f"v{version}" / _safe_relpath(report_art.get("name")), raw)
        value = report.get("score")
        if value is None:
            return None
        try:
            score = float(value)
        except (TypeError, ValueError):
            raise HostedError("hosted report score is not a number", code="bad_response") from None
        reasons = report.get("reasons") or []
        if not isinstance(reasons, list):
            reasons = [reasons]
        return {"score": score, "reasons": [str(item) for item in reasons]}

    def cancel(self, run_id: str) -> dict[str, Any]:
        """Ask the service to stop a run. Safe to call on a finished run."""
        client = self._client()
        quoted = urllib.parse.quote(_check_id(run_id, "run_id"), safe="")
        return client.call("POST", f"/runs/{quoted}/cancel", json_body={})

    # -- internals -------------------------------------------------------------

    def _client(self) -> HostedClient:
        base, key = hosted_config()
        return HostedClient(
            base,
            key,
            sleep=self._sleep,
            retries=self._retries,
            backoff_s=self._backoff_s,
        )

    def _guard_profile(self, profile: Mapping[str, Any], client: HostedClient) -> None:
        from ..profile.model import _reject_secrets

        try:
            _reject_secrets(dict(profile))
        except ValueError as exc:
            raise HostedError(str(exc), code="invalid_profile") from None
        if client.redact(json.dumps(profile)) != json.dumps(profile):
            raise HostedError(
                f"the hosted API key appears in the profile; keep it in {ENV_KEY} only",
                code="invalid_profile",
            )

    def _timeout(self) -> float:
        if self._timeout_s is not None:
            return float(self._timeout_s)
        return _timeout_from_env(DEFAULT_TIMEOUT_S)

    def _wait(self, client: HostedClient, run_id: str, *, min_version: int) -> dict[str, Any]:
        deadline = time.monotonic() + self._timeout()
        quoted = urllib.parse.quote(run_id, safe="")
        try:
            while True:
                status = client.call("GET", f"/runs/{quoted}")
                state = str(status.get("status") or "")
                version = int(status.get("version") or 0)
                if state == "succeeded" and version >= min_version:
                    return status
                if state == "failed":
                    raw_err = status.get("error")
                    err: dict[str, Any] = dict(raw_err) if isinstance(raw_err, dict) else {}
                    raise HostedError(
                        client.redact(
                            f"hosted run {run_id} failed: {err.get('code') or 'run_failed'}: "
                            f"{err.get('message') or 'no message'}"
                        ),
                        code=str(err.get("code") or "run_failed"),
                    )
                if state == "cancelled":
                    raise HostedError(f"hosted run {run_id} was cancelled", code="cancelled")
                if state not in ("queued", "running", "succeeded"):
                    raise HostedError(
                        f"hosted run {run_id} has an unknown status", code="bad_response"
                    )
                if time.monotonic() >= deadline:
                    self._cancel_quietly(client, run_id)
                    raise HostedError(
                        f"hosted run {run_id} timed out; it was cancelled", code="timeout"
                    )
                hint = status.get("poll_after_s")
                try:
                    delay = float(hint) if hint is not None else self.poll_interval_s
                except (TypeError, ValueError):
                    delay = self.poll_interval_s
                self._sleep(min(max(delay, self.poll_interval_s), self.max_poll_interval_s))
        except KeyboardInterrupt:
            self._cancel_quietly(client, run_id)
            raise

    def _cancel_quietly(self, client: HostedClient, run_id: str) -> None:
        try:
            client.call("POST", f"/runs/{urllib.parse.quote(run_id, safe='')}/cancel", json_body={})
        except DirectorError:
            log.debug("hosted: cancel of %s failed", run_id)

    def _artifacts(self, client: HostedClient, run_id: str, version: int) -> list[dict[str, Any]]:
        quoted = urllib.parse.quote(run_id, safe="")
        listing = client.call("GET", f"/runs/{quoted}/artifacts?version={int(version)}")
        rows = listing.get("artifacts")
        if not isinstance(rows, list):
            raise HostedError("hosted artifact list is missing", code="bad_response")
        return [
            dict(row)
            for row in rows
            if isinstance(row, dict) and int(row.get("version") or version) == version
        ]

    def _json_artifact(self, raw: bytes, client: HostedClient, *, what: str) -> dict[str, Any]:
        text = raw.decode("utf-8", errors="replace")
        if client.redact(text) != text:
            raise HostedError(
                f"hosted {what} contains the API key; refusing to use it", code="bad_response"
            )
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            raise HostedError(f"hosted {what} is not valid JSON", code="bad_response") from None
        if not isinstance(payload, dict):
            raise HostedError(f"hosted {what} must be a JSON object", code="bad_response")
        return payload

    def _run_dir(self, ctx: Mapping[str, Any]) -> Path | None:
        raw = ctx.get("run_dir") or ctx.get("workdir")
        return Path(str(raw)) / RUN_SUBDIR if raw else None

    def _write(self, dest: Path, data: bytes) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_bytes(data)
        os.replace(tmp, dest)

    def _collect(
        self,
        client: HostedClient,
        ctx: Mapping[str, Any],
        run_id: str,
        version: int,
        media_map: Mapping[str, str],
    ) -> dict[str, Any]:
        artifacts = self._artifacts(client, run_id, version)
        edits = [art for art in artifacts if art.get("kind") == "edit"]
        if not edits:
            raise HostedError(f"hosted run {run_id} v{version} has no edit.json", code="bad_response")
        run_dir = self._run_dir(ctx)
        base = run_dir / f"v{version}" if run_dir is not None else None
        raw = client.download(run_id, edits[0], None) or b""
        document = self._json_artifact(raw, client, what="edit.json")
        local = {f"{MEDIA_SCHEME}{mid}": path for mid, path in media_map.items()}
        document = _replace_strings(document, local)
        document["version"] = version
        renders: list[dict[str, Any]] = []
        if base is not None:
            self._write(base / _safe_relpath(edits[0].get("name")), raw)
            for art in artifacts:
                if art is edits[0]:
                    continue
                rel = _safe_relpath(art.get("name"))
                client.download(run_id, art, base / rel)
                if art.get("kind") == "render":
                    renders.append({"name": str(art.get("name")), "path": str(base / rel)})
        document[HOSTED_FIELD] = {
            "run_id": run_id,
            "version": version,
            "media": dict(media_map),
            "renders": renders,
        }
        try:
            document = validate_edit(document)
        except EditError as exc:
            raise HostedError(f"hosted service returned invalid edit.json: {exc}", code="bad_response") from None
        if run_dir is not None:
            summary = {
                "run_id": run_id,
                "version": version,
                "artifacts": [
                    {
                        "name": str(art.get("name")),
                        "kind": str(art.get("kind") or ""),
                        "size": art.get("size"),
                        "sha256": art.get("sha256"),
                    }
                    for art in artifacts
                ],
            }
            self._write(run_dir / "run.json", json.dumps(summary, indent=2).encode("utf-8"))
        return copy.deepcopy(document)

    def _run_ref(self, edit: Mapping[str, Any]) -> tuple[str, int, dict[str, str]]:
        ref = edit.get(HOSTED_FIELD)
        if not isinstance(ref, Mapping) or not ref.get("run_id"):
            raise HostedError(
                f"edit.json has no {HOSTED_FIELD}.run_id; plan it with the hosted director first",
                code="invalid_request",
            )
        run_id = _check_id(ref.get("run_id"), "run_id")
        try:
            version = int(ref.get("version") or edit.get("version") or 1)
        except (TypeError, ValueError):
            raise HostedError(f"{HOSTED_FIELD}.version must be an integer", code="invalid_request") from None
        media = ref.get("media") or {}
        if not isinstance(media, Mapping):
            raise HostedError(f"{HOSTED_FIELD}.media must be an object", code="invalid_request")
        return run_id, version, {str(k): str(v) for k, v in media.items()}
