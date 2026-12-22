---
name: rushcut-mcp
description: Drive an editor-agnostic MCP video-edit bridge (FFmpeg, VEGAS Pro, or DaVinci Resolve Studio). Use when editing a video end to end from a profile (run_edit) and refining the result (refine_edit), or when probing media, stitching a recording session, detecting overlay presence, building a timeline, trimming, mixing audio, burning captions, reframing, rendering, planning a long-form story format, measuring narration pacing, or checking a render.
---

# rushcut-mcp

MCP tools talk to whichever backend `DIRECTOR_EDITOR` selects (`ffmpeg`,
`vegas`, `resolve`, `otio`). Analysis tools never need an NLE.

Call `list_editors` / `editor_info` / `editor_capabilities` if you are
unsure what is connected. Call `ensure_host` before live VEGAS or Resolve
edits.

## Prefer `run_edit`

`run_edit(inputs, profile, director?, editor?)` (CLI `rushcut run`) does the
whole flow: analyze, plan with a director (default `basic`), render,
captions, audio master, quality gate, refine while it fails. **Prefer it**
over assembling a cut from single tools. Pass the inputs (`mic=path` for a
separate mic), a profile id or path, and optional director / editor. Read
the run dir it returns (`edit.vN.json`, `out/`, `report.json`) and the
`gate` summary (`exit_code` 0 passed, 2 shipped with warnings or
failures). For long footage call it with `wait=false` and poll
`run_status(job_id)`. Calling it again on the same inputs and profile
resumes. Layout and options: `docs/RUNS.md`.

Then `refine_edit(run_dir, prompt?, clip?, hints?, sets?, undo?)` (CLI
`rushcut refine`) changes the finished run without re-analyzing or
re-planning: `hints` such as `start=+1.5s`, `end=-2s`, `drop=c2` (clips
are `c1`, `c2`, ... in order) and `captions.size=+10%` are exact and need
no LLM; `sets` change profile keys (`captions.preset=boxed`); a `prompt`
needs an LLM director. It writes `edit.v<N+1>.json` and
`diff.v<N>-v<N+1>.json`, re-renders only what changed, gates the new
version (same exit codes) and lists the history in `report.md`.
`undo=true` restores the previous version. Read `report.md` and fix with
`refine_edit` before reaching for single tools.

Fall back to the single tools (the typical flow below: probe, decide
in/out yourself, `apply_timeline` or file-level ops, render, then
`check_output`) when:

- the job is one operation on a file you already have (a trim, captions,
  a loudness master, a check, a stitch or a remux), not an edit;
- `run_edit` exits `1` (bad input or profile, director or render error)
  and the error is not something a different profile or input fixes;
- no director fits and you will choose the cut yourself;
- the edit needs something `run_edit` does not apply yet: `layout`,
  `motion` and `overlays` profile keys, several output files from one run,
  or rendering, captions and mastering inside VEGAS / Resolve
  (`editor=vegas|resolve` only builds the timeline there).

Gallery profiles: `examples/profiles/`. Field reference: `docs/PROFILES.md`.
Director plug-in (`rushcut directors`, including `basic`):
`docs/DIRECTORS.md`. Prompt templates: `docs/PROMPTS.md`. The LLM key
comes only from `RUSHCUT_LLM_API_KEY`.

## Typical flow

1. `probe_media` on the source. Split recordings: `stitch_session` groups
   files by gap, remuxes unfinalized MKVs, and returns an offset map.
   `cut_media` / `transcribe_media` / `detect_region_presence` accept
   session time via `offset_map` + `session_start` / `session_seconds`.
2. Optional: `detect_scenes`, `analyze_audio`, `score_hook(path, window_s=3)`
   (motion, loudness rise, first-second speech, card/face, 0-1 score), `transcribe_media`
   (chunked/cached word timestamps; optional `diarize`, mic/mix
   `attribute_speakers`, or injected speaker `turns`).
   `repair_media` remuxes an unfinalized MKV without touching the source.
   `detect_region_presence(path, box, mode=auto|face|activity)` for a cam
   or overlay box (CPU Haar, or variance/edge activity if OpenCV is missing).
3. Decide in/out points yourself (this skill does not rank clips).
   Validate them with `check_output` / `rushcut check` before render.
   Pass `must_include: [{t, pre, post, id}]` so required events stay on
   the cut timeline.
4. `cut_media` / `concat_media` / `reframe_media` for file-level jobs, **or**
   `apply_timeline(edit_json, output)` for a multi-segment edit.json
   (J/L cuts, zoom, speed ramps, layouts, overlays — see docs/EDIT_JSON.md), **or**
   build a timeline:
   - `new_project` or `open_project`
   - `set_project_video` if the frame size should change
   - `add_track` → `place_media` / `add_video_event` / `add_audio_event`
   - `trim_event`, `move_event`, `set_event_fades`, `set_motion_keyframes`
   - `apply_crossfade` on joins; `apply_ducking` or `add_music_bed` for music under voice
   - `insert_audio` / `replace_audio_span` for VO lines; `bleep_spans` with caption `masked_spans`
   - `loop_fades` only for an explicit fade-to-black sting — never on a looping Short (`check_loop` fails a forced fade)
   - `generate_captions` (chunking, mask, `active_word`) then `burn_captions`, or `add_title`
   - `audio_cleanup` for hum / tonal whine; `master_audio` before delivery
5. `render_with_preset` (`1080p`, `vertical`, `4k`, `vertical_30` / `hd_30` / `hd_60` / `uhd`, optional `master=true`) or `render_start`.
   For a manual pass in Premiere / Resolve / VEGAS, `export_timeline(path, fmt='xmeml')`
   (or `otio` / `fcpxml` / `mlt` / `chapters.txt`). Markers survive as each
   format's native marker element.
   Encodes write `<name>.partial.mp4` and rename only after a full-decode
   QA. Honor `RUSHCUT_OUTPUT_ROOTS` / profile `output_roots` — never
   render to `C:` when a D: edit root is configured.
6. `verify_output` on the file (`moov_ok`, `decode_errors`, `md5`, `fps_exact`,
   LUFS, `head_black_s`). `frame_check` writes labelled frames + a sheet.
   Then
   `check_output` (or `rushcut check`)
   with the profile, transcript, and cut list. Speech-boundary, required
   features, and source-preference failures are not silent.
   `check_media` on the render: integrated LUFS, true peak, duration, fps,
   and a speech-boundary re-check (chopped words at joins).
   `check_loop` / `rushcut check-loop` for Shorts: SSIM of the last frames
   vs frame 1, audio-level continuity across the wrap, and no forced
   fade-to-black / fade-to-silence at the edges.
   After a re-render of an approved cut, `rushcut check --parity APPROVED
   CANDIDATE --json parity.json` (optional `--edit-region`, `--region`,
   `--time-map`, `--presence-region`, `--with-loop`, `--with-loudness`).
   Exit 0/1. Do not redirect stdout for the JSON.

## Story formats & pacing

For long-form gameplay stories:

1. `list_story_formats` (`summary_only=true` to browse) and pick a format id.
2. Log beats from the footage yourself: `[{t_sec, label, value?}]`. Give a
   value to every beat that closes a step (money, level, price, count), and
   mark the payoff `cold_open: true` when the largest value is not it.
3. `plan_story_edit(format_id, beats, target_minutes, slots={game, role, item, ...})`.
   Fill anything in `missing_slots`, then cut to the plan: 2-3 s
   flash-forward at 0:00, goal and plan by 0:15, every section ends on its
   value, and every `vo_slots` gap is narrated or trimmed.
4. After the cut, `chapters_from_beats` with edited-timeline times gives the
   description chapter block (first 0:00, 3+, each 10 s+).
5. `measure_pacing` on the render (`model_size="large-v3"` when comparing
   videos, `promise_keywords` for the title's promise). Gate: no dead
   stretches of 8 s+, 110+ wpm on narrated stories, promise by 0:15. Fix and
   re-render until `gate_passed` is true.

These tools never rank footage; you choose the beats.

## Guardrails

- Times are seconds, not ticks.
- Soft failures are `{ok: false, error}` — never assume success.
- Do not cut inside a word. Snap in/out to silence with the profile pad
  (`quality.speech_boundary.pad_seconds`). `check_seams` / `snap_cuts`
  score the mic envelope and move voiced seams to the nearest dip
  without dropping covered words. Keep a conversation partner's
  reply if it starts within `turn_completeness.reply_window_seconds`.
- Do not let a speed ramp (speed ≠ 1) cover a word. `check_speed_ramps`
  flags each 1/2/4/6x step; pad defaults to 80 ms. Bleeped words count.
- Prefer `local_recording` over `platform_vod` when both exist.
- Honor `required_features` from `edit_profile.yaml`; record what you
  applied on the edit (`applied_features`) so `check_output` can verify.
- Honor `output_roots` / `RUSHCUT_OUTPUT_ROOTS`. A path outside those
  roots returns `{ok:false, error:"output outside allowed roots"}`.
- `find_highlights`, `apply_vertical_short`, and `propose_edit` are removed
  stubs. Do not call them for real work.
- VEGAS extension mode needs `%LOCALAPPDATA%\vegas-director-mcp\token`.
  Do not commit it.
- Resolve live control needs Studio 21.1+ and External scripting = Local.
  Free Resolve: use `ffmpeg` or `otio` instead.

See [docs/FFMPEG.md](../../docs/FFMPEG.md), [docs/SETUP.md](../../docs/SETUP.md),
[docs/RESOLVE.md](../../docs/RESOLVE.md).
