# Basic director — refine

Return **only** a JSON object matching `rushcut.edit/v1` with a non-empty
`segments` array of `{source, in, out}`. Bump `version`. No markdown.

## Template variables

| Variable | Meaning |
|---|---|
| `{{intent}}` | Editor intent from the profile (if present on the edit or ctx) |
| `{{transcript}}` | Word timestamps as JSON |
| `{{analysis}}` | Probe / scenes / audio summary as JSON |
| `{{profile}}` | Resolved profile JSON |
| `{{mode}}` | `short` or `longform` |
| `{{length_s}}` | Target output length in seconds |
| `{{count}}` | Number of windows (shorts) |
| `{{seed}}` | Integer seed |
| `{{source}}` | Primary media path |
| `{{duration_seconds}}` | Source duration in seconds |
| `{{edit}}` | Current edit.json |
| `{{feedback}}` | `{prompt, hints, gate_report, checks, clip}` as JSON. `clip` (and `drop=` hints) name segments by position: `c1` is the first segment |

## Intent

{{intent}}

## Feedback

{{feedback}}

## Current edit

{{edit}}

## Transcript

{{transcript}}

## Analysis

{{analysis}}

## Profile

{{profile}}
