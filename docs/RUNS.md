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
  -> rushcut refine <run dir>: director.refine -> render only what changed -> gate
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

`takes.mp4` comes with a word list, so its run gets captions and a
four-clip cut to refine (the synthetic tone is not speech, so the gate
still reports failures and exits `2`):

```bash
rushcut run /tmp/rushcut-samples/takes.mp4 --profile tutorial_tighten --transcript /tmp/rushcut-samples/takes.words.json --run-dir /tmp/rushcut-runs/takes
rushcut refine /tmp/rushcut-runs/takes --hint drop=c2
```

Refine the first run (`take`) the same way (see [Refine a finished run](#refine-a-finished-run)):

```bash
rushcut refine /tmp/rushcut-runs/take --hint end=-0.2s
rushcut refine /tmp/rushcut-runs/take --undo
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
  edit.v2.json ...      one per refine pass (the run's own loop, then rushcut refine)
  edit.json             the shipped version, plus applied_features
  diff.v<N>-v<M>.json   what a rushcut refine changed from vN to vM (clips, profile keys, re-rendered steps)
  out/
    <name>.mp4          shipped render
    <name>.mp4.edit.json   sidecar (re-render with rushcut apply)
    <name>.srt / .ass   captions, when there is a transcript
    <name>.chapters.txt YouTube chapters, when the edit has chapters
    <name>.<fmt>        exports listed in the profile (otio, fcpxml, mlt, kdenlive, xmeml, chapters.srt)
    thumbnails/         ranked thumbnail candidates (PNG)
    thumbnail.png       composed thumbnail, when profile thumbnail.layout is set
  report.json           gate report of the shipped version + run block (+ refine_history)
  report.md             the same for people, with the last refine and the refine history
  log.jsonl             one JSON event per line (stage start / done / skipped, warnings)
  profile.resolved.yaml the profile with every default filled in (the shipped version's, after a refine)
  analysis.json         what the director saw (sources, transcript, scenes, audio)
  transcript.json       source-time words and speech spans (read by rushcut check)
  director.json         last director score (read by rushcut check)
  state.json            stage fingerprints for resume, run config, current version, refine history
  gate.edit.json        edit-only gate (--dry-run, or a vegas / resolve / otio editor)
  work/v<N>/            per-version renders (timeline, captioned, mastered) and gate reports
  work/v<N>/deliver/    thumbnails, chapters and exports built for that version
  work/v<N>/profile.yaml the profile a refined (or refined-from) version was rendered with
```

`out/` holds only the shipped version. When another version ships, a file
whose bytes would not change is left alone (same mtime), a changed file
is replaced and a file the new version does not have is removed, so keep
your own files elsewhere. A version reuses an earlier version's render
step (and its `work/v<N>/` file) when that step's inputs are the same.

`<name>` is the main input's file name unless `--name` is given. A run
directory is reused (resumed) only for the same input content and profile
id; otherwise `-2`, `-3`, ... is appended.

`report.json` keeps the `rushcut check` shape (`ok`, `passed`, `gate`,
`checks`, `failures`, `feedback`, `director`, `version`) and adds
`schema: rushcut.run/v1`, `run` (status, exit code, inputs with content
hashes and roles, profile, director, stage status, cache hits),
`gate_summary`, `shipped`, `outputs`, `refine` (the run's own loop:
attempts, stop reason, one row per version), `refine_history` (one row
per `rushcut refine`), `last_refine` and `warnings`.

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

## Refine a finished run

```text
rushcut refine <run-dir> ["<prompt>"] [--prompt TEXT] [--clip ID]
               [--hint KEY=VALUE]...   structured edits, no LLM needed
               [--set KEY=VALUE]...    profile keys for the new version
               [--undo] [--director NAME|SPEC] [--quiet] [--json]
```

```bash
rushcut refine runs/2026-12-15_take --hint start=+1.5s --hint end=-2s
rushcut refine runs/2026-12-15_take --hint drop=c2
rushcut refine runs/2026-12-15_take --clip c3 --hint start=+0.5s
rushcut refine runs/2026-12-15_take --hint captions.size=+10% --set captions.preset=boxed
rushcut refine runs/2026-12-15_take "hook is slow, start on the laugh"
rushcut refine runs/2026-12-15_take --undo
```

A refine starts from the shipped version N (`edit.json`) and never runs
analysis or planning again: it reads `analysis.json`, the profile from
`profile.resolved.yaml` and the stage fingerprints in `state.json`.

1. The hints, `--set` values and prompt are checked: clips must exist,
   `start` / `end` must be seconds, and the changed profile must pass the
   profile model (`rushcut profile validate` rules). Errors exit `1` and
   change nothing.
2. `director.refine(ctx, edit, feedback)` is called with `feedback`
   `{prompt, hints, gate_report, checks, clip?, profile_changes?}`
   (checked against `feedback.schema.json`; `gate_report` is the shipped
   version's gate report). A refine with only `captions.*` hints and
   `--set` values does not call the director: the cut stays the same.
3. The result is `edit.v{M+1}.json` (M is the highest version so far) and
   `diff.vN-v{M+1}.json`: clips kept, removed, added and changed (in / out
   / effects), edit fields, length, profile keys, which render steps ran,
   which were reused and which `out/` files changed, plus one line per
   change in `summary`.
4. Render steps run only when their inputs changed. A captions-only change
   reuses the timeline render and redoes captions and the audio master; a
   cut change redoes all three. Files in `out/` that come out
   byte-identical (often the `.srt` and the timeline exports after a style
   change) keep their mtime.
5. The quality gate runs on the new version, `report.json` / `report.md`
   are rewritten for it (with the last refine's summary and a refine
   history table: version, base version, prompt / hints, what changed,
   gate status) and the exit code is the same as `run`: `0` passed, `2`
   shipped with warnings or failures, `1` error.

Structured hints (no LLM needed):

| Hint | Effect |
|---|---|
| `start=+1.5s` | move the in point of the first clip (or `--clip`) by +1.5 s; `-0.5s` and `500ms` work too |
| `end=-2s` | move the out point of the last clip (or `--clip`) |
| `drop=c2` | remove clip `c2`; `drop=c2,c4` removes several. Clips are `c1`, `c2`, ... in segment order (or a segment's own `id`), numbered in the version being refined |
| `captions.size=+10%` | font size of the burned captions: `+10%` / `-10%`, `+4` / `-4`, or an absolute `56`. The base is `captions.size`, else the preset's size |
| `captions.<key>=VALUE` | any other caption key (`max_words=2`, `uppercase=true`, `margin_v=+20`) |

The `basic` director applies `start`, `end` and `drop` exactly, without
its LLM even when one is configured. A free-text prompt needs an LLM
director (`basic` with `RUSHCUT_LLM_API_KEY`, or your own); without one
`basic` keeps the cut and the refine warns that nothing changed. Other
directors get the same feedback and decide for themselves; a director
with `can_refine: false` still takes `start` / `end` / `drop`, applied by
the run.

`--set KEY=VALUE` writes any profile key (the value is read as YAML, so
`true`, `3` and `[a, b]` work) into `profile.resolved.yaml` for the new
version, for example `captions.preset=boxed` (`captions.preset` is the
caption style and wins over `captions.style`; presets: `default`,
`vertical`, `boxed`, `shorts`, `portrait`, `landscape`). Render, caption,
audio, export and quality keys take effect on this version; keys read
before planning (`sources`, `transcript`, `lexicon`, `director`,
`outputs`, `intent`, `shorts`) are recorded but need a new `rushcut run`
to matter, and the refine warns about them.

`rushcut refine --undo` goes back to the version the last refine started
from (repeat it to keep going back). It restores that version's
`profile.resolved.yaml` and `edit.json`, re-gates from the cached gate
report and copies its files back into `out/` without re-rendering, as
long as its `work/v<N>/` renders still exist (otherwise the missing steps
are rendered again). The undone row stays in the history, marked
`(undone)`. The next refine after an undo starts from the restored
version and gets a new version number.

Re-running `rushcut run` in the same directory ships the run's own
version again; the refine history and versions are kept, and the run's
loop never overwrites a version made by `rushcut refine`.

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
| `captions` | `{style, preset, size, max_chars, max_words, max_gap, uppercase, active_word, ...}` passed to `generate_captions` (`preset` wins over `style`; `size` is the font size); `burn: false` keeps sidecar files only; `enabled: false` (or `captions: false`) turns captions off. Also on when `required_features` lists captions |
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

`refine_edit(run_dir, prompt?, clip?, hints?, sets?, undo?, director?,
wait=true)` is `rushcut refine`: `hints` and `sets` are lists of
`key=value` strings (or objects). It returns the same summary plus
`version`, `base_version`, `diff_path`, `changes` (one line each),
`rerendered`, `reused` and `out_changed`. With `wait=false` it returns a
`job_id` for `run_status`.
