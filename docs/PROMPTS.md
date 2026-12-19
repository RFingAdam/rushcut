# Prompt templates (basic director)

The built-in `basic` director ships two markdown templates as package
data. Heuristics (no network) are the default. The LLM path runs only
when `director.model` is set **and** `RUSHCUT_LLM_MODEL` plus
`RUSHCUT_LLM_API_KEY` are in the environment (`RUSHCUT_LLM_BASE_URL`
optional). Keys in YAML are rejected by `rushcut profile validate`
(`*_key` / `*_token` / `*_secret`). The key is never logged or written.

`rushcut run` loads `basic` (or the profile's `director.provider`) and
uses these templates when the LLM path is on; see [RUNS.md](RUNS.md).
To drive it yourself, `load_director('basic')` / `rushcut directors`,
render with `rushcut apply`, and gate with `rushcut check`. See
[DIRECTORS.md](DIRECTORS.md) and [the README](../README.md#automated-edits).

## What ships

Package data:

- `rushcut.prompts/basic_plan.md` — `plan()`
- `rushcut.prompts/basic_refine.md` — `refine()`

`director.options.prompt_file` overrides the matching template
(absolute path, a path relative to the profile, a directory, or
`{plan, refine}` paths). The LLM path reads **only**
`RUSHCUT_LLM_BASE_URL`, `RUSHCUT_LLM_MODEL`, and `RUSHCUT_LLM_API_KEY`
from the environment.

Invalid JSON from the model gets one retry, then heuristic fallback
(`x-basic` records that).

## Template variables

Both templates substitute `{{name}}` (double braces). Paths only,
never file bytes.

| Variable | Plan | Refine | Meaning |
|---|---|---|---|
| `{{intent}}` | yes | yes | `intent` from the profile |
| `{{transcript}}` | yes | yes | word timestamps as JSON |
| `{{analysis}}` | yes | yes | probe / scenes / audio summary (paths only) |
| `{{profile}}` | yes | yes | resolved profile JSON (no secrets) |
| `{{mode}}` | yes | yes | `short` or `longform` |
| `{{length_s}}` | yes | yes | target output length in seconds |
| `{{count}}` | yes | yes | number of Shorts windows |
| `{{seed}}` | yes | yes | integer seed for a deterministic plan |
| `{{source}}` | yes | yes | primary media path |
| `{{duration_seconds}}` | yes | yes | source duration in seconds |
| `{{edit}}` | no | yes | current edit.json |
| `{{feedback}}` | no | yes | `{prompt, hints, gate_report, checks, clip}`; `c1` is the first segment |

The model must return **only** a JSON object matching `rushcut.edit/v1`
with a non-empty `segments` array of `{source, in, out}` (source-file
seconds). No markdown fences. `refine` must bump `version`.

## How to write a replacement

1. Copy the plan or refine skeleton below.
2. Keep every `{{variable}}` you still need; drop the rest.
3. Spell out house rules in the intent section (what to open on, what
   never to cut, how many windows).
4. Point `director.options.prompt_file` at the file.

Leave ranking, per-creator learning, and calibrated scoring out of the
template. Those belong in another director.

### Plan skeleton

```markdown
Return only a JSON object matching rushcut.edit/v1 with segments
[{source, in, out}]. No markdown.

Intent: {{intent}}
Mode: {{mode}} length_s={{length_s}} count={{count}} seed={{seed}}
Source: {{source}} ({{duration_seconds}} s)

Transcript:
{{transcript}}

Analysis:
{{analysis}}

Profile:
{{profile}}
```

### Refine skeleton

```markdown
Return only a JSON object matching rushcut.edit/v1. Bump version.
No markdown.

Intent: {{intent}}
Feedback: {{feedback}}
Current edit: {{edit}}
Transcript: {{transcript}}
```

## Tips

- Put the hard rules in `intent` on the profile, not in a one-off
  prompt, so every run of that profile shares them.
- Ask for source-file seconds, not ticks or frames.
- If you need vendor fields, put them under `x-<vendor>` so
  `apply_timeline` ignores them.
- Do not paste API keys into the template or the profile.
