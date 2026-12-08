# Contributing

## Setup
- Python 3.12+ and [uv](https://docs.astral.sh/uv/); Node 20+ for the web UI.
- `uv sync --dev`

## Tests
- `uv run pytest -q`
- `uv run skillcheck lint artifacts/skills/vague-control`

## Web UI
```bash
cd web && npm ci
npm run typecheck && npm run lint && npm test && npm run build
```

## Adding a skill
See [AUTHORING.md](AUTHORING.md). Run free checks before any paid `skillcheck run`; paid runs call real harness CLIs.

## Do not commit
- `runs*/` and `*.log` (run output, may contain prompts and transcripts)
- `reports/` (generated dashboards)
- `labels/*` except `labels/.gitkeep` (hand labels)
- saved `agent-browser` state files (live credentials)
- `.env` files, API keys, and third-party skills listed in `artifacts/manifest.yaml` with `committed: false`
