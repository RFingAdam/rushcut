# `rushcut run`: one command, one run directory

`rushcut run` takes a video and an edit profile and writes an edited
video, its captions, thumbnails, chapters, exports and a quality report
into one run directory. Every step is an existing tool. The run only
wires them together and records what it did.

```text
probe -> analyze (content-hash cache) -> director.plan -> validate edit.json
  -> apply_timeline -> generate_captions / burn_captions -> master_audio
  -> quality gate (run_checks + director.score)
  -> director.refine and render again while the gate fails
  -> thumbnails, chapters, exports -> runs/<date>_<name>/
```

```bash
# from a clone, after pip install -e . in server/
python examples/media/make_samples.py --out /tmp/rushcut-samples
rushcut run /tmp/rushcut-samples/talking_head.mp4 --profile talking_head_clean --run-dir /tmp/rushcut-runs/take
rushcut run /tmp/rushcut-samples/talking_head.mp4 --profile examples/profiles/vlog_longform.yaml --dry-run --out /tmp/rushcut-runs
rushcut check /tmp/rushcut-runs/take
```

On the 1.2 s sample both runs exit `2`: the gallery profiles require
captions, and there is no transcript without the `whisper` extra (or
`--transcript`). The report says so. `rushcut check DIR` re-gates any run
directory from the layout below; it rewrites `report.json` / `report.md`
in the plain `rushcut check` shape (no `run` block).

`rushcut refine` (feedback on an existing run) is **coming soon** (#21):

```bash
# Coming soon (#21):
# rushcut refine runs/2026-12-15_take --prompt "keep the second joke, drop the intro"
```

## Options

```text
rushcut run <input...> --profile <id|path>
            [--input [ROLE=]PATH]...      extra inputs, e.g. --input mic=mic.wav
            [--director NAME|SPEC]        default: profile director.provider, else basic
            [--editor ffmpeg|vegas|resolve|otio]   default ffmpeg
            [--out DIR]                   parent of run dirs, default ./runs
            [--run-dir DIR] [--name NAME]
            [--dry-run] [--no-cache] [--transcript words.json]
            [--max-refine-passes N] [--seed N] [--quiet] [--json]
```

- `--profile` takes a path, or an id. An id is looked up as
  `<id>.yaml|.yml|.json` (then by the `id:` inside each file) in
  `RUSHCUT_PROFILE_PATH` (os.pathsep-separated), `./profiles`,
  `./examples/profiles`, and the gallery of a source checkout.
- `--director` takes anything `load_director` takes: an entry-point name
  (`basic`), `python:pkg.mod:Class`, or `exec:<command>`. See
  [DIRECTORS.md](DIRECTORS.md).
- `--editor ffmpeg` renders. `vegas` / `resolve` build the planned timeline
  in the running NLE (`apply_timeline(backend=...)`); render it there,
  then `rushcut check` the file. `otio` writes `out/<name>.otio`. Only
  FFmpeg runs the media gate and the refine loop; the others gate the
  edit only (`gate_summary.media_checked: false`).
- `--dry-run` plans and gates the edit (speech boundaries, chapters,
  director score, planned features) and writes `edit.json` and the
  report. Nothing is rendered.
- `--transcript` skips Whisper with a word list (`{words: [...]}` or a
  list). Without it the speech input is transcribed when the `whisper`
  extra is installed. Otherwise the run carries on without words: no
  captions, energy speech spans for the gate, and a warning in the report.
- `--no-cache` ignores the analysis cache and every finished stage.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Shipped, and every gate check passed (skipped checks do not count) |
| `2` | Shipped with gate warnings or failures (see `report.md`) |
| `1` | Error: bad input or profile, director failure, render failure |

## Run directory layout

```text
runs/<YYYY-MM-DD>_<name>/
  edit.v1.json          director.plan output (validated edit.json)
  edit.v2.json ...      one per refine pass
  edit.json             the shipped version, plus applied_features
  out/
    <name>.mp4          shipped render
    <name>.mp4.edit.json   sidecar (re-render with rushcut apply)
    <name>.srt / .ass   captions, when there is a transcript
    <name>.chapters.txt YouTube chapters, when the edit has chapters
    <name>.<fmt>        exports listed in the profile (otio, fcpxml, mlt, kdenlive, xmeml, chapters.srt)
    thumbnails/         ranked thumbnail candidates (PNG)
    thumbnail.png       composed thumbnail, when profile thumbnail.layout is set
  report.json           gate report of the shipped version + run block
  report.md             the same for people
  log.jsonl             one JSON event per line (stage start / done / skipped, warnings)
  profile.resolved.yaml the profile with every default filled in
  analysis.json         what the director saw (sources, transcript, scenes, audio)
  transcript.json       source-time words and speech spans (read by rushcut check)
  director.json         last director score (read by rushcut check)
  state.json            stage fingerprints for resume
  gate.edit.json        edit-only gate (--dry-run, or a vegas / resolve / otio editor)
  work/v<N>/            per-version renders (timeline, captioned, mastered) and gate reports
```

`out/` holds only the shipped version: it is cleared and rewritten
whenever a different render ships, so keep your own files elsewhere.

`<name>` is the main input's file name unless `--name` is given. A run
directory is reused (resumed) only for the same input content and profile
id; otherwise `-2`, `-3`, ... is appended.

`report.json` keeps the `rushcut check` shape (`ok`, `passed`, `gate`,
`checks`, `failures`, `feedback`, `director`, `version`) and adds
`schema: rushcut.run/v1`, `run` (status, exit code, inputs with content
hashes and roles, profile, director, stage status, cache hits),
`gate_summary`, `shipped`, `outputs`, `refine` (attempts, stop reason,
one row per version) and `warnings`.

## Cache and resume

Analysis (probe, scenes, audio peaks, transcript, energy speech spans) is
cached under `RUSHCUT_CACHE_DIR` (default: the per-user cache,
`~/.cache/rushcut/analysis`) by the SHA-256 of the media bytes. A copied
or renamed file still hits, and a second profile on the same footage
reuses it. The transcript key also includes the transcript and lexicon
settings.

Each stage stores a fingerprint of its inputs in `state.json`. Running the
same command again skips every stage whose fingerprint and files are still
there, so a crashed run resumes where it stopped. The plan fingerprint
leaves out render-only profile sections (`captions`, `exports`,
`thumbnail`, `render`, `label`, `review`, roots), so changing only the
captions re-burns captions and re-masters audio without re-planning or
re-cutting the timeline.

## Refine loop

When the gate fails, the director's `refine(ctx, edit, feedback)` is
called with `feedback.gate_report` (failing check ids and values) and the
new version is rendered and gated. `refine_until_pass` keeps the best
version and stops on a pass, on no improvement, or after
`quality.max_refine_passes` passes. A refine that returns the same cut is
not rendered again. Directors that report `can_refine: false` get one
pass.

## Multiple inputs

The first input with video is the main input. Roles come from
`role=path` on the command line, then `sources[]` in the profile (matched
by path or file name, `kind` is the role, optional `offset_seconds`), then
defaults: an extra audio-only input is `mic`, an extra video input is
`camera`. A `mic` input is the speech source (transcript, audio peaks) and
becomes each main-input segment's `audio_source` unless the director set
one or the profile says `audio.program_source: main`. Mic and camera are
assumed to start together; set `offset_seconds` when they do not.
Times are then kept on the main input's clock: a transcript from the mic
(Whisper, or `--transcript`, which is read on the speech input's clock)
is shifted by `-offset_seconds`.

## Profile keys read by the run

| Key | Effect |
|---|---|
| `director.provider` | default director |
| `captions` | `{style, max_chars, max_words, max_gap, uppercase, active_word, ...}` passed to `generate_captions`; `burn: false` keeps sidecar files only; `enabled: false` (or `captions: false`) turns captions off. Also on when `required_features` lists captions |
| `audio.master` | `master_audio` to `quality.loudness` (default `true`) |
| `audio.program_source` | `mic` (default) or `main` |
| `render.output` | overrides `edit.json` `output` (`preset` or `width` / `height` / `fps`) |
| `thumbnail` | `{count, layout: single\|split, texts, size}`; `false` turns thumbnails off |
| `exports` | the mp4 and its `edit_json` sidecar are always written, `srt` whenever captions were made, chapters whenever the edit has them; `otio`, `fcpxml`, `mlt`, `kdenlive`, `xmeml`, `chapters.srt` go through `export_timeline`; anything else is a warning |
| `quality.*` | the gate, `min_score`, `max_refine_passes` |

## Limits

- One run renders one file from one `edit.json`. A Shorts profile that
  asks for `count > 1` (for example `podcast_short`) gets the `basic`
  director's windows back to back in that one file, which then fails the
  Shorts duration cap. Use `count: 1` per run until multi-output runs land.
- A separate mic is aligned by `offset_seconds` only; there is no automatic
  cross-correlation yet.
- `layout`, `motion` and `overlays` profile keys are not turned into
  timeline effects by `basic`; a director that writes effects into
  `edit.json` gets them rendered.
- `--editor vegas|resolve` builds the timeline but does not render, caption
  or master in the NLE.

## MCP

`run_edit(inputs, profile, director?, editor?, out?, run_dir?, name?,
dry_run?, no_cache?, transcript?, max_refine_passes?, wait=true)` returns
the same summary as `rushcut run --json`: `run_dir`, `outputs`, `gate`
(ok, failures, warnings, director score), `refine`, `exit_code`. With
`wait=false` it returns a `job_id` at once; `run_status(job_id)` reports
`state` (`running` / `complete` / `failed`), `stage`, `version`,
`percent` and the last events, like `render_status`, and the summary
once the run ends.
