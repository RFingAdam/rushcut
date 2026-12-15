# Directors

**Coming soon (#18, [PR #79](https://github.com/RFingAdam/rushcut/pull/79)).**
Main today has no `rushcut directors` command, no `rushcut.director`
package, and no JSON-RPC director client. This page is the interface
spec so a third-party director can be written against it. Do not run
the commands in the coming-soon blocks until that PR lands.

A **director** turns analysis + an edit profile into
[`edit.json`](EDIT_JSON.md), refines that document from feedback, and
optionally scores renders. Rushcut does not pick clips itself. The only
contract with the renderer is `rushcut.edit/v1`. Vendor-private fields
go under `x-<vendor>` keys; `apply_timeline` ignores them and the
sidecar round-trips them (that part already works on main).

Until the plug-in ships, plan the cut yourself and render with
`rushcut apply` / `apply_timeline`. Score with `rushcut check`. See
[the README automated-edits section](../README.md#automated-edits).

## Coming soon: Python interface

```python
from typing import Protocol

class Director(Protocol):
    name: str
    def capabilities(self) -> dict: ...   # outputs, can_refine, can_score
    def plan(self, ctx, analysis, profile) -> dict: ...      # edit.json
    def refine(self, ctx, edit, feedback) -> dict: ...       # new edit.json version
    def score(self, ctx, edit, renders) -> dict | None: ...  # {score: 0-10, reasons}
```

`ctx` includes `run_dir` (and `workdir`) plus `inputs`: media **paths**.
Never put file bytes, base64, or decoded PCM in `analysis` or `ctx`.

`Feedback` is `{prompt, hints, gate_report}`. `gate_report` is the last
`rushcut check` / `run_checks` report (that report shape exists today).

Planned JSON Schemas in the package: `rushcut.director.analysis_schema`,
`feedback_schema`, `quality_score_schema`.

## Coming soon: discovery

```text
python:pkg.mod:Class          # import and instantiate
exec:<command>                # JSON-RPC 2.0 over stdio
<name>                        # rushcut.directors entry-point group
```

```bash
# Coming soon (#18):
# rushcut directors
# rushcut directors --json
```

## Coming soon: JSON-RPC 2.0 (`exec:`)

One JSON object per line on stdin. Replies on stdout. Logs on stderr
(Rushcut will append them to `<run_dir>/director.stderr.log`). Protocol
id: `rushcut.director/v1`. Media by path, never by content.

| Method | Params | Result |
|---|---|---|
| `capabilities` | `{}` | `{name, protocol, outputs, can_refine, can_score}` |
| `plan` | `{ctx, analysis, profile}` | edit.json, or `{edit: ...}` |
| `refine` | `{ctx, edit, feedback}` | edit.json (new `version`), or `{edit: ...}` |
| `score` | `{ctx, edit, renders}` | `{score, reasons}` or `null` |

Parse failures use JSON-RPC `-32700`; unknown methods `-32601`;
director failures `-32000`. A timeout, crash, or invalid edit.json
becomes a `DirectorError`; stderr stays in the run dir.

```json
{"jsonrpc":"2.0","id":1,"method":"plan","params":{
  "ctx":{"run_dir":"/tmp/run","inputs":["/media/take.mp4"]},
  "analysis":{"schema":"rushcut.analysis/v1","sources":[{"path":"/media/take.mp4","duration_seconds":12.4}]},
  "profile":{"schema":"rushcut.profile/v1","quality":{"length_s":30}}
}}
```

## Coming soon: conformance kit

`rushcut.director.testing.run_conformance(director, media_path=..., profile=..., run_dir=...)`
will plan, refine and score against a clip and check:

1. `plan` returns valid `edit.json`
2. every segment's `in`/`out` sits inside the source
3. planned length respects `quality.length_s` / `shorts.max_seconds`
4. `refine` returns a new `version`

Generate a clip with [`examples/media/make_samples.py`](../examples/media/make_samples.py)
(that script **does** run on main; see the automated-edits section).

## Coming soon: a 50-line example director

Copy this into a file and, once #18 lands, pass
`--director exec:"python echo_director.py"`. It is self-contained: no
Rushcut import. It is **not** wired into CI on main.

```python
#!/usr/bin/env python3
"""Echo director: JSON-RPC 2.0 over stdio. Spec for #18, not shipped."""
import json, sys

def send(req_id, *, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": req_id}
    msg["error" if error is not None else "result"] = error if error is not None else result
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()

def plan(p):
    ctx, analysis, profile = p.get("ctx") or {}, p.get("analysis") or {}, p.get("profile") or {}
    sources = analysis.get("sources") or []
    path = (sources[0] or {}).get("path") if sources else None
    path = path or (ctx.get("inputs") or [""])[0]
    dur = float((sources[0] or {}).get("duration_seconds") or 1) if sources else 1.0
    cap = float((profile.get("quality") or {}).get("length_s") or dur)
    return {"schema": "rushcut.edit/v1", "version": 1,
            "segments": [{"source": path, "in": 0.0, "out": min(dur, cap)}]}

HANDLERS = {
    "capabilities": lambda p: {"name": "echo", "protocol": "rushcut.director/v1",
        "outputs": ["short", "longform"], "can_refine": True, "can_score": True},
    "plan": plan,
    "refine": lambda p: {**(p.get("edit") or {}), "version": int((p.get("edit") or {}).get("version") or 1) + 1},
    "score": lambda p: {"score": 8.0, "reasons": ["echo"]},
}

for line in sys.stdin:
    if not line.strip():
        continue
    try:
        req = json.loads(line)
    except json.JSONDecodeError:
        send(None, error={"code": -32700, "message": "Parse error"}); continue
    fn = HANDLERS.get(req.get("method"))
    if not fn:
        send(req.get("id"), error={"code": -32601, "message": "Method not found"}); continue
    try:
        send(req.get("id"), result=fn(req.get("params") or {}))
    except Exception as exc:
        send(req.get("id"), error={"code": -32000, "message": str(exc)})
```

## Default director

The built-in `basic` director (heuristics + optional BYO LLM and prompt
templates) is #19 / [PR #80](https://github.com/RFingAdam/rushcut/pull/80).
Prompt-template variables: [PROMPTS.md](PROMPTS.md).
