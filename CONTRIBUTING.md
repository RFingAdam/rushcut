# Contributing

Issues and PRs are welcome.

## Run a checkout

Headless (no NLE): [docs/FFMPEG.md](docs/FFMPEG.md)

```
cd server
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest
python -m rushcut
```

VEGAS live host: [docs/SETUP.md](docs/SETUP.md)

1. Windows + VEGAS Pro 22+
2. Prefer `host\build.ps1` (Application Extension auto-start), or copy
   `host/VegasDirectorHost.cs` into a Script Menu folder and run
   *Tools > Scripting > VegasDirectorHost*
3. `python -m rushcut` (`python -m vegas_director_mcp` still works)

Python tests (no VEGAS, no Resolve): from `server/`, `pip install -e ".[dev]"`
then from the repo root run `make verify`. That is lint, typecheck, `pytest`,
and one tiny `rushcut apply` smoke render. Tests mock the VEGAS host, inject
a fake Resolve API, and generate tiny ffmpeg clips. Do not point CI at a
live Resolve. See [docs/VERIFY.md](docs/VERIFY.md).

Do not describe a GUI-less VEGAS — Pro 22 does not document one.

## Docs vs code

If you change a host method or MCP tool, update
[docs/API_COVERAGE.md](docs/API_COVERAGE.md) and
[docs/PROTOCOL.md](docs/PROTOCOL.md) in the same PR. Do not describe
planned work as implemented. Commands in
[docs/PROFILES.md](docs/PROFILES.md), [docs/DIRECTORS.md](docs/DIRECTORS.md),
[docs/PROMPTS.md](docs/PROMPTS.md), [docs/RUNS.md](docs/RUNS.md), and the README automated-edits section
must either exist on main or sit in a fence marked `Coming soon`.
`server/tests/test_docs.py` walks those fences.

## Secrets

Never commit `%LOCALAPPDATA%\vegas-director-mcp\token`, user home paths,
or patch leftovers (`*.bak`, `*_dump.txt`, already-applied `patch_*.py`).

## Affiliation

This is not a MAGIX or Blackmagic product. Keep the disclaimer in
[NOTICE](NOTICE) and the README. Do not imply endorsement.

## License

AGPL-3.0-or-later. See [LICENSE](LICENSE). By contributing you agree your changes are licensed the same way. Do not change the license terms in drive-by PRs.

## Releasing

`rushcut-mcp` is not on PyPI yet. Leave the clone-based install docs as they
are until the first upload lands.

`.github/workflows/release.yml` publishes from a `v*` tag on `main` through
trusted publishing. It does not use a PyPI token, and `publish` is skipped on
pull requests.

Before tagging `v0.4.0`:

1. Merge the packaging PR once its checks (test, build, verify) are green.
2. Add a pending publisher at https://pypi.org/manage/account/publishing/:
   project `rushcut-mcp`, owner `RFingAdam`, repository `rushcut`,
   workflow `release.yml`, environment `pypi`.
3. Push the `v0.4.0` tag from `main`. The tag must match
   `version` in `server/pyproject.toml`.
