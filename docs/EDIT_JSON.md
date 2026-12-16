# edit.json — declarative multi-segment timeline

`apply_timeline(edit_json, output)` renders a JSON timeline in one FFmpeg
pass (or builds the same events on VEGAS / Resolve). The CLI is
`rushcut apply edit.json --output out.mp4`. The schema file is
`server/rushcut/edit/schema.json`. Validation errors name the bad field
(`segments[1].out: must be greater than in`).

```json
{
  "schema": "rushcut.edit/v1",
  "output": { "preset": "vertical", "fps": 30 },
  "join_fade_ms": 8,
  "segments": [
    {
      "source": "gameplay.mp4",
      "in": 12.0,
      "out": 16.4,
      "audio_source": "gameplay.mp4",
      "audio_offset": 1.2,
      "effects": [
        { "type": "zoom", "scale": 1.45, "center": [0.52, 0.4], "t_in": 0.2, "t_out": 1.8, "ease": 0.15 }
      ]
    }
  ]
}
```

## Fields

| Field | Role |
|---|---|
| `schema` | `rushcut.edit/v1` |
| `output.preset` | `vertical` (1080×1920), `1080p`, `4k`; delivery presets `vertical_30`, `hd_30`, `hd_60` (60 fps), `uhd` encode the final file with the exact args in `render/presets.py` |
| `output.width` / `height` / `fps` | override the preset |
| `join_fade_ms` | 2–20 ms micro-fades on each segment edge so jump cuts do not click (default 8) |
| `segments[].source` | media path |
| `segments[].in` / `out` | source-file times, seconds |
| `segments[].audio_source` / `audio_offset` | J/L cut: take audio from another file, or another time in the same file |
| `segments[].effects` | `zoom`, `speed_ramp`, `lens_zoom`, `compose_layout`, `blur_regions`, `overlay` |
| `effects` | global effects after concat |
| `version` | director edit version; `refine` returns a new value |
| `x-<vendor>` | opaque extensions; round-tripped, ignored by the renderer |

Times on effects are seconds from the start of that trimmed segment.

## Vendor extensions (`x-*`)

Keys named `x-<vendor>` (document or segment) are opaque to Rushcut. Validation
and `apply_timeline` keep them, the v2 sidecar stores them under `timeline`,
and the renderer never reads them. Directors use this for private ranking,
job ids, and similar. See [DIRECTORS.md](DIRECTORS.md).

## Frame-rate conform

Each segment is conformed with an `fps=` filter, not output `-r`. Converting
60 fps → 30 fps with `-r 30` alone duplicates frames and leaves picture behind
audio; the `fps` filter holds A/V within one output frame.

## Sidecar round trip

`apply_timeline` writes `<output>.edit.json`. Since `sidecar_version: 2`
the whole edit document it rendered is stored under `timeline`, so keys
beyond `segments` / `output` / `join_fade_ms` / `effects` survive. Those
four are still copied to the top level for older readers. Pass the sidecar
path back into `apply_timeline` to re-render it; a v2 sidecar renders from
`timeline`, an older one from its top-level keys.
`write_edit_sidecar(output, timeline=edit)` and
`render_with_preset(..., timeline=edit)` store the same shape.
`export_timeline(path, fmt='xmeml', timeline=sidecar_or_edit)` writes the
same document as FCP7 XML (or OTIO / FCPXML / MLT / chapters) for a
manual pass in Premiere, Resolve, or Shotcut.

## VEGAS / Resolve

`apply_timeline(..., backend="vegas")` places a trimmed event per segment
and maps `zoom` to `event.set_motion` Pan/Crop keyframes. Speed ramps and
the compositor / lens / blur / overlay effects have no host RPC — those
segments are pre-rendered with FFmpeg and the result is placed.

Manual check: open the project, confirm each event's take offset equals
`segment.in` and its length equals `out - in` (or the sped length). Zoom
punches should appear as VideoMotion keyframes. Speed-ramped segments
should be pre-rendered media, not a live velocity envelope (the host has
no velocity-envelope RPC).
