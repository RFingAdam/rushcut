# ScriptPortal.Vegas API Coverage

Legend: ✅ implemented in host · 🟨 partial / best-effort · ⬜ not started

Based on Magix VEGAS Pro 22 Scripting FAQ patterns (Tracks/Events, Envelopes,
Generators, VideoMotion, RenderArgs) and the Application Extensions FAQ
(`ICustomCommandModule`, Known Folder `Documents\Vegas Application Extensions`,
including OneDrive-redirected Documents). Extension-mode track/event/media
writes run inside an `UndoBlock` on the UI thread; `project.new` /
`project.open` do not (they close the current project).

| Area | MCP / RPC | Status |
|---|---|---|
| Health | `ping`, `host.info` | ✅ (`mode` is `script` or `extension`) |
| Project | `project.get_state` | ✅ (includes `media_path`, `media_name`, `take_offset_seconds`, `take_length_seconds`) |
| Project | `project.get_selected_events` | ✅ |
| Project | `project.save` | ✅ |
| Project | `export_timeline` | ✅ (Python/MCP; not host RPC. `fmt=xmeml\|otio\|fcpxml\|mlt\|chapters.txt\|chapters.srt`. Writes the current timeline, or `timeline=` an edit.json / sidecar. VEGAS/Resolve are snapshotted from `project.get_state`. Markers land in each format's native element.) |
| Project | `project.new`, `project.open` | ✅ (`save_current_to` or `discard_unsaved`; host-tracked dirty + `project_id` when content was not created by rushcut this session) |
| Tracks | `track.add` | ✅ (optional `index`) |
| Tracks | `track.set_composite_level` | ✅ (`VideoTrack.CompositeLevel`) |
| Tracks | `track.set_props` | ✅ (name / mute / solo / audio volume) |
| Tracks | `track.clear_events` | ✅ |
| Media | `media.import`, `media.place` | ✅ |
| Media | `media.list`, `media.replace`, `media.set_alpha` | ✅ |
| Events | `event.add_video`, `event.add_audio` | ✅ |
| Events | `event.add_title` | ✅ (Titles & Text + OFX `Text` RTF; SoftFail if generator missing → use PNG overlays) |
| Events | `event.trim` (+ `take_offset_seconds`), `event.move`, `event.delete` | ✅ |
| Events | `event.set_motion` | ✅ (VideoMotion keyframes: Bounds crop-zoom, Type, Smoothness) |
| Events | `event.set_fades` | ✅ (Length + CurveType.Smooth; optional Dissolve; `reciprocal_curve`) |
| Events | `event.set_opacity` | ✅ (`VideoEvent.FadeIn.Gain`) |
| Events | `event.set_gain` | ✅ (audio FadeIn.Gain + Normalize) |
| Envelopes | `envelope.set_points` | ✅ (Volume / CompositeLevel; create if missing) |
| Envelopes | `envelope.clear` | ✅ |
| Transport | `transport.play/stop/seek` | ✅ |
| Render | `render.list_templates` | ✅ (`limit=0` unlimited; `offset` pages; `truncated` when capped) |
| Render | `render.start` | ✅ `async=true` (default) uses `Vegas.BeginRender`; `async=false` is blocking `Vegas.Render` |
| Render | `render.status` | ✅ job_id / state / percent (progress events, no UI-marshal wait) |
| Project | `project.set_video` | ✅ width / height / frame_rate |
| Host start | Application Extension / Script Menu / `ensure_host` | ✅ live TCP, `/RUNSCRIPT`, or `/CMDMODULE` path; tools set `used_mode` |
| Analysis (no NLE) | `probe_media`, `detect_scenes`, `analyze_audio`, `score_hook`, `analyze_noise_floor`, `transcribe_media`, `generate_captions`, `burn_captions`, `stitch_session`, `session_lookup`, `detect_region_presence`, `repair_media`, `attribute_speakers`, `read_screen_regions`, `match_template` | ✅ (`probe_media` flags unfinalized containers and lists audio streams + speech ratio; `score_hook(path, window_s=3)` returns motion, loudness rise, first-second speech, card/face flags, and a 0-1 score with per-signal breakdown; `repair_media` stream-copy remux; `transcribe_media` chunks/drift-checks/caches long files; `attribute_speakers` labels host/other/overlap from mic vs mix; captions filter/style by speaker; `burn_captions` timeout/preset/CRF, timeout scaled to program length; `read_screen_regions` OCRs named regions with local tesseract (`[ocr]` extra) and emits only changes; `match_template` returns spans for fixed graphics via normalized cross-correlation, numpy or OpenCV) |
| Quality (no NLE) | `check_output`, `check_parity`, `validate_profile`, `check_loop`, `check_media`, `check_seams`, `snap_cuts`, `check_speed_ramps`, `fits_cap`, `verify_sync`, `tape_audit` | ✅ (`rushcut check` CLI; `--parity` layout SSIM/MAD vs an approved cut; speech boundaries, seam envelope scoring, speed-ramp speech guard, must_include, Shorts `duration_cap` / `loop_video` / `loop_audio` / `frame1_not_black`, no forced loop fade, LUFS, required_features, source_preference; objective gate: duration, A/V offset, loudness, black/frozen, dead air, first speech, caption safe area, clipped audio, YouTube chapters, optional director 0-10 score; `report.json` + `report.md`; `refine_until_pass` auto-refine loop; `verify_sync` / `rushcut verify-sync` measures A/V offset vs a source; `tape_audit` / `rushcut tape-audit` scans a recording folder for end mismatch, start skew, unfinalized files and timestamp gaps) |
| End to end (no NLE needed) | `run_edit`, `run_status`, `refine_edit` | ✅ (`rushcut run` CLI; probe / scenes / audio / transcript analysis cached by content hash; director `plan` (default `basic`), edit.json validation, `apply_timeline` + `generate_captions` / `burn_captions` + `master_audio`, quality gate via `run_checks` + director `score`, `refine_until_pass` with director `refine`, thumbnails, chapters, `export_timeline` exports; writes `runs/<date>_<name>/` (layout in [RUNS.md](RUNS.md)); stage fingerprints resume a crashed run; `--dry-run`; `editor=vegas\|resolve` builds the timeline in the NLE, `otio` writes `.otio`; `wait=false` + `run_status` for progress; exit 0 / 2 / 1; `refine_edit` / `rushcut refine RUN_DIR [prompt]` refines a finished run without re-analysis or re-planning: `--hint start=+1.5s` / `end=-2s` / `drop=c2` / `captions.size=+10%` need no LLM, `--set` changes profile keys, `--clip` targets one clip; writes `edit.v<N+1>.json` + `diff.v<N>-v<N+1>.json`, re-renders only changed steps (unchanged `out/` files keep their mtime), re-gates, refine history in `report.md`, `--undo` restores the previous version) |
| Story formats (no NLE) | `list_story_formats`, `plan_story_edit`, `chapters_from_beats`, `measure_pacing` | ✅ (MCP + CLI; no host RPC) |
| File-level ffmpeg | `cut_media`, `concat_media`, `reframe_media`, `mix_audio`, `normalize_audio`, `add_music_bed`, `bleep_spans`, `insert_audio`, `replace_audio_span`, `loop_fades`, `master_audio`, `audio_cleanup`, `blur_media`, `compose_layout` | ✅ (`cut_media` accepts session time; `concat_media` stream-copies matching codecs else quality preset; `master_audio` two-pass + encode-aware TP; video copy; `blur_media` / `compose_layout` also work as timeline effects) |
| Edit helpers | `apply_crossfade`, `apply_ducking`, `apply_timeline` | ✅ (`apply_timeline(edit_json, output)` renders a multi-segment edit.json on FFmpeg or builds it on VEGAS; the older `effect=` audio-ops path still works) |
| Timeline effects | `zoom`, `speed_ramp`, `lens_zoom`, `compose_layout`, `blur_regions`, `overlay` | ✅ (see [TIMELINE_EFFECTS.md](TIMELINE_EFFECTS.md); `track_circle` + `make_text_card`) |
| Delivery | `render_with_preset`, `verify_output`, sidecar `<output>.edit.json` + `<name>.qa.json`, `export_review_pack`, `pick_frame`, `pick_thumbnail_frames`, `compose_thumbnail`, `frame_check` | ✅ (`pick_thumbnail_frames(path, n=6)` ranks frames by sharpness, contrast, subject size, clear text area and face (OpenCV optional), skips blurred, motion-smeared and `skip_regions` overlay frames, writes PNGs; writes `.partial.mp4` + `+faststart`; moov/decode/MD5/fps_exact/LUFS/head_black before rename; output-root policy; `master: true` / `master=true`; MP4 delivery presets `vertical_30` / `hd_30` / `hd_60` / `uhd` (exact args in `render/presets.py`; `verify_output(preset=...)` returns per-field `preset_checks`); `render_with_preset(timeline=...)` / `write_edit_sidecar(timeline=...)` store the full edit.json under `timeline` for `apply_timeline` re-renders; review pack proxies + QA + optional chunks; labelled frame sheets) |

Soft failures return JSON-RPC **result** `{ "ok": false, "error": "..." }` (never crash VEGAS).

Extension mode rejects requests that do not carry the runtime token
(JSON-RPC error `-32001`). Script-menu mode does not require a token.

## Sample: `event.set_motion`

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "event.set_motion",
  "params": {
    "track_index": 0,
    "event_index": 0,
    "reset": true,
    "keyframes": [
      { "at_seconds": 0, "scale": 1.0, "pan_x": 0, "pan_y": 0 },
      { "at_seconds": 2.5, "scale": 1.4, "pan_x": -0.6, "pan_y": -0.55, "type": "smooth", "smoothness": 0.5 }
    ]
  }
}
```

The host binds TCP `127.0.0.1:8752` only. After pulling, reload the host:
restart VEGAS if you use the extension, or re-run
*Tools > Scripting > VegasDirectorHost* for Script Menu mode.

## Other editors

Same MCP names, different backend (`DIRECTOR_EDITOR`). VEGAS coverage
above is unchanged.

- **FFmpeg** — [docs/FFMPEG.md](FFMPEG.md) (headless render).
- **Resolve Studio 21.1+** — [docs/RESOLVE.md](RESOLVE.md) (mapping table,
  Studio vs free). Free Resolve has no Scripting API since 21.1.
- **OTIO / FCPXML / MLT / xmeml** — in-memory import/export; see [docs/EDITORS.md](EDITORS.md). `export_timeline(path, fmt='xmeml')` is the Premiere/legacy-NLE handoff.

## Sample: `media.replace`

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "method": "media.replace",
  "params": {
    "old_path": "D:\\captures\\source.mkv",
    "new_path": "D:\\captures\\source.mp4"
  }
}
```
