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
`extends:` merge yet. `director.options` (when present) is stored
untouched. `rushcut run` / `run_edit` take a profile by path or by id
(looked up in `RUSHCUT_PROFILE_PATH`, `./profiles`, `./examples/profiles`
and the source checkout's gallery; [RUNS.md](RUNS.md#options)).

Secrets are refused: any key matching `*_key`, `*_token`, `*_secret` or
`*_password`, or named `token`, `secret`, `password`, `passwd`, `apikey`,
`authorization` or `bearer`, fails with a hint to use environment variables.

Six commented gallery files live in [`examples/profiles/`](../examples/profiles/).

## `extends` (not implemented)

```yaml
extends: builtin:general    # or a relative path, e.g. ../base.yaml
```

Not implemented: the key is stored and ignored, so fields from another
file do **not** appear. The planned behaviour is a deep merge of a
built-in (`builtin:<id>`) or a relative YAML path, with cycles an error
and `rushcut profile show` printing the merged document. There are no
built-in profile ids in the package either; use the gallery files by
path or by id (their `id:` matches the file name).

## Fields the validator models

`server/rushcut/profile/model.py`. Defaults are what you get when the key
is omitted (`required` means the entry fails without it). Unknown keys
besides these are kept (`extra="allow"`); the next section lists the ones
that `rushcut run` and the `basic` director read. A docs test compares
every row here with the model's defaults.

| Field | Default | Used by | Issue |
|---|---|---|---|
| `schema` | `rushcut.profile/v1` | loader | #17 |
| `id` | `null` | reports, sidecar, `--profile <id>` lookup | #17 |
| `label` | `null` | display | #17 |
| `required_features` | `[]` | `check_output` / `rushcut check`, captions in `rushcut run` | #22 |
| `source_preference.order` | `[local_recording, platform_vod]` | `check_output` | #22 |
| `source_preference.on_mismatch` | `fail` (`fail` \| `warn` \| `off`) | `check_output` | #22 |
| `sources` | `[]` | `check_output` source list; roles and offsets in `rushcut run` | #22, #20 |
| `sources[].path` | `required` | same | #22 |
| `sources[].kind` | `null` | same (the input's role in `rushcut run`) | #22, #20 |
| `output_roots` | `[]` | output-root policy; env `RUSHCUT_OUTPUT_ROOTS` wins | #36 |
| `work_roots` | `[]` | scratch; env `RUSHCUT_WORK_ROOTS` | #36 |
| `audio.tracks` | `[]` | `attribute_speakers`, mic vs mix | #11–#13, #28 |
| `audio.tracks[].role` | `required` | same | #28 |
| `audio.tracks[].stream_index` | `null` | same | #28 |
| `audio.tracks[].audio_index` | `null` | same | #28 |
| `audio.tracks[].title` | `null` | same | #28 |
| `lexicon.initial_prompt` | `null` | `transcribe_media` | #10 |
| `lexicon.hotwords` | `[]` | `transcribe_media` | #10 |
| `transcript.chunk_seconds` | `600` | `transcribe_media` | #28 |
| `transcript.overlap_seconds` | `30` | `transcribe_media` | #28 |
| `transcript.drift_threshold_s` | `0.25` | `transcribe_media` | #28 |
| `transcript.model` | `auto` | `transcribe_media` | #28 |
| `screen` | `null` (omitted) | `read_screen_regions`, `match_template` | OCR extra |
| `screen.regions` | `[]` | `read_screen_regions` | OCR extra |
| `screen.regions[].name` | `required` | same (unique) | OCR extra |
| `screen.regions[].rect` | `required` | same: `[x, y, w, h]` or `{x, y, w, h}` | OCR extra |
| `screen.regions[].whitelist` | `null` | same | OCR extra |
| `screen.regions[].numeric` | `false` | same | OCR extra |
| `screen.regions[].min_confidence` | `null` | same (0–1) | OCR extra |
| `screen.regions[].psm` | `null` | same (tesseract page mode) | OCR extra |
| `screen.templates` | `[]` | `match_template` | OCR extra |
| `screen.templates[].name` | `required` | same (unique) | OCR extra |
| `screen.templates[].path` | `required` | same (PNG) | OCR extra |
| `screen.templates[].threshold` | `null` | same (-1–1) | OCR extra |
| `screen.templates[].region` | `null` | same: a region name or a rect | OCR extra |
| `shorts` | `null` (omitted) | duration cap + `check_loop` | #22 |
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
| `quality.max_refine_passes` | `3` | `refine_until_pass`, `rushcut run` refine loop | #22, #20 |
| `quality.length_s` | `null` | duration check, `basic` length cap | #22, #19 |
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
| `quality.pacing.max_dead_air_s` | `8.0` | `check_dead_air`, `measure_pacing`, `basic` long-form gaps | #14, #22, #19 |
| `quality.pacing.hook_within_s` | `3.0` | `check_first_speech` (Shorts) | #14, #22 |
| `quality.pacing.mode` | `fail` | same | #22 |
| `quality.loudness.target_lufs` | `-14` | `check_loudness`, `master_audio` | #12, #22 |
| `quality.loudness.tolerance_lu` | `1.0` | same | #12, #22 |
| `quality.loudness.true_peak_limit` | `-1.5` | same | #12, #22 |
| `quality.loudness.mode` | `fail` | same | #22 |

Modes are `fail` \| `warn` \| `off`. YAML 1.1 treats `off` as a boolean;
the loader accepts that as the mode string `"off"`.

## Keys read by `rushcut run` and the `basic` director

Not in the model (stored as extra keys, never validated beyond the
secret check), but read by name. "Default" is the behaviour when the key
is omitted. `rushcut refine --set KEY=VALUE` changes any of them for one
version ([RUNS.md](RUNS.md#refine-a-finished-run)).

| Field | Default | Used by | Issue |
|---|---|---|---|
| `intent` | `""` | `basic` prompt `{{intent}}` (LLM path only) | #19 |
| `outputs[]` | `[]` (long-form, unless `shorts:` or an id with `short`) | `basic` mode and length | #19 |
| `outputs[].kind` | `longform` | `short` picks Shorts windows | #19 |
| `outputs[].count` | `1` | number of Shorts windows (all in one file per run) | #19, #20 |
| `outputs[].length_s` | source length | `{target, min, max}` or seconds; caps the plan | #19 |
| `outputs[].aspect` | stored | not read yet | #17 |
| `director.provider` | `basic` | installed director for `rushcut run` (`basic` or `hosted`; `python:` / `exec:` refused here, `--director` wins); keys only from the environment (`RUSHCUT_LLM_API_KEY`, `RUSHCUT_HOSTED_API_KEY`) | #18, #20, #25 |
| `director.model` | `null` | any value turns on the `basic` LLM path (model id from `RUSHCUT_LLM_MODEL`) | #19 |
| `director.options` | `{}` | opaque to Rushcut; passed to the director | #18 |
| `director.options.seed` | `0` (or `--seed`) | `basic` window ties, prompt `{{seed}}` | #19 |
| `director.options.count` | `outputs[].count` | `basic` Shorts window count | #19 |
| `director.options.cut_fillers` | `false` | `basic` long-form drops filler words | #19 |
| `director.options.prompt_file` | shipped templates | `basic` prompt override ([PROMPTS.md](PROMPTS.md)) | #19 |
| `captions` | off, unless `required_features` lists captions | `generate_captions`, `burn_captions` | #10, #20 |
| `captions.enabled` | `true` | `false` (or `captions: false`) turns captions off | #20 |
| `captions.burn` | `true` | `false` keeps `.srt` / `.ass` sidecars only | #20 |
| `captions.preset` | `captions.style` | caption style; wins over `style` | #21 |
| `captions.style` | `default` | `default`, `vertical`, `boxed`, `shorts`, `portrait`, `landscape` | #10 |
| `captions.size` | the preset's (`48`, `vertical` `64`) | font size; `rushcut refine --hint captions.size=+10%` | #21 |
| `captions.max_chars` / `max_words` / `max_gap` | preset's / `4` / `0.5` | cue grouping | #10 |
| `captions.uppercase` / `active_word` / `margin_v` | preset's / `false` / preset's | style | #10 |
| `audio.master` | `true` | `master_audio` to `quality.loudness` | #12, #20 |
| `audio.program_source` | `mic` | `mic` puts a `mic` input under each main-input segment; `main` keeps the camera audio | #20 |
| `render.output` | the director's `edit.json` `output` (`basic`: `1080p`, Shorts `vertical`) | `{preset}` or `{width, height, fps}` override | #20 |
| `thumbnail` | `{}` | `false` turns thumbnails off | #16, #20 |
| `thumbnail.count` | `3` | ranked candidates in `out/thumbnails/` | #16 |
| `thumbnail.layout` | none | `single` \| `split` writes `out/thumbnail.png` | #16 |
| `thumbnail.texts` / `size` | `null` / `1280x720` | `compose_thumbnail` | #16 |
| `exports` | `[]` | mp4 + `edit.json` sidecar always; `srt` with captions; chapters when the edit has them; `otio`, `fcpxml`, `mlt`, `kdenlive`, `xmeml`, `chapters.srt` via `export_timeline` | #15, #20 |

Stored but not applied by `rushcut run` or `basic` yet: `layout`
(`compose_layout`, #7), `motion` (zoom / ramps / lens, #5, #6),
`overlays` (#8, #9), top-level `pacing` (`measure_pacing`, #14) and
`story.format` (`plan_story_edit`). A director that writes those effects
into `edit.json` gets them rendered.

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
