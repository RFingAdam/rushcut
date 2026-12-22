"""Rushcut MCP: editor-agnostic FastMCP server for AI-driven video editing.

Run with: python -m rushcut
(Deprecated aliases: python -m cutrelay, python -m vegas_director_mcp,
python -m nle_mcp)

Set DIRECTOR_EDITOR to `ffmpeg` (headless), `vegas` (MAGIX VEGAS Pro, default
for existing installs), `resolve` (DaVinci Resolve Studio 21.1+), or `otio`
(OTIO/FCPXML/MLT timeline I/O).
"""
from __future__ import annotations

import os
from typing import Any

from fastmcp import FastMCP

from . import tools

SERVER_NAME = "Rushcut MCP"
# Older names some clients may have keyed their config on. The MCP server
# name is display-only, so these are documented, not enforced.
LEGACY_SERVER_NAMES = ("CutRelay MCP", "cutrelay-mcp", "nle-mcp", "vegas-director-mcp", "vegas-director")

mcp = FastMCP(SERVER_NAME)

_REMOVED_IP = (
    "Removed from this public bridge. Highlight ranking, Shorts recipes, and "
    "clip-selection heuristics are not included here. Use probe_media, "
    "detect_scenes, analyze_audio, cut_media / concat_media / reframe_media, "
    "and the FFmpeg or NLE backends. See docs/MIGRATION.md."
)


def _removed(tool: str) -> dict:
    return {"ok": False, "error": _REMOVED_IP, "removed": True, "tool": tool}


@mcp.tool()
def ping() -> dict:
    """Ping the current editor backend."""
    return tools.ping()


@mcp.tool()
def host_info() -> dict:
    """Host version, mode (script vs extension), and request count."""
    return tools.host_info()


@mcp.tool()
def get_project_state() -> dict:
    """Get timeline length, tracks, and events from the open project."""
    return tools.get_project_state()


@mcp.tool()
def get_selected_events() -> dict:
    """List currently selected timeline events with track_index and event_index."""
    return tools.get_selected_events()


@mcp.tool()
def save_project(path: str | None = None) -> dict:
    """Save the current project. Optional path to Save As."""
    return tools.save_project(path)


@mcp.tool()
def export_timeline(
    path: str,
    fmt: str | None = None,
    timeline: dict[str, Any] | str | None = None,
) -> dict:
    """Export the current timeline (or an edit.json) as OTIO, FCPXML, MLT, FCP7 xmeml, or chapters.

    fmt='xmeml' writes Final Cut Pro 7 XML for Premiere / Resolve / older NLEs.
    Markers become each format's native marker element, plus .chapters.txt / .chapters.srt.
    """
    return tools.export_timeline(path, fmt=fmt, timeline=timeline)


@mcp.tool()
def add_track(type: str = "video", name: str = "", index: int | None = None) -> dict:
    """Add a video or audio track. type is 'video' or 'audio'."""
    return tools.add_track(type=type, name=name, index=index)


@mcp.tool()
def set_track_composite_level(track_index: int, level: float) -> dict:
    """Set a video track CompositeLevel (0..1 track opacity)."""
    return tools.set_track_composite_level(track_index, level)


@mcp.tool()
def import_media(path: str) -> dict:
    """Import a media file into the project media pool. Absolute Windows path."""
    return tools.import_media(path)


@mcp.tool()
def place_media(
    path: str,
    track_index: int,
    start_seconds: float = 0.0,
    length_seconds: float = -1.0,
) -> dict:
    """Place media on a timeline track. Host chooses video/audio from track type. length_seconds=-1 uses full media length."""
    return tools.place_media(path, track_index, start_seconds, length_seconds)


@mcp.tool()
def add_video_event(
    track_index: int,
    media_path: str,
    start_seconds: float = 0.0,
    length_seconds: float = -1.0,
) -> dict:
    """Place a video clip on a video track. length_seconds=-1 uses full media length."""
    return tools.add_video_event(track_index, media_path, start_seconds, length_seconds)


@mcp.tool()
def add_audio_event(
    track_index: int,
    media_path: str,
    start_seconds: float = 0.0,
    length_seconds: float = -1.0,
) -> dict:
    """Place an audio clip on an audio track."""
    return tools.add_audio_event(track_index, media_path, start_seconds, length_seconds)


@mcp.tool()
def add_title(
    track_index: int,
    start_seconds: float,
    length_seconds: float,
    text: str,
    preset: str | None = "(Default)",
) -> dict:
    """Add native Titles & Text generator event and set OFX Text via RTF. Soft-fails if generator missing (use PNG overlays)."""
    return tools.add_title(track_index, start_seconds, length_seconds, text, preset)


@mcp.tool()
def trim_event(
    track_index: int,
    event_index: int,
    start_seconds: float | None = None,
    length_seconds: float | None = None,
    take_offset_seconds: float | None = None,
) -> dict:
    """Trim or set length/take offset of an existing event. Omit a field to leave it unchanged."""
    return tools.trim_event(
        track_index, event_index, start_seconds, length_seconds, take_offset_seconds
    )


@mcp.tool()
def move_event(track_index: int, event_index: int, start_seconds: float) -> dict:
    """Move an event to a new start time on its track."""
    return tools.move_event(track_index, event_index, start_seconds)


@mcp.tool()
def delete_event(track_index: int, event_index: int) -> dict:
    """Delete an event from a track."""
    return tools.delete_event(track_index, event_index)


@mcp.tool()
def set_motion_keyframes(
    track_index: int,
    event_index: int,
    keyframes: list[dict[str, Any]],
    reset: bool = True,
) -> dict:
    """Set VideoMotion pan/crop keyframes. Each item: {at_seconds, scale, pan_x, pan_y}. scale 1.0=identity; 1.4~=zoom-in. pan -1..1."""
    return tools.set_motion_keyframes(track_index, event_index, keyframes, reset)


@mcp.tool()
def set_event_fades(
    track_index: int,
    event_index: int,
    fade_in_seconds: float | None = None,
    fade_out_seconds: float | None = None,
    dissolve: bool = False,
    curve: str = "smooth",
    reciprocal_curve: str | None = None,
) -> dict:
    """Set event FadeIn/FadeOut lengths and curve. dissolve=true attaches Dissolve transition (video)."""
    return tools.set_event_fades(
        track_index,
        event_index,
        fade_in_seconds,
        fade_out_seconds,
        dissolve,
        curve,
        reciprocal_curve,
    )


@mcp.tool()
def set_event_opacity(track_index: int, event_index: int, opacity: float) -> dict:
    """Set video event opacity via FadeIn.Gain (0..1)."""
    return tools.set_event_opacity(track_index, event_index, opacity)


@mcp.tool()
def set_envelope_points(
    track_index: int,
    envelope_type: str,
    points: list[dict[str, Any]],
) -> dict:
    """Create/update Volume (audio) or CompositeLevel (video) envelope points: [{at_seconds, value, curve}]."""
    return tools.set_envelope_points(track_index, envelope_type, points)


@mcp.tool()
def render_start(
    output_path: str | None = None,
    template_name: str | None = None,
    renderer_name: str | None = None,
    start_seconds: float | None = None,
    length_seconds: float | None = None,
    async_render: bool = True,
) -> dict:
    """Start a render on the current backend. Default async=True; poll with render_status."""
    return tools.render_start(
        output_path, template_name, renderer_name, start_seconds, length_seconds, async_render
    )


@mcp.tool()
def transport_play() -> dict:
    """Start playback (live NLE backends)."""
    return tools.transport_play()


@mcp.tool()
def transport_stop() -> dict:
    """Stop playback (live NLE backends)."""
    return tools.transport_stop()


@mcp.tool()
def transport_seek(seconds: float) -> dict:
    """Move the cursor to an absolute time in seconds."""
    return tools.transport_seek(seconds)


@mcp.tool()
def new_project(
    save_current_to: str | None = None,
    discard_unsaved: bool = False,
    project_id: str | None = None,
) -> dict:
    """Start an empty project. Saves the open one to save_current_to first, or pass discard_unsaved=True.

    Extension edits may not set VEGAS's dirty `*`. A project with content that
    was not created by rushcut this session also needs ``project_id``.
    """
    return tools.new_project(save_current_to, discard_unsaved, project_id)


@mcp.tool()
def open_project(
    path: str,
    save_current_to: str | None = None,
    discard_unsaved: bool = False,
    project_id: str | None = None,
) -> dict:
    """Open a .veg (saves or discards the open project first)."""
    return tools.open_project(path, save_current_to, discard_unsaved, project_id)


@mcp.tool()
def list_media() -> dict:
    """List the media pool with offline status and alpha mode."""
    return tools.list_media()


@mcp.tool()
def replace_media(old_path: str, new_path: str) -> dict:
    """Replace every use of one media file with another (e.g. .mkv -> remuxed .mp4)."""
    return tools.replace_media(old_path, new_path)


@mcp.tool()
def set_media_alpha(alpha: str = "Straight", path: str | None = None, path_contains: str | None = None) -> dict:
    """Set alpha interpretation for a file or every file whose path contains a string."""
    return tools.set_media_alpha(alpha, path, path_contains)


@mcp.tool()
def set_track_props(track_index: int, name: str | None = None, mute: bool | None = None, solo: bool | None = None,
                    volume: float | None = None) -> dict:
    """Rename/mute/solo a track, or set an audio track's volume (linear, 1.0 = 0 dB)."""
    return tools.set_track_props(track_index, name, mute, solo, volume)


@mcp.tool()
def clear_track_events(track_index: int) -> dict:
    """Delete every event on a track."""
    return tools.clear_track_events(track_index)


@mcp.tool()
def clear_envelope(track_index: int, envelope_type: str = "Volume") -> dict:
    """Remove a track envelope (Volume, CompositeLevel, ...)."""
    return tools.clear_envelope(track_index, envelope_type)


@mcp.tool()
def set_event_gain(track_index: int, event_index: int, gain_db: float | None = None, gain: float | None = None,
                   normalize: bool | None = None) -> dict:
    """Set an audio event's gain (dB or linear) and/or normalize."""
    return tools.set_event_gain(track_index, event_index, gain_db, gain, normalize)


@mcp.tool()
def list_render_templates(
    renderer_contains: str = "",
    template_contains: str = "",
    limit: int = 200,
    offset: int = 0,
) -> dict:
    """List renderer + template names (use the exact names with render_start).

    ``limit=0`` returns the full list. ``offset`` pages. Default 200 is a
    browse cap; ``render_with_preset`` walks the whole set.
    """
    return tools.list_render_templates(renderer_contains, template_contains, limit, offset)


@mcp.tool()
def set_project_video(width: int | None = None, height: int | None = None, frame_rate: float | None = None) -> dict:
    """Set the open project's video size / frame rate (e.g. 1080x1920 for 9:16)."""
    return tools.set_project_video(width, height, frame_rate)


@mcp.tool()
def ensure_host(project_path: str | None = None) -> dict:
    """Reach the current editor, launching a live host if that backend needs one. Reports used_mode."""
    return tools.ensure_host(project_path)


@mcp.tool()
def probe_media(path: str) -> dict:
    """ffprobe a media file (duration, size, fps, audio). Does not need an NLE."""
    from .analysis.probe import probe_media as _probe

    return _probe(path)


@mcp.tool()
def detect_scenes(path: str, threshold: float = 0.3) -> dict:
    """ffmpeg scene cuts. Does not need an NLE."""
    from .analysis.scenes import detect_scenes as _detect

    return _detect(path, threshold)


@mcp.tool()
def analyze_audio(path: str, spike_ratio: float = 2.2, max_spikes: int = 40) -> dict:
    """Windowed loudness/peaks. Does not need an NLE."""
    from .analysis.audio import analyze_audio as _audio

    return _audio(path, spike_ratio=spike_ratio, max_spikes=max_spikes)


@mcp.tool()
def score_hook(path: str, window_s: float = 3.0) -> dict:
    """Score the opening window of a clip: motion, loudness rise, first-second speech, card, face, 0-1 hook score. No NLE."""
    from .analysis.hook import score_hook as _score

    return _score(path, window_s=window_s)


@mcp.tool()
def transcribe_media(
    path: str | None = None,
    model_size: str = "base",
    language: str | None = "en",
    start_seconds: float | None = None,
    end_seconds: float | None = None,
    diarize: bool | str = False,
    words: list[dict[str, Any]] | None = None,
    turns: list[dict[str, Any]] | None = None,
    offset_map: list[dict[str, Any]] | None = None,
    session_start: float | None = None,
    session_end: float | None = None,
    session_seconds: float | None = None,
    initial_prompt: str | None = None,
    cache_dir: str | None = None,
    no_cache: bool = False,
    json_path: str | None = None,
    run_dir: str | None = None,
    chunk_seconds: float | None = None,
    tracks: dict[str, Any] | None = None,
    lexicon: list[str] | None = None,
) -> dict:
    """Word-timestamp transcript, optional speaker diarization. Soft-fails if Whisper is missing.

    Pass `words` to skip Whisper (cached transcript). `diarize` is false, true/'auto',
    'stereo' (L/R channels), or 'pyannote' if that extra is installed. Turns may be
    supplied directly. Slice with start_seconds/end_seconds; times stay source-absolute.
    Long files are chunked, drift-checked, and cached when cache_dir/run_dir is set.
    offset_map + session_start/session_end accept stitch_session time.
    `initial_prompt` / lexicon are forwarded to Whisper for vocabulary.
    `tracks` ({mic, mix}) labels words host/other/overlap from separate audio streams.
    """
    from .analysis.transcript import analyze_transcript as _analyze

    return _analyze(
        path,
        words=words,
        turns=turns,
        model_size=model_size,
        language=language,
        start_seconds=start_seconds,
        end_seconds=end_seconds,
        diarize=diarize,
        offset_map=offset_map,
        session_start=session_start,
        session_end=session_end,
        session_seconds=session_seconds,
        initial_prompt=initial_prompt,
        cache_dir=cache_dir,
        no_cache=no_cache,
        json_path=json_path,
        run_dir=run_dir,
        chunk_seconds=chunk_seconds,
        tracks=tracks,
        lexicon=lexicon,
    )


@mcp.tool()
def generate_captions(
    path: str | None = None,
    segments: list[dict[str, Any]] | None = None,
    words: list[dict[str, Any]] | None = None,
    output_dir: str | None = None,
    style: str = "default",
    group_words: bool = True,
    max_chars: int | None = None,
    max_words: int = 4,
    max_gap: float = 0.5,
    extend_seconds: float = 0.35,
    split_on_punctuation: bool = True,
    mask_words: list[str] | None = None,
    uppercase: bool | None = None,
    outline: int | None = None,
    shadow: int | None = None,
    margin_v: int | None = None,
    fix_map: dict[str, str] | None = None,
    keep_windows: list[dict[str, Any]] | None = None,
    active_word: bool = False,
    initial_prompt: str | None = None,
    speakers: list[str] | None = None,
    speaker_styles: dict[str, str] | None = None,
) -> dict:
    """Write SRT + ASS. style is 'default' (16:9) or 'vertical' (9:16). No NLE.

    Chunks word timestamps by max_chars / max_words / max_gap / punctuation,
    then extends each cue ~0.35 s without overlapping the next. fix_map and
    keep_windows run before chunking. mask_words returns masked_spans for
    bleeps. active_word writes a karaoke-style ASS preset.
    """
    from .analysis.captions import generate_captions as _caps

    return _caps(
        path,
        segments,
        words,
        output_dir,
        style,
        group_words,
        max_chars=max_chars,
        max_words=max_words,
        max_gap=max_gap,
        extend_seconds=extend_seconds,
        split_on_punctuation=split_on_punctuation,
        mask_words=mask_words,
        uppercase=uppercase,
        outline=outline,
        shadow=shadow,
        margin_v=margin_v,
        fix_map=fix_map,
        keep_windows=keep_windows,
        active_word=active_word,
        initial_prompt=initial_prompt,
        speakers=speakers,
        speaker_styles=speaker_styles,
    )


@mcp.tool()
def burn_captions(
    media_path: str,
    ass_path: str,
    output_path: str | None = None,
    timeout: float | None = None,
    preset: str = "medium",
    crf: int = 23,
) -> dict:
    """Burn ASS captions into a new MP4 with ffmpeg. No NLE.

    timeout / preset / crf are parameters. Default timeout scales with
    program length (no fixed 300 s cap).
    """
    from .analysis.captions import burn_captions as _burn

    return _burn(media_path, ass_path, output_path, timeout=timeout, preset=preset, crf=crf)


@mcp.tool()
def cut_media(
    path: str | None = None,
    start_seconds: float = 0.0,
    end_seconds: float | None = None,
    output_path: str | None = None,
    length_seconds: float | None = None,
    offset_map: list[dict[str, Any]] | None = None,
    session_start: float | None = None,
    session_end: float | None = None,
) -> dict:
    """Trim a media file to a time range with ffmpeg. No NLE.

    Pass offset_map + session_start/session_end to cut in stitch_session time.
    """
    from .analysis.edit_ops import cut_media as _cut

    return _cut(
        path,
        start_seconds,
        end_seconds,
        output_path,
        length_seconds,
        offset_map=offset_map,
        session_start=session_start,
        session_end=session_end,
    )


@mcp.tool()
def concat_media(
    paths: list[str],
    output_path: str,
    timeout: float | None = None,
    preset: str = "medium",
    crf: int = 23,
) -> dict:
    """Concatenate media files in order with ffmpeg. No NLE.

    Stream-copies when inputs share codec parameters; otherwise re-encodes
    with a quality preset (default medium/23). Timeout scales with length.
    """
    from .analysis.edit_ops import concat_media as _cat

    return _cat(paths, output_path, timeout=timeout, preset=preset, crf=crf)


@mcp.tool()
def reframe_media(
    path: str,
    width: int,
    height: int,
    output_path: str | None = None,
    pan_x: float = 0.0,
    pan_y: float = 0.0,
    scale: float = 1.0,
) -> dict:
    """Cover-crop a file to width x height (optional pan/zoom). No NLE."""
    from .analysis.edit_ops import reframe_media as _ref

    return _ref(path, width, height, output_path, pan_x, pan_y, scale)


@mcp.tool()
def mix_audio(paths: list[str], output_path: str, normalize_mix: bool = False) -> dict:
    """Mix audio from one or more files with ffmpeg. No NLE."""
    from .analysis.edit_ops import mix_audio as _mix

    return _mix(paths, output_path, normalize_mix=normalize_mix)


@mcp.tool()
def normalize_audio(
    path: str,
    output_path: str | None = None,
    integrated_lufs: float = -16.0,
) -> dict:
    """Loudness-normalize a file with ffmpeg loudnorm. No NLE."""
    from .analysis.edit_ops import normalize_audio as _norm

    return _norm(path, output_path, integrated_lufs)


@mcp.tool()
def add_music_bed(
    path: str,
    onto: str | None = None,
    output_path: str | None = None,
    gain: float = 1.0,
    duck_under: str | None = None,
    duck_db: float = -12.0,
    threshold: float = 0.02,
    ratio: float = 8.0,
    attack: float = 20.0,
    release: float = 200.0,
    fade_in: float = 0.5,
    fade_out: float = 0.5,
) -> dict:
    """Mix a music bed under a program with sidechain ducking and fades. No NLE."""
    from .analysis.audio_ops import add_music_bed as _bed

    return _bed(
        path,
        onto=onto,
        output_path=output_path,
        gain=gain,
        duck_under=duck_under,
        duck_db=duck_db,
        threshold=threshold,
        ratio=ratio,
        attack=attack,
        release=release,
        fade_in=fade_in,
        fade_out=fade_out,
    )


@mcp.tool()
def bleep_spans(
    path: str,
    spans: list[dict[str, Any]],
    output_path: str | None = None,
    mode: str = "tone",
    freq: float = 1000.0,
) -> dict:
    """Replace time spans with a tone, silence, or reversed audio. Accepts masked_spans. No NLE."""
    from .analysis.audio_ops import bleep_spans as _bleep

    return _bleep(path, spans, output_path=output_path, mode=mode, freq=freq)


@mcp.tool()
def insert_audio(
    path: str,
    clip: str,
    at: float,
    output_path: str | None = None,
    duck_db: float = -6.0,
    ramp_ms: float = 200.0,
    ramp_shape: str = "raised_cosine",
) -> dict:
    """Insert a voice line into a mix and duck the bed with smooth ramps. No NLE."""
    from .analysis.audio_ops import insert_audio as _ins

    return _ins(path, clip, at, output_path=output_path, duck_db=duck_db, ramp_ms=ramp_ms, ramp_shape=ramp_shape)


@mcp.tool()
def replace_audio_span(
    path: str,
    old_clip: str,
    new_clip: str | None = None,
    output_path: str | None = None,
    at: float | None = None,
    search_samples: int = 64,
) -> dict:
    """Find a previously inserted line (± a few samples) and swap it. No NLE."""
    from .analysis.audio_ops import replace_audio_span as _rep

    return _rep(path, old_clip, new_clip=new_clip, output_path=output_path, at=at, search_samples=search_samples)


@mcp.tool()
def loop_fades(
    path: str,
    in_s: float = 0.2,
    out_s: float = 0.2,
    output_path: str | None = None,
) -> dict:
    """Optional matching fades to silence + black. Do not apply to looping Shorts. No NLE."""
    from .analysis.audio_ops import loop_fades as _loop

    return _loop(path, in_s=in_s, out_s=out_s, output_path=output_path)


@mcp.tool()
def apply_timeline(
    effect: str | None = None,
    path: str | None = None,
    output_path: str | None = None,
    track_index: int | None = None,
    replace_media: bool = True,
    params: dict[str, Any] | None = None,
    edit_json: str | dict[str, Any] | None = None,
    output: str | None = None,
    backend: str | None = None,
) -> dict:
    """Render an edit.json timeline, or run a named file-level audio effect.

    Pass ``edit_json`` (path or object) and ``output`` for the declarative
    multi-segment renderer. Pass ``effect`` (music_bed / bleep / ...) for
    the older file-level audio ops.
    """
    from .edit import apply_timeline as _apply

    return _apply(
        effect,
        path=path,
        output_path=output_path,
        track_index=track_index,
        replace_media=replace_media,
        edit_json=edit_json,
        output=output,
        backend=backend,
        **(params or {}),
    )


@mcp.tool()
def master_audio(
    path: str,
    output_path: str | None = None,
    target_i: float = -14.0,
    target_tp: float = -1.5,
    target_lra: float = 11.0,
    encode_aware: bool = True,
) -> dict:
    """Two-pass loudnorm, limiter, encode-aware true peak. Video is copied. No NLE."""
    from .analysis.loudness import master_audio as _master

    return _master(
        path,
        output_path=output_path,
        target_i=target_i,
        target_tp=target_tp,
        target_lra=target_lra,
        encode_aware=encode_aware,
    )


@mcp.tool()
def analyze_noise_floor(
    path: str,
    window_seconds: float = 1.0,
    prominence_db: float = 12.0,
) -> dict:
    """Per-window band floor dB and detected tonal lines (mid vs side). No NLE."""
    from .analysis.cleanup import analyze_noise_floor as _floor

    return _floor(path, window_seconds=window_seconds, prominence_db=prominence_db)


@mcp.tool()
def audio_cleanup(
    path: str,
    output_path: str | None = None,
    notches: list[dict[str, Any]] | None = None,
    hp_hz: float = 80.0,
    adaptive_tonal: bool = True,
    ms_mode: bool = False,
    max_reduction_db: float = 24.0,
    comparison_clip: bool = False,
    voice_separate: bool = False,
) -> dict:
    """Notch, high-pass, optional adaptive tonal-line and mid/side drone reduction. No NLE."""
    from .analysis.cleanup import audio_cleanup as _clean

    return _clean(
        path,
        output_path=output_path,
        notches=notches,
        hp_hz=hp_hz,
        adaptive_tonal=adaptive_tonal,
        ms_mode=ms_mode,
        max_reduction_db=max_reduction_db,
        comparison_clip=comparison_clip,
        voice_separate=voice_separate,
    )


@mcp.tool()
def list_story_formats(summary_only: bool = False) -> dict:
    """Game-agnostic long-form story formats: titles, thumbnail, 0-15 s hook, spine, pacing targets. No NLE."""
    from .formats import list_story_formats as _list

    return _list(summary_only=summary_only)


@mcp.tool()
def plan_story_edit(
    format_id: str,
    beats: list[dict[str, Any]],
    target_minutes: float,
    slots: dict[str, Any] | None = None,
    vo_gap_seconds: float = 8.0,
    max_sections: int | None = None,
) -> dict:
    """Beat sheet from footage beats [{t_sec, label, value?}]: cold open, sections ending on values, YouTube chapters, VO slots, titles. No NLE."""
    from .formats import plan_story_edit as _plan

    return _plan(
        format_id,
        beats,
        target_minutes,
        slots=slots,
        vo_gap_seconds=vo_gap_seconds,
        max_sections=max_sections,
    )


@mcp.tool()
def chapters_from_beats(
    beats: list[dict[str, Any]],
    total_seconds: float | None = None,
    min_chapter_seconds: float = 10.0,
    intro_title: str = "Intro",
) -> dict:
    """YouTube chapters from edited-timeline beats [{t_sec, label, value?}]: first at 0:00, 3+, each 10 s+. No NLE."""
    from .formats import chapters_from_beats as _chapters

    return _chapters(beats, total_seconds, min_chapter_seconds, intro_title)


@mcp.tool()
def measure_pacing(
    media_path: str,
    dead_threshold_s: float = 8.0,
    promise_keywords: list[str] | None = None,
    model_size: str = "base",
    language: str | None = "en",
    keywords: list[str] | None = None,
    words: list[dict[str, Any]] | None = None,
) -> dict:
    """Narration pacing via local Whisper: wpm, dead stretches, longest gap, words in first 15 s, time to promise. No NLE."""
    from .analysis.pacing import measure_pacing as _pacing

    return _pacing(
        media_path,
        dead_threshold_s,
        promise_keywords,
        model_size,
        language,
        keywords=keywords,
        words=words,
    )


@mcp.tool()
def repair_media(path: str, output_path: str | None = None) -> dict:
    """Stream-copy remux an unfinalized recording. Never modifies the source."""
    from .analysis.session import repair_media as _repair

    return _repair(path, output_path)


@mcp.tool()
def file_still_writing(path: str, window_s: float = 2.0, poll_s: float = 0.0) -> dict:
    """True when a recording's size or mtime changed within window_s."""
    from .analysis.probe import file_still_writing as _growing

    return _growing(path, window_s=window_s, poll_s=poll_s)


@mcp.tool()
def attribute_speakers(
    path: str,
    tracks: dict[str, Any] | None = None,
    transcript: dict[str, Any] | list[dict[str, Any]] | None = None,
    words: list[dict[str, Any]] | None = None,
) -> dict:
    """Label transcript words host/other/overlap from separate mic and mix tracks."""
    from .analysis.speakers import attribute_speakers as _attr

    return _attr(path, tracks=tracks, transcript=transcript, words=words)


@mcp.tool()
def stitch_session(
    paths: list[str],
    gap_threshold_s: float = 600.0,
    output_path: str | None = None,
    session_index: int | None = None,
    remux_unfinalized: bool = True,
) -> dict:
    """Group recording files by gap, remux unfinalized MKVs, concat, return an offset map. No NLE."""
    from .analysis.session import stitch_session as _stitch

    return _stitch(
        paths,
        gap_threshold_s=gap_threshold_s,
        output_path=output_path,
        session_index=session_index,
        remux_unfinalized=remux_unfinalized,
    )


@mcp.tool()
def session_lookup(
    offset_map: list[dict[str, Any]],
    session_seconds: float,
) -> dict:
    """Map stitch_session time onto a source file and file-local time. No NLE."""
    from .analysis.session import lookup_session_time

    return lookup_session_time(offset_map, session_seconds)


@mcp.tool()
def detect_region_presence(
    path: str,
    box: dict[str, Any] | list[float],
    mode: str = "auto",
    sample_fps: float = 1.0,
    start_seconds: float | None = None,
    end_seconds: float | None = None,
    offset_map: list[dict[str, Any]] | None = None,
    session_seconds: float | None = None,
    session_end: float | None = None,
) -> dict:
    """Per-second overlay or face presence in a region box. CPU Haar or variance/edge fallback. No NLE."""
    from .analysis.region import detect_region_presence as _detect

    return _detect(
        path,
        box,
        mode=mode,
        sample_fps=sample_fps,
        start_seconds=start_seconds,
        end_seconds=end_seconds,
        offset_map=offset_map,
        session_seconds=session_seconds,
        session_end=session_end,
    )


@mcp.tool()
def read_screen_regions(
    path: str,
    regions: list[dict[str, Any]] | None = None,
    fps: float = 2.0,
    start_seconds: float | None = None,
    end_seconds: float | None = None,
    min_confidence: float = 0.95,
    change_threshold: float = 0.002,
    profile: dict[str, Any] | str | None = None,
    use_cache: bool = True,
) -> dict:
    """OCR named regions ({name, rect, whitelist?, numeric?}) over time; emit only changes [{t, region, text, confidence}]. Local tesseract (rushcut-mcp[ocr]). No NLE."""
    from .analysis.screen import read_screen_regions as _read

    return _read(
        path,
        regions,
        fps=fps,
        start_seconds=start_seconds,
        end_seconds=end_seconds,
        min_confidence=min_confidence,
        change_threshold=change_threshold,
        profile=profile,
        use_cache=use_cache,
    )


@mcp.tool()
def match_template(
    path: str,
    templates: list[Any] | None = None,
    regions: list[Any] | None = None,
    fps: float = 2.0,
    threshold: float = 0.8,
    min_duration: float = 0.5,
    merge_gap: float = 0.5,
    start_seconds: float | None = None,
    end_seconds: float | None = None,
    scale: float | None = None,
    profile: dict[str, Any] | str | None = None,
    use_cache: bool = True,
) -> dict:
    """Find fixed graphics (banner/icon PNGs) over time; return [{start, end, template, score, rect}] spans. Normalized cross-correlation, CPU. No NLE."""
    from .analysis.screen import match_template as _match

    return _match(
        path,
        templates,
        regions,
        fps=fps,
        threshold=threshold,
        min_duration=min_duration,
        merge_gap=merge_gap,
        start_seconds=start_seconds,
        end_seconds=end_seconds,
        scale=scale,
        profile=profile,
        use_cache=use_cache,
    )


@mcp.tool()
def check_loop(
    path: str,
    ssim_min: float = 0.85,
    audio_jump_db: float = 6.0,
    max_edge_fade_seconds: float = 0.08,
) -> dict:
    """SSIM last vs frame 1, audio wrap continuity, no forced edge fade. No NLE."""
    from .quality.loop import check_loop as _loop

    return _loop(
        path,
        ssim_min=ssim_min,
        audio_jump_db=audio_jump_db,
        max_edge_fade_seconds=max_edge_fade_seconds,
    )


@mcp.tool()
def verify_sync(
    video: str,
    source: str | None = None,
    source_start: float = 0.0,
    points: list[float] | None = None,
    window_seconds: float = 5.0,
    max_lag_ms: float = 250.0,
    audio_stream: int = 0,
    audio_tolerance_ms: float = 5.0,
    av_tolerance_ms: float = 20.0,
    check_video: bool = True,
) -> dict:
    """Audio/video offset of a file against a reference: sample-accurate audio cross-correlation plus exact-frame picture matching for stream-copied video (motion correlation otherwise). source_start is where the video begins on the source timeline. Positive = later than the source."""
    from .quality.sync import verify_sync as _verify

    return _verify(
        video,
        source=source,
        source_start=source_start,
        points=points,
        window_seconds=window_seconds,
        max_lag_ms=max_lag_ms,
        audio_stream=audio_stream,
        audio_tolerance_ms=audio_tolerance_ms,
        av_tolerance_ms=av_tolerance_ms,
        check_video=check_video,
    )


@mcp.tool()
def tape_audit(
    folder: str,
    tail_seconds: float = 20.0,
    end_mismatch_ms: float = 100.0,
    start_skew_ms: float = 100.0,
    workers: int = 2,
    extensions: list[str] | None = None,
) -> dict:
    """Cheap scan of a recording folder (packet timestamps only, no decode): audio ending away from video, start skew, unfinalized files and video timestamp gaps (dropped frames)."""
    from .quality.sync import tape_audit as _audit

    return _audit(
        folder,
        tail_seconds=tail_seconds,
        end_mismatch_ms=end_mismatch_ms,
        start_skew_ms=start_skew_ms,
        workers=workers,
        extensions=extensions,
    )


@mcp.tool()
def check_media(
    path: str,
    cuts: dict[str, Any] | list | str | None = None,
    transcript: dict[str, Any] | list | str | None = None,
    words: list[dict[str, Any]] | None = None,
    pad_seconds: float = 0.12,
    transcribe: bool = True,
    model_size: str = "base",
    language: str | None = "en",
) -> dict:
    """Integrated LUFS, true peak, duration, fps; re-transcribe the render and flag chopped words at joins."""
    from .quality.media import check_media as _media

    return _media(
        path,
        cuts=cuts,
        transcript=transcript,
        words=words,
        pad_seconds=pad_seconds,
        transcribe=transcribe,
        model_size=model_size,
        language=language,
    )


@mcp.tool()
def find_highlights(
    path: str,
    min_seconds: float = 20.0,
    max_seconds: float = 35.0,
    max_candidates: int = 8,
    scene_threshold: float = 0.3,
) -> dict:
    """Removed. Kept as a named stub so old clients get a migration error."""
    return _removed("find_highlights")


@mcp.tool()
def apply_crossfade(
    track_index: int,
    event_index: int,
    next_event_index: int | None = None,
    seconds: float = 0.4,
    dissolve: bool = True,
) -> dict:
    """Overlap two events and set reciprocal fades (optional Dissolve)."""
    from .edit.helpers import apply_crossfade as _xf

    return _xf(track_index, event_index, next_event_index, seconds, dissolve)


@mcp.tool()
def apply_ducking(
    music_track_index: int,
    voice_track_index: int,
    reduction_db: float = -12.0,
    pad_seconds: float = 0.15,
) -> dict:
    """Duck music Volume under voice-track events."""
    from .edit.helpers import apply_ducking as _duck

    return _duck(music_track_index, voice_track_index, reduction_db, pad_seconds)


@mcp.tool()
def apply_vertical_short(
    media_path: str,
    in_seconds: float,
    out_seconds: float,
    punch_at_seconds: float | None = None,
    punch_scale: float = 1.35,
    caption_cues: list[dict[str, Any]] | None = None,
    music_path: str | None = None,
    pan_x: float = 0.0,
) -> dict:
    """Removed. Use set_project_video, reframe_media, and timeline tools instead."""
    return _removed("apply_vertical_short")


@mcp.tool()
def propose_edit(
    media_path: str,
    in_seconds: float | None = None,
    out_seconds: float | None = None,
    vertical_short: bool = True,
    caption_cues: list[dict[str, Any]] | None = None,
    music_path: str | None = None,
) -> dict:
    """Removed. Place, trim, and inspect with the shared timeline tools instead."""
    return _removed("propose_edit")


@mcp.tool()
def render_status(job_id: str | None = None) -> dict:
    """Poll an async render started by render_start / render_with_preset."""
    return tools.render_status(job_id)


@mcp.tool()
def wait_for_render(job_id: str | None = None, timeout_seconds: float = 1800, poll_seconds: float = 1.5) -> dict:
    """Poll render.status until complete. MCP-side wait; does not block a live NLE UI thread."""
    return tools.wait_for_render(job_id, timeout_seconds, poll_seconds)


@mcp.tool()
def render_with_preset(
    output_path: str,
    preset: str = "vertical",
    start_seconds: float | None = None,
    length_seconds: float | None = None,
    edit_meta: dict[str, Any] | None = None,
    wait: bool = True,
    master: bool | None = None,
    timeline: dict[str, Any] | None = None,
) -> dict:
    """Named preset: async render, ffprobe verify, sidecar JSON.

    Size presets: vertical / 1080p / 4k. MP4 delivery presets with fixed
    x264 CRF 19 / AAC 192k 48 kHz / faststart args: vertical_30, hd_30,
    hd_60, uhd (checked field by field in verify.preset_checks).
    Pass master=true (or set master: true on the preset) to run two-pass
    master_audio on the rendered file. Pass timeline (edit.json) to store
    it in the sidecar for apply_timeline re-renders.
    """
    return tools.render_with_preset(
        output_path,
        preset,
        start_seconds=start_seconds,
        length_seconds=length_seconds,
        edit_meta=edit_meta,
        wait=wait,
        master=master,
        timeline=timeline,
    )


@mcp.tool()
def verify_output(
    path: str,
    expect_width: int | None = None,
    expect_height: int | None = None,
    expect_audio: bool = True,
    expect_duration: float | None = None,
    duration_tolerance: float = 0.6,
    preset: str | None = None,
) -> dict:
    """ffprobe + full-decode check (moov_ok, decode_errors, md5, fps_exact, LUFS).

    preset (e.g. vertical_30 / hd_60) checks size, fps, codecs, pix_fmt,
    sample rate and faststart; per-field results in preset_checks.
    """
    from .render.sidecar import verify_output as _verify

    return _verify(
        path,
        expect_width=expect_width,
        expect_height=expect_height,
        expect_audio=expect_audio,
        expect_duration=expect_duration,
        duration_tolerance=duration_tolerance,
        measure_loudness=True,
        measure_head_black=True,
        preset=preset,
    )


@mcp.tool()
def check_parity(
    approved: str,
    candidate: str,
    edit_regions: list | dict | str | None = None,
    regions: list | dict | str | None = None,
    time_map: list | dict | str | None = None,
    samples: int = 24,
    ssim_min: float = 0.95,
    mad_max: float = 3.0,
    presence_region: list | str | None = None,
    allow_new: float = 0.0,
    seek_tolerance: int = 0,
    with_loop: bool = False,
    with_loudness: bool = False,
    json_path: str | None = None,
) -> dict:
    """Compare a candidate re-render to an approved cut (SSIM/MAD layout parity).

    `rushcut check --parity APPROVED CANDIDATE` is the CLI. Writes JSON to
    json_path when given; never rely on shell redirection.
    """
    from .quality.parity import check_parity as _parity

    return _parity(
        approved,
        candidate,
        edit_regions=edit_regions,
        regions=regions,
        time_map=time_map,
        samples=samples,
        ssim_min=ssim_min,
        mad_max=mad_max,
        presence_region=presence_region,
        allow_new=allow_new,
        seek_tolerance=seek_tolerance,
        with_loop=with_loop,
        with_loudness=with_loudness,
        json_path=json_path,
    )


@mcp.tool()
def check_output(
    target: str | None = None,
    profile: str | None = None,
    transcript: dict[str, Any] | list | str | None = None,
    cuts: dict[str, Any] | list | str | None = None,
    edit: dict[str, Any] | str | None = None,
    applied_features: list[str] | None = None,
    sources: list | None = None,
    available_sources: list | None = None,
    pad_seconds: float | None = None,
    mode: str | None = None,
    must_include: list | dict | str | None = None,
    loop: bool = False,
    check_media_output: bool = False,
    envelope: dict[str, Any] | list | str | None = None,
    mic_audio: str | None = None,
    window_ms: float | None = None,
    voiced_threshold_db: float | None = None,
    ramp_pad_seconds: float | None = None,
    word_confidence_min: float | None = None,
    shift_ramps: bool = False,
    director_score: float | None = None,
    director_reason: str | None = None,
    version: str | None = None,
    chapters: list | dict | str | None = None,
    captions: str | dict | None = None,
) -> dict:
    """Public quality checks: speech boundaries, required features, source preference,
    required-event coverage, seam scoring, speed-ramp speech guard, optional
    loop-seam and check_media on the render, plus the objective gate (duration,
    A/V offset, loudness, black/freeze, dead air, first speech, captions,
    clipping, chapters) and an optional director 0-10 score.

    `rushcut check` is the CLI. Any director can pass a cut list to validate
    against a transcript (word timestamps + optional speakers). Failing check
    ids and values are returned as `feedback` for refine_until_pass.
    """
    from .cli import check_output as _check

    return _check(
        target=target,
        profile=profile,
        transcript=transcript,
        cuts=cuts,
        edit=edit,
        applied_features=applied_features,
        sources=sources,
        available_sources=available_sources,
        pad_seconds=pad_seconds,
        mode=mode,
        must_include=must_include,
        loop=loop,
        check_media_output=check_media_output,
        envelope=envelope,
        mic_audio=mic_audio,
        window_ms=window_ms,
        voiced_threshold_db=voiced_threshold_db,
        ramp_pad_seconds=ramp_pad_seconds,
        word_confidence_min=word_confidence_min,
        shift_ramps=shift_ramps,
        director_score=director_score,
        director_reason=director_reason,
        version=version,
        chapters=chapters,
        captions=captions,
    )


@mcp.tool()
def check_seams(
    cuts: dict[str, Any] | list | str | None = None,
    mic_audio: str | None = None,
    envelope: dict[str, Any] | list | str | None = None,
    words: dict[str, Any] | list | None = None,
    window_ms: float = 300.0,
    voiced_threshold_db: float = -32.0,
    fade_seconds: float = 0.04,
    keep_words: bool = True,
    max_shift_ms: float | None = None,
    mode: str = "fail",
) -> dict:
    """Score every cut against the mic envelope and word timestamps. Returns per-seam JSON plus a markdown table."""
    from .quality.seams import check_seams as _seams

    return _seams(
        cuts,
        mic_audio=mic_audio,
        envelope=envelope,
        words=words,
        window_ms=window_ms,
        voiced_threshold_db=voiced_threshold_db,
        fade_seconds=fade_seconds,
        keep_words=keep_words,
        max_shift_ms=max_shift_ms,
        mode=mode,
    )


@mcp.tool()
def snap_cuts(
    cuts: dict[str, Any] | list | str | None = None,
    mic_audio: str | None = None,
    envelope: dict[str, Any] | list | str | None = None,
    words: dict[str, Any] | list | None = None,
    window_ms: float = 300.0,
    voiced_threshold_db: float = -32.0,
    max_shift_ms: float | None = None,
    keep_words: bool = True,
    max_total_seconds: float | None = None,
) -> dict:
    """Snap voiced seams to the nearest envelope dip without dropping covered words or exceeding a length cap."""
    from .quality.seams import snap_cuts as _snap

    return _snap(
        cuts,
        mic_audio=mic_audio,
        envelope=envelope,
        words=words,
        window_ms=window_ms,
        voiced_threshold_db=voiced_threshold_db,
        max_shift_ms=max_shift_ms,
        keep_words=keep_words,
        max_total_seconds=max_total_seconds,
    )


@mcp.tool()
def check_speed_ramps(
    spec: dict[str, Any] | list | None = None,
    words: dict[str, Any] | list | None = None,
    pad_seconds: float = 0.08,
    confidence_min: float = 0.0,
    shift: bool = False,
    mode: str = "fail",
) -> dict:
    """Flag speed-ramp steps (1/2/4/6x) that overlap a word timestamp. Pad default 80 ms. Bleeped words count."""
    from .quality.ramps import check_speed_ramps as _ramps

    return _ramps(
        spec,
        words=words,
        pad_seconds=pad_seconds,
        confidence_min=confidence_min,
        shift=shift,
        mode=mode,
    )


@mcp.tool()
def run_edit(
    inputs: list[str] | str,
    profile: str,
    director: str | None = None,
    editor: str | None = None,
    out: str | None = None,
    run_dir: str | None = None,
    name: str | None = None,
    dry_run: bool = False,
    no_cache: bool = False,
    transcript: str | None = None,
    max_refine_passes: int | None = None,
    wait: bool = True,
) -> dict:
    """End to end: analyze, plan with a director, render, quality gate, auto-refine.

    `inputs` are media paths (first = main; `role=path` such as `mic=mic.wav`
    for a separate mic). `profile` is an id or a path. `editor` is ffmpeg
    (default, renders), vegas / resolve (build the timeline) or otio. Writes
    `runs/<date>_<name>/` (or `run_dir`). Returns run_dir, outputs, the gate
    summary and `exit_code` (0 passed, 2 shipped with gate warnings or
    failures, 1 error). `wait=false` returns a job_id at once; poll
    `run_status(job_id)` for stage and percent, like `render_status`.
    """
    from .pipeline import run_edit as _run, start_run

    kwargs: dict[str, Any] = {
        "inputs": inputs,
        "profile": profile,
        "director": director,
        "editor": editor,
        "out": out,
        "run_dir": run_dir,
        "name": name,
        "dry_run": dry_run,
        "no_cache": no_cache,
        "transcript": transcript,
        "max_refine_passes": max_refine_passes,
    }
    if not wait:
        return start_run(kwargs)
    return _run(**kwargs)


@mcp.tool()
def run_status(job_id: str | None = None) -> dict:
    """Poll a run_edit / refine_edit (wait=false) job: state, stage, version, percent, and the summary when done."""
    from .pipeline import run_status as _status

    return _status(job_id)


@mcp.tool()
def refine_edit(
    run_dir: str,
    prompt: str | None = None,
    clip: str | None = None,
    hints: list[str] | dict | None = None,
    sets: list[str] | dict | None = None,
    undo: bool = False,
    director: str | None = None,
    wait: bool = True,
) -> dict:
    """Refine a finished `run_edit` run dir; re-renders only the steps whose inputs changed.

    `prompt` is plain language for the director (an LLM director reads it).
    `hints` are structured edits that need no LLM: `start=+1.5s`, `end=-2s`
    (first / last clip, or `clip`), `drop=c2`, `captions.size=+10%`. `sets`
    change profile keys for the new version (`captions.preset=boxed`).
    Writes `edit.v<N+1>.json` and `diff.v<N>-v<N+1>.json` and lists the
    history in `report.md`. `undo=true` restores the version the last refine
    started from without re-rendering when its renders still exist. Returns
    the run summary plus `version`, `diff_path`, `changes`, `rerendered`;
    `exit_code` 0 passed, 2 shipped with gate warnings or failures, 1 error.
    `wait=false` returns a job_id; poll `run_status(job_id)`.
    """
    from .pipeline import refine_run, start_run

    kwargs: dict[str, Any] = {
        "run_dir": run_dir,
        "prompt": prompt,
        "clip": clip,
        "hints": hints,
        "sets": sets,
        "undo": undo,
        "director": director,
    }
    if not wait:
        return start_run(kwargs, refine=True)
    return refine_run(**kwargs)


@mcp.tool()
def validate_profile(path: str) -> dict:
    """Validate edit_profile.yaml (required_features, source_preference, quality pad)."""
    from .profile import validate_profile_file

    return validate_profile_file(path)


@mcp.tool()
def export_review_pack(
    outputs: list[str],
    dest: str,
    proxy: str = "720p",
    chunk_mb: float | None = None,
    profile: str | dict[str, Any] | None = None,
) -> dict:
    """Write 720p/1 Mbps proxies, a contact sheet per file, and QA.json/QA.md. Optional chunks. Finals are only read."""
    return tools.export_review_pack(
        outputs, dest, proxy=proxy, chunk_mb=chunk_mb, profile=profile
    )


@mcp.tool()
def fits_cap(
    spec: dict[str, Any] | list | None = None,
    max_seconds: float | None = None,
    fps: float | None = None,
) -> dict:
    """Predict output duration from a segment spec (including speed ramps) and test a Shorts cap."""
    from .formats import fits_cap as _fits

    return _fits(spec, max_seconds=max_seconds, fps=fps)


@mcp.tool()
def write_edit_sidecar(
    output_path: str,
    edit_meta: dict[str, Any] | None = None,
    timeline: dict[str, Any] | None = None,
) -> dict:
    """Write <output>.edit.json (metadata + optional full timeline for apply_timeline).

    The whole timeline document is stored under "timeline"; pass the
    sidecar path back to apply_timeline to re-render it.
    """
    from .render.sidecar import write_sidecar

    return write_sidecar(output_path, edit_meta, timeline=timeline)


@mcp.tool()
def track_circle(
    path: str,
    start: float = 0.0,
    duration: float | None = None,
    r_min: float = 20.0,
    r_max: float = 180.0,
    min_inliers: int = 12,
    output_path: str | None = None,
) -> dict:
    """Track a dark-ring circle. Per-frame [cx, cy, r, inliers] JSON."""
    from .edit.lens import track_circle as _track

    return _track(
        path,
        start=start,
        duration=duration,
        r_min=r_min,
        r_max=r_max,
        min_inliers=min_inliers,
        output_path=output_path,
    )


@mcp.tool()
def compose_layout(
    path: str,
    output_path: str,
    layout: str = "blur_fill",
    main: list | dict | None = None,
    inset: dict[str, Any] | None = None,
    strips: list | None = None,
    width: int = 1080,
    height: int = 1920,
    crop_path: list | None = None,
    drop_empty_inset: bool = True,
) -> dict:
    """Reframe a source into blur_fill / split / center / square (9:16 or 1:1)."""
    from .edit.frames import compose_layout as _layout

    params: dict[str, Any] = {
        "width": width,
        "height": height,
        "drop_empty_inset": drop_empty_inset,
    }
    if main is not None:
        params["main"] = main
    if inset is not None:
        params["inset"] = inset
    if strips is not None:
        params["strips"] = strips
    if crop_path is not None:
        params["crop_path"] = crop_path
    return _layout(path, output_path, layout, **params)


@mcp.tool()
def blur_media(
    path: str,
    regions: list[dict[str, Any]],
    output_path: str,
    lossless: bool = False,
) -> dict:
    """Blur, pixelate, or fill rectangles on a file (also an apply_timeline effect)."""
    from .edit.apply import blur_media as _blur

    return _blur(path, regions, output_path, lossless=lossless)


@mcp.tool()
def make_text_card(
    lines: list[str] | str,
    output_path: str,
    style: dict[str, Any] | None = None,
    width: int = 1080,
    height: int | None = None,
) -> dict:
    """Render a 1-3 line title-card PNG (bundled OFL font, stroke, shadow, rounded box)."""
    from .edit.text import make_text_card as _card

    return _card(lines, output_path, style=style, width=width, height=height)


@mcp.tool()
def pick_frame(
    path: str,
    start: float = 0.0,
    end: float | None = None,
    avoid_blink: bool = False,
    avoid_motion: bool = False,
) -> dict:
    """Sharpest frame in a range (Laplacian variance). Returns time + score."""
    from .edit.frames import pick_frame as _pick

    return _pick(path, start, end, avoid_blink=avoid_blink, avoid_motion=avoid_motion)


@mcp.tool()
def pick_thumbnail_frames(
    path: str,
    n: int = 6,
    sample_fps: float = 2.0,
    start_seconds: float | None = None,
    end_seconds: float | None = None,
    min_gap_seconds: float = 2.0,
    skip_regions: list[Any] | None = None,
    output_dir: str | None = None,
    write_png: bool = True,
    overlay_threshold: float = 20.0,
) -> dict:
    """Top-n thumbnail candidates as timestamps + PNGs, ranked by sharpness, contrast, subject size, clear text area and face (when OpenCV is installed). Rejects blurred, motion-smeared and overlay frames (skip_regions boxes). No NLE."""
    from .analysis.thumbnails import pick_thumbnail_frames as _pick

    return _pick(
        path,
        n,
        sample_fps=sample_fps,
        start_seconds=start_seconds,
        end_seconds=end_seconds,
        min_gap_seconds=min_gap_seconds,
        skip_regions=skip_regions,
        output_dir=output_dir,
        write_png=write_png,
        overlay_threshold=overlay_threshold,
    )


@mcp.tool()
def compose_thumbnail(
    frames: list[str] | str,
    output_path: str,
    layout: str = "single",
    texts: list[str] | None = None,
    size: str = "1280x720",
    arrows: bool = False,
    boxes: list[dict[str, Any]] | None = None,
) -> dict:
    """Single or left/right-split thumbnail with big stroked text (1280x720 or 1080x1920)."""
    from .edit.frames import compose_thumbnail as _thumb

    return _thumb(frames, output_path, layout=layout, texts=texts, size=size, arrows=arrows, boxes=boxes)


@mcp.tool()
def frame_check(
    path: str,
    times: list | None = None,
    output_dir: str | None = None,
    include_ends: bool = True,
) -> dict:
    """Grab frames at labelled times (plus first/last) into PNGs, a sheet, and JSON."""
    from .edit.frames import frame_check as _check
    from .profile import load_profile

    profile = None
    profile_path = os.environ.get("RUSHCUT_PROFILE")
    if profile_path:
        try:
            profile = load_profile(profile_path)
        except (OSError, ValueError):
            profile = None
    dest = output_dir
    if dest is None and profile is not None:
        dest = profile.frame_check_dir or (profile.review.frame_check_dir if profile.review else None)
    return _check(path, times=times, output_dir=dest, include_ends=include_ends, profile=profile)


@mcp.tool()
def list_editors() -> dict:
    """List backends (ffmpeg, vegas, resolve, otio) and the current DIRECTOR_EDITOR."""
    return tools.list_editors()


@mcp.tool()
def editor_info() -> dict:
    """Current editor, product, and whether Studio scripting is available."""
    return tools.editor_info()


@mcp.tool()
def editor_capabilities() -> dict:
    """What the current backend implements 1:1 vs partial vs unsupported."""
    return tools.editor_capabilities()


@mcp.tool()
def add_marker(at_seconds: float, name: str = "marker", note: str = "", color: str = "Green") -> dict:
    """Add a timeline marker. Resolve + OTIO implement this; VEGAS soft-fails until the host grows the RPC."""
    return tools.add_marker(at_seconds, name, note, color)


@mcp.tool()
def list_markers() -> dict:
    """List timeline markers on the current backend."""
    return tools.list_markers()


@mcp.tool()
def delete_marker(at_seconds: float | None = None, color: str | None = None, name: str | None = None) -> dict:
    """Delete a marker by time, color, or name."""
    return tools.delete_marker(at_seconds=at_seconds, color=color, name=name)


@mcp.tool()
def resolve_create_subtitles() -> dict:
    """Studio-only: CreateSubtitlesFromAudio on the current Resolve timeline."""
    return tools.resolve_create_subtitles()


@mcp.tool()
def resolve_smart_reframe(track_index: int, event_index: int) -> dict:
    """Studio-only: SmartReframe on a Resolve clip."""
    return tools.resolve_smart_reframe(track_index, event_index)


@mcp.tool()
def resolve_set_voice_isolation(track_index: int, event_index: int, enabled: bool = True) -> dict:
    """Studio-only: SetVoiceIsolationState on a Resolve clip."""
    return tools.resolve_set_voice_isolation(track_index, event_index, enabled)


def main() -> None:
    from .output_policy import report_stale_partials

    report_stale_partials()
    mcp.run()


if __name__ == "__main__":
    main()
