# Basic director — plan

Return **only** a JSON object matching `rushcut.edit/v1` with a non-empty
`segments` array of `{source, in, out}` (source-file seconds). No markdown.

## Template variables

| Variable | Meaning |
|---|---|
| `{{intent}}` | Editor intent from the profile |
| `{{transcript}}` | Word timestamps as JSON |
| `{{analysis}}` | Probe / scenes / audio summary as JSON (paths only, never file bytes) |
| `{{profile}}` | Resolved profile JSON (secrets are never present) |
| `{{mode}}` | `short` or `longform` |
| `{{length_s}}` | Target output length in seconds |
| `{{count}}` | Number of windows to pick (shorts) |
| `{{seed}}` | Integer seed for a deterministic plan |
| `{{source}}` | Primary media path |
| `{{duration_seconds}}` | Source duration in seconds |

## Intent

{{intent}}

## Mode

mode={{mode}} length_s={{length_s}} count={{count}} seed={{seed}}

## Source

{{source}} ({{duration_seconds}} s)

## Transcript

{{transcript}}

## Analysis

{{analysis}}

## Profile

{{profile}}
