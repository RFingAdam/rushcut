"""Deterministic media checks: duration, A/V offset, loudness, black/freeze, clip."""
from __future__ import annotations

import os
import re
from typing import Any

from ..analysis.ffmpeg_util import FfmpegError, run, which_ffmpeg
from ..analysis.loudness import measure_loudness
from ..analysis.probe import probe_media
from ..render.sidecar import verify_output
from .delivery import stream_max_duration
from .result import check_record

DEFAULT_LUFS = -14.0
DEFAULT_LU_TOLERANCE = 1.0
DEFAULT_TRUE_PEAK = -1.5
DEFAULT_BLACK_FROZEN_S = 0.5
CLIP_TRUE_PEAK = 0.0
# AAC-LC encoder delay is one 1024-sample frame. At 48 kHz that is ~21.3 ms,
# which can exceed one video frame at 60 fps even when A/V is in sync.
AAC_PRIMING_MS = 1024.0 * 1000.0 / 48000.0

_BLACK_RE = re.compile(
    r"black_start:\s*([0-9.]+)\s+black_end:\s*([0-9.]+)\s+black_duration:\s*([0-9.]+)"
)
_FREEZE_START_RE = re.compile(r"freeze_start:\s*([0-9.]+)")
_FREEZE_END_RE = re.compile(r"freeze_end:\s*([0-9.]+)")
_FREEZE_DUR_RE = re.compile(r"freeze_duration:\s*([0-9.]+)")
_ASTATS_PEAK = re.compile(r"Peak level dB:\s*([+-]?\d+(?:\.\d+)?)", re.IGNORECASE)


def _skip(check_id: str, *, limit: Any, mode: str, note: str, value: Any = 0) -> dict[str, Any]:
    return check_record(
        check_id,
        passed=True,
        value=value,
        limit=limit,
        mode=mode,
        skipped=True,
        note=note,
    )


def _missing(check_id: str, *, limit: Any, mode: str, error: str) -> dict[str, Any]:
    return check_record(
        check_id,
        passed=False,
        value=None,
        limit=limit,
        mode=mode,
        error=error,
        detail=error,
    )


def check_duration(
    path: str,
    *,
    length_s: float | None,
    probe: dict[str, Any] | None = None,
    slack_s: float | None = None,
    mode: str = "fail",
) -> dict[str, Any]:
    """Pass when duration is within ``length_s`` (not longer, plus one-frame slack)."""
    if str(mode).lower() == "off":
        return _skip("duration", limit=length_s, mode="off", note="gate=off")
    if length_s is None:
        return _skip("duration", limit=None, mode=mode, note="no quality.length_s")
    info = probe or probe_media(path)
    if not info.get("ok"):
        return _missing("duration", limit=float(length_s), mode=mode, error=info.get("error") or "probe failed")
    value = stream_max_duration(path, probe=info)
    fps = float(info.get("fps") or 30.0) or 30.0
    slack = float(slack_s) if slack_s is not None else (1.0 / fps)
    limit = float(length_s)
    passed = value <= limit + slack
    return check_record(
        "duration",
        passed=passed,
        value=round(value, 6),
        limit=limit,
        mode=mode,
        slack_s=slack,
        detail=None if passed else f"{value:.3f}s > {limit:.3f}s + {slack:.3f}s slack",
        path=os.path.abspath(path) if path else None,
    )


def check_av_offset(
    path: str,
    *,
    verify: dict[str, Any] | None = None,
    mode: str = "fail",
) -> dict[str, Any]:
    """Pass when container A/V start offset is under one frame. Reuses verify_output."""
    if str(mode).lower() == "off":
        return _skip("av_offset", limit=0, mode="off", note="gate=off")
    if not path or not os.path.isfile(path):
        return _missing("av_offset", limit=0, mode=mode, error=f"file not found: {path}")
    checked = verify or verify_output(
        path,
        decode=False,
        measure_loudness=False,
        measure_head_black=False,
        expect_audio=False,
    )
    probe = checked.get("probe") or {}
    offset = checked.get("av_offset_ms")
    fps = float(probe.get("fps") or 30.0) or 30.0
    frame_ms = 1000.0 / fps
    limit_ms = max(frame_ms, AAC_PRIMING_MS)
    if offset is None:
        if not probe.get("has_audio") or not probe.get("has_video"):
            return _skip("av_offset", limit=round(limit_ms, 3), mode=mode, note="need audio and video")
        return _missing("av_offset", limit=round(limit_ms, 3), mode=mode, error="av_offset_ms missing")
    value = round(float(offset), 3)
    passed = abs(value) < limit_ms
    return check_record(
        "av_offset",
        passed=passed,
        value=value,
        limit=round(limit_ms, 3),
        mode=mode,
        frame_ms=round(frame_ms, 3),
        detail=None if passed else f"A/V offset {value:.1f} ms >= {limit_ms:.1f} ms (1 frame or AAC priming)",
        path=os.path.abspath(path),
    )


def check_loudness(
    path: str,
    *,
    target_lufs: float = DEFAULT_LUFS,
    tolerance_lu: float = DEFAULT_LU_TOLERANCE,
    true_peak_limit: float = DEFAULT_TRUE_PEAK,
    measured: dict[str, Any] | None = None,
    mode: str = "fail",
) -> dict[str, Any]:
    """Integrated loudness within ±tolerance of target, true peak at or under the limit."""
    if str(mode).lower() == "off":
        return _skip("loudness", limit=float(tolerance_lu), mode="off", note="gate=off")
    if not path or not os.path.isfile(path):
        return _missing("loudness", limit=float(tolerance_lu), mode=mode, error=f"file not found: {path}")
    loud = measured or measure_loudness(path)
    if loud.get("has_audio") is False:
        return _skip("loudness", limit=float(tolerance_lu), mode=mode, note="no audio stream")
    if not loud.get("ok"):
        return _missing("loudness", limit=float(tolerance_lu), mode=mode, error=loud.get("error") or "loudness failed")
    integrated = loud.get("integrated_lufs")
    peak = loud.get("true_peak_dbtp")
    if integrated is None:
        return _missing("loudness", limit=float(tolerance_lu), mode=mode, error="no integrated LUFS")
    delta = abs(float(integrated) - float(target_lufs))
    lufs_ok = delta <= float(tolerance_lu)
    peak_ok = peak is None or float(peak) <= float(true_peak_limit)
    passed = lufs_ok and peak_ok
    parts = []
    if not lufs_ok:
        parts.append(f"I {integrated} LUFS is {delta:.2f} LU from {target_lufs} (limit ±{tolerance_lu})")
    if not peak_ok:
        parts.append(f"true peak {peak} dBTP > {true_peak_limit}")
    return check_record(
        "loudness",
        passed=passed,
        value=round(float(integrated), 3),
        limit=float(tolerance_lu),
        mode=mode,
        target_lufs=float(target_lufs),
        true_peak_dbtp=peak,
        true_peak_limit=float(true_peak_limit),
        detail="; ".join(parts) or None,
        path=os.path.abspath(path),
    )


def _parse_black(text: str) -> list[dict[str, float]]:
    rows: list[dict[str, float]] = []
    for match in _BLACK_RE.finditer(text):
        rows.append(
            {
                "start_s": float(match.group(1)),
                "end_s": float(match.group(2)),
                "seconds": float(match.group(3)),
            }
        )
    return rows


def _parse_freeze(text: str, duration: float) -> list[dict[str, float]]:
    """Parse freezedetect log lines.

    ffmpeg often emits only ``freeze_start`` when a freeze runs to EOF, so
    unmatched starts are closed against ``duration``.
    """
    starts = [float(m.group(1)) for m in _FREEZE_START_RE.finditer(text)]
    ends = [float(m.group(1)) for m in _FREEZE_END_RE.finditer(text)]
    durs = [float(m.group(1)) for m in _FREEZE_DUR_RE.finditer(text)]
    rows: list[dict[str, float]] = []
    n = max(len(starts), len(durs), len(ends))
    for i in range(n):
        start = starts[i] if i < len(starts) else 0.0
        if i < len(durs):
            seconds = durs[i]
            end = ends[i] if i < len(ends) else start + seconds
        elif i < len(ends):
            end = ends[i]
            seconds = max(0.0, end - start)
        else:
            end = float(duration)
            seconds = max(0.0, end - start)
        rows.append({"start_s": start, "end_s": end, "seconds": seconds})
    return rows


def _ffmpeg_detect(path: str, filtergraph: str) -> str:
    proc = run(
        [
            which_ffmpeg("ffmpeg"),
            "-hide_banner",
            "-i",
            path,
            "-an",
            "-vf",
            filtergraph,
            "-f",
            "null",
            "-",
        ],
        timeout=120,
    )
    return proc.stderr or proc.stdout or ""


def check_black_frozen(
    path: str,
    *,
    max_stretch_s: float = DEFAULT_BLACK_FROZEN_S,
    probe: dict[str, Any] | None = None,
    mode: str = "fail",
) -> dict[str, Any]:
    """Fail on a black or mid-file freeze stretch longer than ``max_stretch_s``.

    A still (the whole file is one freeze) is not a freeze-frame insert.
    """
    if str(mode).lower() == "off":
        return _skip("black_frozen", limit=float(max_stretch_s), mode="off", note="gate=off")
    if not path or not os.path.isfile(path):
        return _missing("black_frozen", limit=float(max_stretch_s), mode=mode, error=f"file not found: {path}")
    info = probe or probe_media(path)
    if not info.get("ok"):
        return _missing("black_frozen", limit=float(max_stretch_s), mode=mode, error=info.get("error") or "probe failed")
    if not info.get("has_video"):
        return _skip("black_frozen", limit=float(max_stretch_s), mode=mode, note="no video stream")
    duration = float(info.get("stream_max_duration_seconds") or info.get("duration_seconds") or 0)
    try:
        black_text = _ffmpeg_detect(path, f"blackdetect=d={max_stretch_s}:pix_th=0.10")
        freeze_text = _ffmpeg_detect(path, f"freezedetect=n=0.003:d={max_stretch_s}")
    except FfmpegError as exc:
        return _missing("black_frozen", limit=float(max_stretch_s), mode=mode, error=str(exc))
    blacks = _parse_black(black_text)
    freezes = _parse_freeze(freeze_text, duration)
    # Whole-file still (freeze from the first frames covering the clip): not an insert.
    freezes = [
        row
        for row in freezes
        if not (
            row["start_s"] <= 0.1
            and row["seconds"] >= max(0.0, duration - 0.1)
        )
    ]
    stretches = [{"kind": "black", **row} for row in blacks] + [
        {"kind": "frozen", **row} for row in freezes
    ]
    worst = max(stretches, key=lambda r: r["seconds"], default=None)
    limit = float(max_stretch_s)
    value = round(float(worst["seconds"]), 3) if worst else 0.0
    at_s = round(float(worst["start_s"]), 3) if worst else None
    passed = worst is None or value <= limit
    detail = None
    if not passed and worst is not None:
        detail = f"{worst['kind']} stretch {value:.2f}s > {limit:.2f}s at {at_s}s"
    return check_record(
        "black_frozen",
        passed=passed,
        value=value,
        limit=limit,
        at_s=at_s,
        mode=mode,
        stretches=stretches,
        detail=detail,
        path=os.path.abspath(path),
    )


def _astats_peak_db(path: str) -> float | None:
    try:
        proc = run(
            [
                which_ffmpeg("ffmpeg"),
                "-hide_banner",
                "-i",
                path,
                "-af",
                "astats=metadata=1:reset=1",
                "-f",
                "null",
                "-",
            ],
            timeout=120,
        )
    except FfmpegError:
        return None
    text = proc.stderr or proc.stdout or ""
    peaks = [float(m.group(1)) for m in _ASTATS_PEAK.finditer(text)]
    if not peaks:
        return None
    return max(peaks)


def check_clipped_audio(
    path: str,
    *,
    peak_limit: float = CLIP_TRUE_PEAK,
    measured: dict[str, Any] | None = None,
    mode: str = "fail",
) -> dict[str, Any]:
    """Fail when true peak (or sample peak) reaches 0 dBFS."""
    if str(mode).lower() == "off":
        return _skip("clipped_audio", limit=float(peak_limit), mode="off", note="gate=off")
    if not path or not os.path.isfile(path):
        return _missing("clipped_audio", limit=float(peak_limit), mode=mode, error=f"file not found: {path}")
    loud = measured or measure_loudness(path)
    if loud.get("has_audio") is False:
        return _skip("clipped_audio", limit=float(peak_limit), mode=mode, note="no audio stream")
    peak = loud.get("true_peak_dbtp") if loud.get("ok") else None
    if peak is None:
        peak = _astats_peak_db(path)
    if peak is None:
        return _missing("clipped_audio", limit=float(peak_limit), mode=mode, error="could not measure peak")
    value = round(float(peak), 3)
    passed = value < float(peak_limit)
    return check_record(
        "clipped_audio",
        passed=passed,
        value=value,
        limit=float(peak_limit),
        mode=mode,
        detail=None if passed else f"peak {value} dBTP >= {peak_limit} (clipped)",
        path=os.path.abspath(path),
    )
