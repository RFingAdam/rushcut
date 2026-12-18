# Directors

A **director** turns analysis + an edit profile into [`edit.json`](EDIT_JSON.md),
refines that document from feedback, and optionally scores renders. Rushcut
does not pick clips itself. Anyone can plug in a director: a local Python
class, an external process, or (later) a hosted service.

The only contract between a director and the renderer is `edit.json`
(`rushcut.edit/v1`). Vendor-private fields go under `x-<vendor>` keys;
`apply_timeline` ignores them and the sidecar round-trips them.

`rushcut run` / `rushcut refine` are still coming (#20). Until then, list
directors with `rushcut directors`, plan the cut yourself (or load a
director from code / `exec:`), and render with `rushcut apply` /
`apply_timeline`. Score with `rushcut check`. See
[the README automated-edits section](../README.md#automated-edits).

## Python interface

```python
from typing import Protocol

class Director(Protocol):
    name: str
    def capabilities(self) -> dict: ...   # outputs, can_refine, can_score
    def plan(self, ctx, analysis, profile) -> dict: ...      # edit.json
    def refine(self, ctx, edit, feedback) -> dict: ...       # new edit.json version
    def score(self, ctx, edit, renders) -> dict | None: ...  # {score: 0-10, reasons}
```

`ctx` includes `run_dir` (and `workdir`) plus `inputs`: media **paths**. Never
put file bytes, base64, or decoded PCM in `analysis` or `ctx`.

`Feedback` is `{prompt, hints, gate_report}`. `gate_report` is the last
`rushcut check` / `run_checks` report (that report shape exists today).

JSON Schemas ship in the package:

- `rushcut.director.analysis_schema`
- `rushcut.director.feedback_schema`
- `rushcut.director.quality_score_schema`

## Discovery

```text
python:pkg.mod:Class          # import and instantiate
exec:<command>                # JSON-RPC 2.0 over stdio
<name>                        # rushcut.directors entry-point group
```

```toml
# in the director package's pyproject.toml
[project.entry-points."rushcut.directors"]
my-director = "mypkg.mod:MyDirector"
```

```bash
# from a clone, after pip install -e . in server/
rushcut directors             # installed entry points + capabilities
rushcut directors --json
```

Load one from code:

```python
from rushcut.director import load_director

d = load_director('python:mypkg.mod:MyDirector')
d = load_director('exec:director rushcut-serve', run_dir='runs/latest')
```

`exec:` is argv-only (no shell) and times out. Media is by path, never by
content.

## JSON-RPC 2.0 (`exec:`)

One JSON object per line on stdin. Replies on stdout. Logs on stderr (Rushcut
appends them to `<run_dir>/director.stderr.log`). Protocol id:
`rushcut.director/v1`. Media by path, never by content.

| Method | Params | Result |
|---|---|---|
| `capabilities` | `{}` | `{name, protocol, outputs, can_refine, can_score}` |
| `plan` | `{ctx, analysis, profile}` | edit.json, or `{edit: ...}` |
| `refine` | `{ctx, edit, feedback}` | edit.json (new `version`), or `{edit: ...}` |
| `score` | `{ctx, edit, renders}` | `{score, reasons}` or `null` |

`outputs` is the list of kinds the director can plan (`short`, `longform`, …).

Parse failures use JSON-RPC `-32700`; unknown methods `-32601`; director
failures `-32000` with a message. A timeout, crash, or invalid edit.json
becomes a clear `DirectorError` on the Rushcut side; the stderr log stays in
the run dir.

Example:

```json
{"jsonrpc":"2.0","id":1,"method":"plan","params":{
  "ctx":{"run_dir":"/tmp/run","inputs":["/media/take.mp4"]},
  "analysis":{"schema":"rushcut.analysis/v1","sources":[{"path":"/media/take.mp4","duration_seconds":12.4}]},
  "profile":{"schema":"rushcut.profile/v1","quality":{"length_s":30}}
}}
```

A copy-paste process is [`examples/directors/echo_director.py`](../examples/directors/echo_director.py)
(self-contained: no Rushcut import). Generate a tiny clip with
[`examples/media/make_samples.py`](../examples/media/make_samples.py)
and run the conformance kit:

```bash
# from a clone, after pip install -e ".[dev]" in server/
python examples/media/make_samples.py --out /tmp/rushcut-samples
python -c "from rushcut.director.testing import run_conformance; \
  print(run_conformance('exec:python examples/directors/echo_director.py', \
    media_path='/tmp/rushcut-samples/talking_head.mp4', run_dir='out'))"
```

## Conformance kit

`rushcut.director.testing.run_conformance(director, media_path=..., profile=..., run_dir=...)`
plans, refines and scores against a clip (synthetic fixtures are fine) and
checks:

1. `plan` returns valid `edit.json`
2. every segment's `in`/`out` sits inside the source
3. planned length respects `quality.length_s` / `shorts.max_seconds`
4. `refine` returns a new `version`

The echo director above is run through this kit in CI.

## Default director

The built-in `basic` director (heuristics + optional BYO LLM and prompt
templates) is a separate issue (#19 / [PR #80](https://github.com/RFingAdam/rushcut/pull/80)).
This tree only defines the plug-in surface. Prompt-template variables:
[PROMPTS.md](PROMPTS.md).
