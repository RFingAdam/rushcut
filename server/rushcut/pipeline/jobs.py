"""Background ``run_edit`` jobs for the MCP server, polled like ``render_status``."""
from __future__ import annotations

import threading
import time
import uuid
from typing import Any

_JOBS: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()
_LAST: list[str] = []


def reset_run_jobs() -> None:
    """Test helper."""
    with _LOCK:
        _JOBS.clear()
        _LAST.clear()


def _snapshot(job: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in job.items() if k not in {"thread", "result"}}
    if job.get("result") is not None:
        out["result"] = job["result"]
    return out


def start_run(kwargs: dict[str, Any]) -> dict[str, Any]:
    """Start ``run_edit(**kwargs)`` on a thread. Returns ``{job_id, state}``."""
    from .run import run_edit

    job_id = uuid.uuid4().hex[:12]
    job: dict[str, Any] = {
        "ok": True,
        "job_id": job_id,
        "state": "running",
        "stage": "queued",
        "percent": 0.0,
        "run_dir": None,
        "started_at": time.time(),
        "events": [],
    }

    def progress(event: dict[str, Any]) -> None:
        with _LOCK:
            if event.get("stage") == "run" and event.get("run_dir"):
                job["run_dir"] = event["run_dir"]
            if event.get("event") != "warning":
                job["stage"] = event.get("stage")
                job["event"] = event.get("event")
                if event.get("version") is not None:
                    job["version"] = event.get("version")
            if event.get("percent") is not None:
                job["percent"] = float(event["percent"])
            events = job["events"]
            events.append(event)
            if len(events) > 50:
                del events[:-50]

    def target() -> None:
        try:
            result = run_edit(progress=progress, **kwargs)
        except Exception as exc:  # noqa: BLE001 - surface in run_status
            result = {"ok": False, "status": "error", "exit_code": 1, "error": f"{type(exc).__name__}: {exc}"}
        with _LOCK:
            job["result"] = result
            job["state"] = "complete" if result.get("ok") else "failed"
            job["percent"] = 100.0 if result.get("ok") else job.get("percent", 0.0)
            job["run_dir"] = result.get("run_dir") or job.get("run_dir")
            job["finished_at"] = time.time()
            if not result.get("ok"):
                job["error"] = result.get("error")

    thread = threading.Thread(target=target, name=f"rushcut-run-{job_id}", daemon=True)
    with _LOCK:
        _JOBS[job_id] = job
        _LAST.append(job_id)
    thread.start()
    return {"ok": True, "job_id": job_id, "state": "running"}


def run_status(job_id: str | None = None) -> dict[str, Any]:
    """State, stage, percent and (when finished) the run summary."""
    with _LOCK:
        key = job_id or (_LAST[-1] if _LAST else None)
        job = _JOBS.get(str(key)) if key else None
        if job is None:
            return {"ok": False, "error": f"unknown run job {job_id!r}" if job_id else "no run jobs"}
        return _snapshot(job)


def wait_for_run(job_id: str, timeout_seconds: float = 3600.0, poll_seconds: float = 0.5) -> dict[str, Any]:
    deadline = time.time() + float(timeout_seconds)
    while time.time() < deadline:
        status = run_status(job_id)
        if status.get("state") in {"complete", "failed"} or not status.get("ok"):
            return status
        time.sleep(poll_seconds)
    status = run_status(job_id)
    status["ok"] = False
    status["error"] = f"run still going after {timeout_seconds}s"
    return status
