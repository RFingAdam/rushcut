# Prompt templates (basic director)

**Coming soon (#19, [PR #80](https://github.com/RFingAdam/rushcut/pull/80)).**
Main today has no `basic` director, no `rushcut.prompts` package data,
and no `director.options.prompt_file` override. This page documents the
planned templates so you can write a replacement before that PR lands.
Do not set `director.model` on a profile and expect an LLM call.

Until then: write the cut yourself (or have the MCP agent call
`probe_media` / `transcribe_media` and decide in/out points), render
with `rushcut apply`, and gate with `rushcut check`. See
[DIRECTORS.md](DIRECTORS.md) and [the README](../README.md#automated-edits).

## What will ship

Package data:

- `rushcut.prompts/basic_plan.md` — `plan()`
- `rushcut.prompts/basic_refine.md` — `refine()`

`director.options.prompt_file` will override the matching template
(absolute path or a path relative to the profile). The LLM path will
read **only** `RUSHCUT_LLM_BASE_URL`, `RUSHCUT_LLM_MODEL`, and
`RUSHCUT_LLM_API_KEY` from the environment. Keys in YAML are rejected
by `rushcut profile validate` today (`*_key` / `*_token` / `*_secret`).

Heuristics (no network) remain the default when `director.model` is
unset. Invalid JSON from the model gets one retry, then heuristic
fallback.

## Template variables

Both templates will substitute `{{name}}` (double braces). Paths only,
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
| `{{feedback}}` | no | yes | `{prompt, hints, gate_report}` |

The model must return **only** a JSON object matching `rushcut.edit/v1`
with a non-empty `segments` array of `{source, in, out}` (source-file
seconds). No markdown fences. `refine` must bump `version`.

## How to write a replacement

1. Copy the plan or refine skeleton below.
2. Keep every `{{variable}}` you still need; drop the rest.
3. Spell out house rules in the intent section (what to open on, what
   never to cut, how many windows).
4. Point `director.options.prompt_file` at the file once #19 lands.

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
  `apply_timeline` ignores them (this already works on main).
- Do not paste API keys into the template or the profile.
