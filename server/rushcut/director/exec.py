"""``exec:<command>`` directors: JSON-RPC 2.0 over stdio, media by path."""
from __future__ import annotations

import json
import os
import queue
import shlex
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Mapping, Sequence

from .errors import DirectorError
from .normalize import as_caps, require_edit, unwrap_score
from .protocol import DIRECTOR_PROTOCOL

DEFAULT_TIMEOUT_S = 60.0
STDERR_LOG = "director.stderr.log"
_METHODS = frozenset({"capabilities", "plan", "refine", "score"})


def default_timeout_s() -> float:
    raw = os.environ.get("RUSHCUT_DIRECTOR_TIMEOUT", "").strip()
    if not raw:
        return DEFAULT_TIMEOUT_S
    try:
        return max(0.05, float(raw))
    except ValueError:
        return DEFAULT_TIMEOUT_S


def split_command(command: str) -> list[str]:
    text = command.strip()
    if not text:
        raise DirectorError("exec: director command is empty")
    posix = os.name != "nt"
    try:
        argv = shlex.split(text, posix=posix)
    except ValueError as exc:
        raise DirectorError(f"exec: invalid command: {exc}") from exc
    if not argv:
        raise DirectorError("exec: director command is empty")
    return argv


def _run_dir(run_dir: str | os.PathLike[str] | None) -> Path:
    if run_dir:
        path = Path(run_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path
    path = Path(tempfile.mkdtemp(prefix="rushcut-director-"))
    path.mkdir(parents=True, exist_ok=True)
    return path


class ExecDirector:
    """Long-lived subprocess. One JSON-RPC object per line on stdin/stdout."""

    def __init__(
        self,
        command: str | Sequence[str],
        *,
        run_dir: str | os.PathLike[str] | None = None,
        timeout_s: float | None = None,
        name: str | None = None,
    ) -> None:
        self._argv = list(command) if not isinstance(command, str) else split_command(command)
        self._run_dir = _run_dir(run_dir)
        self._timeout_s = default_timeout_s() if timeout_s is None else max(0.05, float(timeout_s))
        self._proc: subprocess.Popen[str] | None = None
        self._stderr_fh: Any = None
        self._next_id = 1
        self.stderr_log = str(self._run_dir / STDERR_LOG)
        self.name = name or Path(self._argv[0]).name
        self.spec = "exec:" + " ".join(self._argv)

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
        if self._stderr_fh is not None:
            try:
                self._stderr_fh.close()
            except OSError:
                pass
            self._stderr_fh = None

    def __enter__(self) -> ExecDirector:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def capabilities(self) -> dict[str, Any]:
        result = self._call("capabilities", {})
        caps = as_caps(result, default_name=self.name)
        self.name = str(caps["name"])
        return caps

    def plan(self, ctx: Mapping[str, Any], analysis: Mapping[str, Any], profile: Mapping[str, Any]) -> dict[str, Any]:
        return require_edit(
            self._call("plan", {"ctx": dict(ctx), "analysis": dict(analysis), "profile": dict(profile)}),
            method="plan",
        )

    def refine(
        self,
        ctx: Mapping[str, Any],
        edit: Mapping[str, Any],
        feedback: Mapping[str, Any],
    ) -> dict[str, Any]:
        return require_edit(
            self._call("refine", {"ctx": dict(ctx), "edit": dict(edit), "feedback": dict(feedback)}),
            method="refine",
        )

    def score(
        self,
        ctx: Mapping[str, Any],
        edit: Mapping[str, Any],
        renders: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any] | None:
        payload = self._call(
            "score",
            {"ctx": dict(ctx), "edit": dict(edit), "renders": [dict(item) for item in renders]},
        )
        return unwrap_score(payload)

    def _ensure(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        if self._proc is not None:
            raise self._crashed("director process exited before the next call")
        log_path = Path(self.stderr_log)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._stderr_fh = open(log_path, "a", encoding="utf-8")
        env = os.environ.copy()
        env.setdefault("PYTHONUNBUFFERED", "1")
        try:
            self._proc = subprocess.Popen(
                self._argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self._stderr_fh,
                text=True,
                bufsize=1,
                env=env,
            )
        except OSError as exc:
            raise DirectorError(
                f"could not start director {self.spec!r}: {exc}",
                stderr_log=self.stderr_log,
            ) from exc
        return self._proc

    def _call(self, method: str, params: dict[str, Any]) -> Any:
        if method not in _METHODS:
            raise DirectorError(f"unknown director method {method}")
        proc = self._ensure()
        req_id = self._next_id
        self._next_id += 1
        request = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params,
            "protocol": DIRECTOR_PROTOCOL,
        }
        line = json.dumps(request, default=str) + "\n"
        if proc.stdin is None or proc.stdout is None:
            raise self._crashed("director has no stdio pipes")
        try:
            proc.stdin.write(line)
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise self._crashed("director closed stdin") from exc
        raw = self._readline(proc)
        if raw == "":
            raise self._crashed("director closed stdout")
        try:
            message = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DirectorError(
                f"director returned invalid JSON: {raw[:400]}",
                stderr_log=self.stderr_log,
            ) from exc
        if not isinstance(message, dict):
            raise DirectorError("director JSON-RPC reply must be an object", stderr_log=self.stderr_log)
        if message.get("error"):
            err = message["error"]
            if isinstance(err, dict):
                text = str(err.get("message") or err)
            else:
                text = str(err)
            raise DirectorError(f"director error: {text}", stderr_log=self.stderr_log)
        return message.get("result")

    def _readline(self, proc: subprocess.Popen[str]) -> str:
        assert proc.stdout is not None
        box: queue.Queue[str | None] = queue.Queue()

        def reader() -> None:
            try:
                box.put(proc.stdout.readline())
            except Exception:
                box.put(None)

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        try:
            line = box.get(timeout=self._timeout_s)
        except queue.Empty:
            proc.kill()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            snippet = self._stderr_snippet()
            extra = f"; stderr: {snippet}" if snippet else ""
            raise DirectorError(
                f"director timed out after {self._timeout_s:g}s{extra}",
                stderr_log=self.stderr_log,
            )
        if line is None:
            raise self._crashed("director stdout read failed")
        return line

    def _crashed(self, prefix: str) -> DirectorError:
        code = None
        if self._proc is not None:
            if self._proc.poll() is None:
                try:
                    self._proc.wait(timeout=0.4)
                except subprocess.TimeoutExpired:
                    pass
            code = self._proc.poll()
        if self._stderr_fh is not None:
            try:
                self._stderr_fh.flush()
            except OSError:
                pass
        snippet = self._stderr_snippet()
        bits = [prefix]
        if code is not None:
            bits.append(f"exit {code}")
        if snippet:
            bits.append(f"stderr: {snippet}")
        return DirectorError(
            "director crashed (" + "; ".join(bits) + ")",
            stderr_log=self.stderr_log,
        )

    def _stderr_snippet(self) -> str:
        try:
            text = Path(self.stderr_log).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        text = text.strip()
        if len(text) > 800:
            return text[-800:]
        return text
