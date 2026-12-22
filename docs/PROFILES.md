# Edit profiles

An **edit profile** is a versioned YAML file (`schema: rushcut.profile/v1`)
that says how a video should be edited. Rushcut validates it, quality
checks read the safeguard fields, and extra keys are kept so a director
or `rushcut run` ([RUNS.md](RUNS.md)) can interpret them without breaking
old files.

```bash
# from a clone, after pip install -e . in server/
rushcut profile validate examples/profiles/podcast_short.yaml
```

Exit `0` if the file loads, `1` on a named validation error. JSON on
stdout includes `ok`, `id`, `required_features`, `shorts`, and the
effective `output_roots` / `work_roots`. The MCP tool is
`validate_profile`.

There is no `rushcut profile init|show`, no `list_profiles`, and no
`extends:` merge on main today. Those remain with the rest of the #17
shape. `director.options` (when present) is stored untouched.

Secrets are refused: any key matching `*_key`, `*_token`, `*_secret` or
`*_password`, or named `token`, `secret`, `password`, `passwd`, `apikey`,
`authorization` or `bearer`, fails with a hint to use environment variables.

Six commented gallery files live in [`examples/profiles/`](../examples/profiles/).

## `extends` (coming soon)

```yaml
extends: builtin:general    # or a relative path, e.g. ../base.yaml
```

When merge lands, `extends` deep-merges a built-in (`builtin:<id>`) or a
relative YAML path; cycles are an error; `rushcut profile show` prints
the fully merged document. Until then the key is stored and ignored.
Do not put `extends:` in a profile and expect fields from another file
to appear.

Built-in ids planned with the rest of #17: `general`, `podcast_short`,
`gaming_short`, `tutorial_tighten`, `vlog_longform`, `talking_head_clean`.
They are not package data on main. Use the gallery files by path.

## Fields the validator models

Defaults are what you get when the key is omitted. Unknown keys besides
these are kept (`extra="allow"`).

| Field | Default | Used by | Issue |
|---|---|---|---|
| `schema` | `rushcut.profile/v1` | loader | #17 |
| `id` | `null` | reports, sidecar | #17 |
| `label` | `null` | display | #17 |
| `required_features` | `[]` | `check_output` / `rushcut check` | #22 |
| `source_preference.order` | `[local_recording, platform_vod]` | `check_output` | #22 |
| `source_preference.on_mismatch` | `fail` (`fail` \| `warn` \| `off`) | `check_output` | #22 |
| `sources[]` `{path, kind}` | `[]` | `check_output` source list | #22 |
| `output_roots` | `[]` | output-root policy; env `RUSHCUT_OUTPUT_ROOTS` wins | #36 |
| `work_roots` | `[]` | scratch; env `RUSHCUT_WORK_ROOTS` | #36 |
| `audio.tracks[]` `{role, audio_index?, stream_index?, title?}` | `[]` | `attribute_speakers`, mic vs mix | #11–#13, #28 |
| `lexicon.initial_prompt` | `null` | `transcribe_media` | #10 |
| `lexicon.hotwords` | `[]` | `transcribe_media` | #10 |
| `transcript.chunk_seconds` | `600` | `transcribe_media` | #28 |
| `transcript.overlap_seconds` | `30` | `transcribe_media` | #28 |
| `transcript.drift_threshold_s` | `0.25` | `transcribe_media` | #28 |
| `transcript.model` | `auto` | `transcribe_media` | #28 |
| `screen.regions[]` | omitted | `read_screen_regions` | OCR extra |
| `screen.templates[]` | omitted | `match_template` | OCR extra |
| `shorts` | omitted | duration cap + `check_loop` | #22 |
| `shorts.max_seconds` | `30` | `fits_cap`, `duration_cap` | #22 |
| `shorts.loop` | `true` | `loop_video` / `loop_audio` | #22 |
| `shorts.ssim_min` | `0.85` | `check_loop` | #22 |
| `shorts.psnr_min` | `20` | `check_loop` | #22 |
| `shorts.audio_jump_db` | `6` | `check_loop` | #22 |
| `shorts.sample_step` | `0.5` | `check_loop` | #22 |
| `shorts.black_luma` | `16` | `frame1_not_black` | #22 |
| `shorts.max_edge_fade_seconds` | `0.08` | `check_loop` | #22 |
| `review.frame_check_dir` | `null` | `frame_check` | #16 |
| `frame_check_dir` | `null` | alias of review dir | #16 |

A `shorts:` block (or a profile `id` that contains `shorts`) turns on
`duration_cap`, `loop_video`, `loop_audio`, and `frame1_not_black`.

### `quality`

| Field | Default | Used by | Issue |
|---|---|---|---|
| `quality.gate` | `strict` (`strict` \| `warn` \| `off`) | `rushcut check --mode` overrides | #22 |
| `quality.min_score` | `8.0` (0–10) | director score, when present | #22 |
| `quality.max_refine_passes` | `3` | `refine_until_pass` | #22 |
| `quality.length_s` | `null` | duration check | #22 |
| `quality.black_frozen_s` | `0.5` | black/frozen stretch | #22 |
| `quality.speech_boundary.pad_seconds` | `0.12` | `check_speech_boundaries` | #22 |
| `quality.speech_boundary.mode` | `fail` | same | #22 |
| `quality.turn_completeness.reply_window_seconds` | `2.5` | `check_turn_completeness` | #22 |
| `quality.turn_completeness.mode` | `warn` | same | #22 |
| `quality.seams.window_ms` | `300` | `check_seams` / `snap_cuts` | #37 |
| `quality.seams.voiced_threshold_db` | `-32` | same | #37 |
| `quality.seams.fade_seconds` | `0.04` | same | #37 |
| `quality.seams.mode` | `warn` | same | #37 |
| `quality.speed_ramps.pad_seconds` | `0.08` | `check_speed_ramps` | #22 |
| `quality.speed_ramps.confidence_min` | `0.0` | same | #22 |
| `quality.speed_ramps.mode` | `fail` | same | #22 |
| `quality.pacing.max_dead_air_s` | `8.0` | `check_dead_air`, `measure_pacing` | #14, #22 |
| `quality.pacing.hook_within_s` | `3.0` | `check_first_speech` (Shorts) | #14, #22 |
| `quality.pacing.mode` | `fail` | same | #22 |
| `quality.loudness.target_lufs` | `-14` | `check_loudness`, `master_audio` | #12, #22 |
| `quality.loudness.tolerance_lu` | `1.0` | same | #12, #22 |
| `quality.loudness.true_peak_limit` | `-1.5` | same | #12, #22 |
| `quality.loudness.mode` | `fail` | same | #22 |

YAML 1.1 treats `off` as a boolean; the loader accepts that as the mode
string `"off"`.

## Extra keys (stored; read by directors and `rushcut run`)

These match the rest of the #17 shape. They round-trip through
`validate_profile` and show up in `profile` JSON. The director plug-in
and built-in `basic` director are in [DIRECTORS.md](DIRECTORS.md)
(`rushcut directors`). `rushcut run` reads `director.provider`,
`captions`, `audio.master` / `audio.program_source`, `render.output`,
`thumbnail` and `exports` itself, and passes the whole profile to the
director: [RUNS.md](RUNS.md#profile-keys-read-by-the-run). `layout`,
`motion`, `overlays`, top-level `pacing` and `story` are stored but
nothing in `rushcut run` or `basic` applies them yet.

| Field | Role | Tools / issue |
|---|---|---|
| `intent` | free-text editor brief | `basic` director `plan` |
| `outputs[]` | `{kind, aspect, count, length_s}` | `basic` director `plan` (via `rushcut run`, #20) |
| `director` | `{provider, model, options}` | `provider` picks the director (`basic` by default, or `hosted`; see `load_profile_director`); `rushcut run --director` overrides it. `options` is opaque. Keys come from the environment only (`RUSHCUT_LLM_API_KEY`, `RUSHCUT_HOSTED_API_KEY`). |
| `layout` | vertical compositor | `compose_layout` (#7) |
| `captions` | chunking / style; `burn`, `enabled` | `generate_captions`, `burn_captions` (#10), `rushcut run` |
| `audio.master` / `audio.program_source` | master to `quality.loudness` (default on); `mic` or `main` program audio | `master_audio`, `rushcut run` |
| `render.output` | `{preset}` or `{width, height, fps}` override for edit.json `output` | `rushcut run` |
| `motion` | zoom / ramps / lens | timeline effects (#5, #6) |
| `overlays` | cards, blur, graphics | `overlay`, `blur_media` (#8, #9) |
| `pacing` (top-level) | story pacing (not `quality.pacing`) | `measure_pacing` (#14) |
| `story.format` | `list_story_formats` id | `plan_story_edit` |
| `thumbnail` | `{count, layout, texts, size}` | `pick_thumbnail_frames`, `compose_thumbnail` (#16), `rushcut run` |
| `exports` | `mp4`, `edit_json`, `srt`, `chapters`, `otio`, `fcpxml`, `mlt`, `kdenlive`, `xmeml` | `export_timeline`, presets (#15), `rushcut run` |

## Example

```yaml
schema: rushcut.profile/v1
id: example
required_features: [captions, loudness_normalize]
source_preference:
  order: [local_recording, platform_vod]
  on_mismatch: fail
quality:
  gate: strict
  speech_boundary: {pad_seconds: 0.12, mode: fail}
shorts:
  max_seconds: 30.0
  loop: true
```

Gallery (commented, each validates):

| File | Shape |
|---|---|
| [`podcast_short.yaml`](../examples/profiles/podcast_short.yaml) | punchline-first vertical windows |
| [`gaming_short.yaml`](../examples/profiles/gaming_short.yaml) | looping Short, split layout |
| [`tutorial_tighten.yaml`](../examples/profiles/tutorial_tighten.yaml) | drop pauses, keep steps |
| [`vlog_longform.yaml`](../examples/profiles/vlog_longform.yaml) | chapters + split thumbnail |
| [`talking_head_clean.yaml`](../examples/profiles/talking_head_clean.yaml) | speech-boundary + mic |
| [`interview_two_camera.yaml`](../examples/profiles/interview_two_camera.yaml) | two cams, host/guest, keep replies |
