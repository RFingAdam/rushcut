# Hosted director API (`rushcut.hosted/v1`)

This is the public contract between the `hosted` director
(`server/rushcut/directors/hosted.py`) and a hosted director service. The
client in this repo contains no editing logic and no prompts. It uploads
media, starts a run, polls it, and downloads the artifacts. Everything that
decides the cut runs on the service. The server side is not part of this
repo.

Pick it in a profile:

```yaml
director: {provider: hosted, options: {}}
```

`director.options` is sent to the service untouched, inside the profile.

## Configuration

| Variable | Required | Purpose |
|---|---|---|
| `RUSHCUT_HOSTED_URL` | yes | Service root, for example `https://<service-host>`. Must be `https://`; plain `http://` is accepted only for `localhost` / loopback (tests, local dev). No credentials, query or fragment in the URL. |
| `RUSHCUT_HOSTED_API_KEY` | yes | API key. Read from the environment only. |
| `RUSHCUT_HOSTED_TIMEOUT_S` | no | Longest wait for one run or refine, in seconds (default `3600`). On timeout the client cancels the run. |

When `RUSHCUT_HOSTED_URL` or `RUSHCUT_HOSTED_API_KEY` is unset, `plan`,
`refine` and `score` raise a `DirectorError` that names the missing
variable. `capabilities` never touches the network, so `rushcut directors`
works without either; its `configured` field says whether both are set.

The key is never put in a profile (`*_key`, `*_token`, `token`, `password`
and similar keys are refused by `rushcut profile validate`), never written
to the run dir, never logged, and never included in an error message or
report. A profile whose text contains the key is refused before upload.

## Conventions

- All paths below are relative to `RUSHCUT_HOSTED_URL` and start with `/v1`.
- Requests and responses are JSON (`Content-Type: application/json`)
  except chunk uploads and artifact downloads, which are raw bytes.
- IDs (`upload_id`, `run_id`, artifact `id`) match
  `^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`.
- The client sends `User-Agent: rushcut-hosted/<version>`.

### Auth

Every request carries:

```text
Authorization: Bearer <RUSHCUT_HOSTED_API_KEY>
```

The header is attached as an *unredirected* header: if the service answers
with a redirect (for example an artifact download sent to object storage),
the client follows it only to an `https://` URL and does **not** send the
key there. Pre-signed storage URLs must carry their own authorization.

### Media references

Local media paths never leave the machine. The client gives each input an
id (`m0`, `m1`, …) and, before sending `analysis`, `edit` or `feedback`,
replaces every string equal to an input path with `media:<id>`. The service
must use `media:<id>` for `source` / `audio_source` in the edit.json it
returns; the client maps those back to local paths (or the original URL).

## Uploads (resumable, chunked)

### `POST /v1/uploads`

Start an upload, or resume one.

```json
{"filename": "take.mp4", "size": 1048576, "sha256": "<64 hex>", "content_type": "video/mp4"}
```

`filename` is the base name only. Response `201` (new) or `200` (an upload
with the same `sha256` and `size` already exists for this key):

```json
{"upload_id": "up_123", "offset": 0, "chunk_size": 8388608, "complete": false}
```

`offset` is how many bytes the server already holds. Because the server
deduplicates on `sha256` + `size`, starting the same file again (a new
process, after a crash) returns the existing upload and its offset, so the
client continues where it stopped. `complete: true` means nothing is left
to send. `chunk_size` is a hint (the client uses 8 MiB when it is missing
or above 64 MiB).

### `PUT /v1/uploads/{upload_id}`

Send one chunk.

```text
Content-Type: application/octet-stream
Content-Range: bytes <first>-<last>/<size>
```

Response `200`:

```json
{"upload_id": "up_123", "offset": 2097152, "complete": false}
```

`<first>` must equal the server's current offset. Otherwise the server
answers `409` with code `offset_mismatch` (optionally with `offset` in the
error object) and the client re-reads the offset with `GET` and continues.
When the last byte arrives the server checks the whole file against
`sha256`: a mismatch is `422 hash_mismatch` and the upload is discarded;
a match returns `complete: true` and `sha256`.

### `GET /v1/uploads/{upload_id}`

```json
{"upload_id": "up_123", "size": 1048576, "offset": 1048576, "complete": true, "sha256": "<64 hex>"}
```

## Runs

### `POST /v1/runs` (create run, used by `plan`)

```json
{
  "protocol": "rushcut.director/v1",
  "profile": {"schema": "rushcut.profile/v1", "quality": {"length_s": 30}, "director": {"provider": "hosted", "options": {}}},
  "analysis": {"schema": "rushcut.analysis/v1", "sources": [{"path": "media:m0", "duration_seconds": 312.4}]},
  "media": [
    {"id": "m0", "upload_id": "up_123"},
    {"id": "m1", "url": "https://example.com/clip.mp4"}
  ],
  "client": {"name": "rushcut", "version": "0.4.0"}
}
```

Each `media` entry has either `upload_id` (a completed upload) or `url`
(the input was an `http(s)` URL and the service fetches it). The request
carries an `Idempotency-Key` header; a retry with the same key returns the
same run. Response `202`:

```json
{"run_id": "run_456", "status": "queued", "version": 0}
```

### `GET /v1/runs/{run_id}` (status)

```json
{
  "run_id": "run_456",
  "status": "running",
  "version": 0,
  "progress": 0.4,
  "poll_after_s": 2,
  "error": null
}
```

`status` is one of `queued`, `running`, `succeeded`, `failed`,
`cancelled`. `version` is the newest edit version that has finished
(`0` before the first plan). `poll_after_s` is a hint; the client waits at
least 2 s and at most 30 s between polls. A `failed` run carries
`error: {code, message}`.

### `GET /v1/runs/{run_id}/artifacts?version=N` (artifacts)

```json
{
  "artifacts": [
    {"id": "a1", "name": "edit.v1.json", "kind": "edit", "version": 1, "size": 812, "sha256": "<64 hex>", "content_type": "application/json"},
    {"id": "a2", "name": "out/short_01.mp4", "kind": "render", "version": 1, "size": 4211934, "sha256": "<64 hex>", "content_type": "video/mp4"},
    {"id": "a3", "name": "report.v1.json", "kind": "report", "version": 1, "size": 430, "sha256": "<64 hex>", "content_type": "application/json"}
  ]
}
```

`kind` is `edit` (exactly one per version, `rushcut.edit/v1`), `render`,
`report`, or anything else (thumbnails, srt, chapters…), which is
downloaded as is. `name` is a relative path of plain segments
(`[A-Za-z0-9._-]`, separated by `/`); the client refuses anything else.
`size` and `sha256` are required.

### `GET /v1/runs/{run_id}/artifacts/{id}` (download)

Returns the bytes (`200`), or a redirect to an `https://` storage URL. The
client streams to `<name>.part`, checks the byte count and SHA-256 against
the listing, retries on a mismatch, and only then renames the file into
place under `<run_dir>/hosted/v<N>/<name>`. It also writes
`<run_dir>/hosted/run.json` (run id, version, artifact list).

The `report` JSON is what `score` returns:

```json
{"score": 8.6, "reasons": ["hook in 1.2 s", "no dead air over 2 s"]}
```

`score: null` (or no report artifact) means "no score", and the director
gate is skipped.

### `POST /v1/runs/{run_id}/refine` (refine)

```json
{
  "version": 1,
  "edit": {"schema": "rushcut.edit/v1", "version": 1, "segments": [{"source": "media:m0", "in": 2.0, "out": 14.5}]},
  "feedback": {"prompt": "keep the second joke", "hints": {}, "gate_report": {"ok": false, "checks": []}}
}
```

`edit` is the client's current edit.json (local `x-hosted` removed, paths
replaced with `media:<id>`). Carries an `Idempotency-Key`. Response `202`:

```json
{"run_id": "run_456", "status": "queued", "version": 2}
```

`version` is the version this refine will produce. The client polls status
until `status` is `succeeded` and `version` is at least that number, then
downloads that version's artifacts.

### `POST /v1/runs/{run_id}/cancel` (cancel)

Body `{}`. Response `200`:

```json
{"run_id": "run_456", "status": "cancelled"}
```

Cancelling a finished run is not an error; it returns the current status.
The client cancels on timeout and on Ctrl-C while polling.

## Errors

Every non-2xx response has this body:

```json
{"error": {"code": "invalid_profile", "message": "quality.length_s: must be >= 0"}}
```

| HTTP | `code` | Meaning | Client behaviour |
|---|---|---|---|
| 400 | `invalid_request` | Malformed body or missing field | fail |
| 401 | `unauthorized` | Missing or wrong API key | fail |
| 402 | `payment_required` | The account cannot start runs | fail |
| 403 | `forbidden` | Key is valid but not allowed this run | fail |
| 404 | `not_found` | Unknown upload, run or artifact | fail |
| 409 | `offset_mismatch` | Chunk does not start at the server offset | re-read offset, continue |
| 409 | `conflict` | Run is in a state that does not allow this (for example refine while running) | fail |
| 413 | `too_large` | File or chunk over the service limit | fail |
| 415 | `unsupported_media` | Media type not accepted | fail |
| 422 | `invalid_profile` | Profile rejected | fail |
| 422 | `hash_mismatch` | Upload does not match its `sha256` | fail |
| 429 | `rate_limited` | Too many requests; `Retry-After` header | retry with backoff |
| 500 | `internal` | Service error | retry with backoff |
| 502/503/504 | `unavailable` | Service temporarily down | retry with backoff |

Transient failures (`408`, `429`, `5xx`, connection errors) are retried up
to 4 times with exponential backoff (honouring `Retry-After`, capped at
60 s). POSTs are safe to retry: uploads deduplicate on hash, and run /
refine creation carries an `Idempotency-Key`. Every failure reaches the
caller as a `DirectorError` (`HostedError`, with `.code` and `.status`).
A failed run uses the same `{code, message}` in its status `error` field.

## Mapping to the director protocol

| Director method | API calls |
|---|---|
| `capabilities()` | none (static) |
| `plan(ctx, analysis, profile)` | `POST /uploads` + `PUT` chunks per local input, `POST /runs`, poll `GET /runs/{id}`, `GET /runs/{id}/artifacts?version=N`, downloads |
| `refine(ctx, edit, feedback)` | `POST /runs/{id}/refine`, poll, artifacts, downloads |
| `score(ctx, edit, renders)` | `GET /runs/{id}/artifacts?version=N`, download the `report` JSON |

The returned edit.json carries `x-hosted: {run_id, version, media, renders}`
so `refine` and `score` find the run again, also from another process. No
key is stored there.
