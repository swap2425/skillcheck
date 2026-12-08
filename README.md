# skillcheck

**Cross-harness, model-tier evaluator for Agent Skills (`SKILL.md`) and Rules (`AGENTS.md` / `CLAUDE.md`).**

Agent Skills (`SKILL.md`) promise *"write once, run everywhere"*, yet coding-agent harnesses churn constantly and small vs. flagship models respond very differently to workflow instructions. `skillcheck` measures whether a Skill or Rule actually triggers, improves objective correctness and workflow discipline, and pays for its latency and token context tax.

## What `skillcheck` measures

- **Model-tier ROI:** Explicit `harness:model` routing with pinned `--effort` levels across small (`claude-haiku-5-5`, `gemini-4-hydrogen`), balanced (`claude-sonnet-5-5`), and flagship tiers.
- **Clean-room vs. real-setup isolation:**
  - **Claude Code:** `--setting-sources project --strict-mcp-config --plugin-dir` + full `system/init` leak check (plugins, MCP servers, non-builtin skills) and `.git/info/exclude` (zero mount commits).
  - **Antigravity (`agy`):** Clean-room 5-file state-only temporary `HOME` (zero user plugins, MCP servers, or conversation history).
  - **Cursor (`agent`):** Clean temp `HOME` when `CURSOR_API_KEY` is set; explicitly badged *"Real user setup"* under local subscription login.
- **Built-in skill clash detection:** Trigger tests classify every run as `ours / builtin / other / none` (catching built-in collisions like Claude's built-in `code-review` or `debug`). The built-in name lists cover Claude and Antigravity; the Cursor list is empty, so Cursor clashes are not detected.
- **Verbatim Skills vs. Rules comparison:** Compares on-demand `SKILL.md` progressive disclosure against the exact same instructions delivered as an always-on rule (`CLAUDE.md` / `AGENTS.md`), tracking Turn-1 token context tax (reported for Claude and Antigravity; Cursor reports `n/a` because its stream only gives cumulative usage).
- **Multi-layer scoring & privacy controls:**
  - **Layer 1 (Deterministic code):** Agent `pytest` suite + hidden evaluation tests injected only at scoring time.
  - **Layer 2 (Deterministic trace):** Local `stream-json` behavioral checks (`test_before_impl`, `red_before_green`, vertical slicing).
  - **Layer 3 (Tool-less blind judge):** Order-swapped `(A,B)` / `(B,A)` judging in an empty directory with `--json-schema`, plus an opt-in blinding audit (`--blinding-check N`). Supports `--judge none` (100% local) and `--judge-input diff-only|redacted-thread`.
  - **Layer 4 (Human calibration):** Interactive `skillcheck label` terminal helper computing Cohen's $\kappa$.
- **Honest statistics & offline dashboard:** Case/query-cluster bootstrap 95% CIs (never treating repeats of one case as independent trials), Wilson CIs for independent binary outcomes, explicit `"No clear difference"` badges, and a single self-contained offline `reports/dashboard.html`.

## Prerequisites

- Python 3.12+ and [uv](https://docs.astral.sh/uv/); Node 22.22+ (or 24+) only for the web UI.
- The harness CLIs you target, installed **and logged in**: `claude`, `agy` (Antigravity), `agent` (Cursor).
- **`skillcheck run` spends real money.** Runs are capped by `--max-estimated-usd` (default 35) and `--max-wall-minutes`.
- **Agents run with your file access** (Bash tool, `--dangerously-skip-permissions` / `--force`). Use a throwaway VM or container for any suite you do not trust.
- With `CURSOR_API_KEY` set, Cursor runs in a clean temp `HOME`; without it Cursor runs in "real user setup" mode (your own config and login).
- Run from a repo checkout: `checkers/`, `cases/`, and `fixtures/` are not included in the wheel.

## Harness setup & login

Install and authenticate only the harnesses you plan to evaluate:

- **Claude Code (`claude`)**: run `claude auth login` (verify with `claude auth status`) or export `ANTHROPIC_API_KEY`. Always runs isolated via `--setting-sources project --strict-mcp-config --plugin-dir`.
- **Antigravity (`agy`)**: sign in via the Antigravity app or CLI once (verify with `agy --version`). `skillcheck` copies only the 5 static auth/config files under `~/.gemini/` into a temporary `HOME` (zero user plugins, MCP servers, or history).
- **Cursor (`agent`)**:
  - **Clean-room (recommended):** `export CURSOR_API_KEY=...` — runs inside an isolated temp `HOME`.
  - **Subscription login (`not sandboxed`):** run `agent login` (verify with `agent status`) — runs under your real `HOME` and is explicitly marked `not sandboxed` in reports and the UI.

Verify auth and isolation before a full matrix (spends a small amount of API usage; include only the harnesses you have installed):

```bash
uv run skillcheck spike --targets claude:haiku,antigravity:gemini-4-hydrogen-low,cursor:claude-haiku-5-5-low
```

## Quickstart

```bash
uv sync --dev

# 1. Pre-flight lint (frontmatter, disable-model-invocation, built-in/global collisions, token tax)
uv run skillcheck lint artifacts/skills/*

# 2. Honest statistical power & CI-width table
uv run skillcheck plan --cases 6 --repeats 3

# 3. Verify installed harnesses, isolation, and zero leakage
uv run skillcheck spike --targets claude:haiku,antigravity:gemini-4-hydrogen-low

# 4. Run cached & resumable evaluations
# (third-party suites in cases/ need the skills listed in artifacts/manifest.yaml)
uv run skillcheck run --suite cases/vague-control.triggers.yaml --targets claude:haiku --effort medium --repeats 3

# 5. Score locally (--judge none) or with a clean-room cross-family blind judge
uv run skillcheck score --runs-dir runs --suite cases --judge none
uv run skillcheck score --runs-dir runs --suite cases --judge antigravity:gemini-4-hydrogen-high --judge-input redacted-thread --blinding-check 10

# 6. Hand-label 30 blind pairs for Cohen's kappa (labels/ is empty until you label)
uv run skillcheck label --runs-dir runs --sample 30

# 7. Render self-contained offline HTML dashboard (needs `cd web && npm run build:offline` first)
uv run skillcheck report --runs-dir runs --out reports/dashboard.html
```

## Commands

Run `uv run skillcheck --help` (and `skillcheck <command> --help`) for all options.

- `run`: key options `--mode all|trigger|outcome`, `--conditions off,skill_on,rule_on`, `--max-estimated-usd`, `--max-wall-minutes`, `--concurrency`, `--retry-failed`, `--cases`, `--repeats`.
- `app`: serve the dashboard and blind labeler (`--runs-dir`, `--labels`, `--artifacts-dir`, `--web-dist`, `--host`, `--port`). It binds to loopback only; a non-loopback `--host` needs `--allow-remote` and exposes run data (diffs, threads) to the network.
- `score`: also takes `--rescore` (default skips runs that already have deterministic scores).
- `report`: also takes `--artifacts-dir`; needs the offline web build (see Web UI).
- `check`: CI quality gate; exits non-zero when trigger recall is below `--min-recall` (0.8) or false-trigger rate exceeds `--max-fpr` (0.1); filter with `--skill`, `--harness`.
- `generate ARTIFACT --out FILE`: draft 12 trigger queries (6 positive, 6 negative) from a `SKILL.md` using a harness model (paid).

## Web UI

```bash
cd web && npm ci && npm run build
cd .. && uv run skillcheck app --runs-dir runs
```

Offline report: `cd web && npm run build:offline`, then `uv run skillcheck report --runs-dir runs --out reports/dashboard.html`.

## Development

```bash
uv sync --dev
uv run pytest -q
cd web && npm ci && npm run typecheck && npm run lint && npm test && npm run build
```

## Pricing transparency

- On **Claude Code**, headline cost uses the CLI's reported `total_cost_usd` (`costBasis: list`), cross-checked against `pricing.yaml` within 5% in unit tests.
- On **Antigravity** and **Cursor**, models with verified published list prices report `API-equivalent` cost (billing separate `thinking_tokens` at output rate); models without verified published list prices report `n/a` alongside exact token counts and latency — never fabricated estimates.

## Third-party skills

Only the synthetic control skill (`artifacts/skills/vague-control/`) is committed to this repository. See `artifacts/manifest.yaml` for upstream sources of locally evaluated third-party skills.

## Adding a new skill & custom trace checker

Drop-in evaluations live outside core code under `artifacts/`, `cases/`, `holdout/`, `fixtures/`, and optional `checkers/<name>.py` (declared via `checker: <name>` in `cases/<name>.outcomes.yaml`; without `checker:` the headline metric is the blind-judge score when `skillcheck score` runs with a judge, otherwise the hidden-test pass rate). See [AUTHORING.md](AUTHORING.md) and the bundled authoring skill [skills/skillcheck-author/SKILL.md](skills/skillcheck-author/SKILL.md) for the contract, held-out anti-overfitting rule, and copy-paste prompts.
