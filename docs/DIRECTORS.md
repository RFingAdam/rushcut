# Directors

A **director** turns analysis + an edit profile into [`edit.json`](EDIT_JSON.md),
refines that document from feedback, and optionally scores renders. Rushcut
does not pick clips itself. Anyone can plug in a director: a local Python
class, an external process, or a hosted service (`hosted`, below).

The only contract between a director and the renderer is `edit.json`
(`rushcut.edit/v1`). Vendor-private fields go under `x-<vendor>` keys;
`apply_timeline` ignores them and the sidecar round-trips them.

`rushcut run` plans with a director end to end (default `basic`, or
`--director NAME|python:pkg.mod:Class|exec:<command>`), renders, gates,
and calls `refine` while the gate fails. `rushcut refine` calls `refine`
with a user prompt and hints on a finished run. See [RUNS.md](RUNS.md).
List directors with `rushcut directors` (the built-in `basic` director is
installed), or plan with `load_director('basic')` yourself, render with
`rushcut apply` / `apply_timeline`, and score with `rushcut check`. See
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

`Feedback` is `{prompt, hints, gate_report}`, plus `clip` (the clip the
prompt is about), `checks` (the failing gate checks) and `profile_changes`
when `rushcut refine` sends them. `gate_report` is the last
`rushcut check` / `run_checks` report. `hints` are structured edits:
`start=+1.5s` / `end=-2s` move the in point of the first clip and the out
point of the last (or of `clip`), `drop=c2` removes clips. Clip ids are
1-based in segment order (`c1` is the first segment) unless a segment has
its own `id`. `basic` applies `start` / `end` / `drop` exactly, without the
LLM, even when one is configured. `captions.*` hints are profile changes
the run applies itself; a director may ignore them.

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

A profile picks its director with `director.provider` (an installed
director name; `basic` when unset). `python:` / `exec:` specs are refused
there so a shared profile file cannot run code; pass those to
`load_director` directly.

```python
from rushcut.director import load_profile_director

d = load_profile_director({'director': {'provider': 'hosted'}})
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

## Example director (50 lines)

[`examples/directors/minimal_director.py`](../examples/directors/minimal_director.py)
is a complete `exec:` director with no Rushcut import: it reads one
request per line, answers `capabilities` / `plan` / `refine` / `score`, and
returns `-32700` / `-32601` / `-32000` errors. Its plan keeps the main input
up to the profile's length cap; each refine trims the last clip by 10%.

```python
#!/usr/bin/env python3
"""A whole Rushcut director: JSON-RPC 2.0 over stdio, no Rushcut import.

Plans the main input up to the profile's length cap, trims 10% off the last
clip on every refine and scores itself 7/10. Use: --director "exec:python <this file>"
"""
import json
import sys


def plan(ctx, analysis, profile):
    source = analysis["sources"][0]
    caps = [source["duration_seconds"], (profile.get("quality") or {}).get("length_s"),
            (profile.get("shorts") or {}).get("max_seconds")]
    out = min(float(cap) for cap in caps if cap is not None)
    return {"schema": "rushcut.edit/v1", "version": 1,
            "segments": [{"source": source["path"], "in": 0.0, "out": round(out, 3)}]}


def refine(ctx, edit, feedback):
    last = dict(edit["segments"][-1])
    last["out"] = round(last["in"] + 0.9 * (last["out"] - last["in"]), 3)
    return {**edit, "version": int(edit.get("version") or 1) + 1,
            "segments": edit["segments"][:-1] + [last]}


METHODS = {
    "capabilities": lambda: {"name": "minimal", "protocol": "rushcut.director/v1",
                             "outputs": ["longform", "short"], "can_refine": True, "can_score": True},
    "plan": plan,
    "refine": refine,
    "score": lambda ctx, edit, renders: {"score": 7.0, "reasons": ["minimal director"]},
}

for line in sys.stdin:
    if not line.strip():
        continue
    try:
        req = json.loads(line)
    except json.JSONDecodeError:
        print(json.dumps({"jsonrpc": "2.0", "id": None,
                          "error": {"code": -32700, "message": "Parse error"}}), flush=True)
        continue
    reply = {"jsonrpc": "2.0", "id": req.get("id")}
    method = METHODS.get(req.get("method"))
    try:
        if method is None:
            reply["error"] = {"code": -32601, "message": f"Method not found: {req.get('method')}"}
        else:
            reply["result"] = method(**(req.get("params") or {}))
    except Exception as exc:  # a director failure goes back to Rushcut as -32000
        reply["error"] = {"code": -32000, "message": str(exc)}
    print(json.dumps(reply), flush=True)
```

Run it end to end, then through the conformance kit (exit `1` if any
check fails). `make_samples.py` writes tiny synthetic clips:

```bash
# from a clone, after pip install -e ".[dev]" in server/
python examples/media/make_samples.py --out /tmp/rushcut-samples
rushcut run /tmp/rushcut-samples/talking_head.mp4 --profile vlog_longform --director "exec:python examples/directors/minimal_director.py" --run-dir /tmp/rushcut-runs/minimal
python -c "import sys; from rushcut.director.testing import run_conformance; \
  r = run_conformance('exec:python examples/directors/minimal_director.py', \
    media_path='/tmp/rushcut-samples/talking_head.mp4', run_dir='out'); \
  print(r['ok'], [c['id'] for c in r['checks'] if not c.get('pass')]); sys.exit(0 if r['ok'] else 1)"
```

The run exits `2` on the sample: there is no transcript, so the
profile's required captions are missing, and the director's 7/10 is under
`quality.min_score` (8). `report.md` in the run dir lists both.
[`examples/directors/echo_director.py`](../examples/directors/echo_director.py)
is a longer variant that also reads `outputs[].length_s` and tolerates
positional params:

```bash
python -c "import sys; from rushcut.director.testing import run_conformance; \
  r = run_conformance('exec:python examples/directors/echo_director.py', \
    media_path='/tmp/rushcut-samples/talking_head.mp4', run_dir='out'); \
  print(r['ok']); sys.exit(0 if r['ok'] else 1)"
```

## Conformance kit

`rushcut.director.testing.run_conformance(director, media_path=..., profile=..., run_dir=...)`
plans, refines and scores against a clip (synthetic fixtures are fine) and
checks:

1. `plan` returns valid `edit.json`
2. every segment's `in`/`out` sits inside the source
3. planned length respects `quality.length_s` / `shorts.max_seconds`
4. `refine` returns a new `version`
5. `score` (when `can_score`) is in 0-10

Both example directors are run through this kit in CI, by the commands above.

## Default director

`basic` (`server/rushcut/directors/basic.py`, entry point `basic`) is the
built-in director. It plans with public heuristics and, when
`director.model` is set, can call an OpenAI-compatible chat API. Keys and
the model name come from the environment only — never from YAML, never
logged, never written to the run dir:

| Variable | Purpose |
|---|---|
| `RUSHCUT_LLM_BASE_URL` | API root (default `https://api.openai.com/v1`) |
| `RUSHCUT_LLM_MODEL` | Model id sent to `/chat/completions` |
| `RUSHCUT_LLM_API_KEY` | Bearer token |

With no key or model, `basic` stays offline and uses heuristics:

- **Long-form:** drop gaps over `quality.pacing.max_dead_air_s`, optionally
  cut filler words (`director.options.cut_fillers`), snap to scene
  boundaries, and attach YouTube chapters when the cut is long enough.
- **Shorts:** score windows by loudness peak + speech density + scene
  change, snap to sentence boundaries, pick top-N with no overlap, respect
  `length_s`.

Prompt templates ship as package data (`rushcut.prompts.basic_plan.md` and
`basic_refine.md`). Variables and how to swap them:
[PROMPTS.md](PROMPTS.md). `director.options.prompt_file` overrides them
(a markdown file, a directory, or `{plan, refine}` paths). Invalid LLM
JSON is retried once, then the heuristic plan is used and `x-basic`
records the fallback. `score()` is a 0-10 heuristic from the objective
quality gate only.

## Hosted director

`hosted` (`server/rushcut/directors/hosted.py`, entry point `hosted`)
sends the run to a hosted director service. Select it with
`director: {provider: hosted}`. It is a thin client with no editing logic
or prompts: it uploads the media (resumable, chunked, SHA-256 checked),
creates a run, polls it, and downloads the artifacts (size and SHA-256
verified) into `<run_dir>/hosted/v<N>/`.

| Director method | Hosted call |
|---|---|
| `plan` | create run (`POST /v1/runs`), poll, download edit.json + renders + report |
| `refine` | `POST /v1/runs/{id}/refine`, poll, download the new version |
| `score` | the run's `report` artifact (`{score, reasons}`; `null` skips the gate) |

| Variable | Purpose |
|---|---|
| `RUSHCUT_HOSTED_URL` | Service root (`https://`; `http://` only for localhost) |
| `RUSHCUT_HOSTED_API_KEY` | Bearer token, environment only |
| `RUSHCUT_HOSTED_TIMEOUT_S` | Longest wait for one run (default 3600 s) |

With either of the first two unset, `plan` / `refine` / `score` raise a
`DirectorError` naming the variable. The key is never read from YAML,
never logged, and never written to the run dir or report. Local paths are
sent as `media:<id>` references, never as paths. The returned edit.json
carries `x-hosted: {run_id, version, media, renders}` so a later `refine`
or `score` finds the run. Full contract, including error codes:
[HOSTED_API.md](HOSTED_API.md).

Only `basic` and `hosted` ship in this repo. `scripts/check_boundary.py`
fails on any other module under `server/rushcut/directors/` except the
package `__init__.py` and basic's private helpers (`heuristics.py`,
`llm.py`), on a helper that defines a director class, and on any other
`rushcut.directors` entry point in `server/pyproject.toml`. Third-party
directors live in their own packages and register their own entry points.
