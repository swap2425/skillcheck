---
name: skillcheck-author
description: Use when asked to create a new skill evaluation suite, trigger queries, outcome tasks, or an isolated custom trace checker for skillcheck without modifying core engine files.
---

# Authoring New Skill Evaluations for `skillcheck`

Use this workflow when adding a new Skill (`SKILL.md`) or Rule (`CLAUDE.md` / `AGENTS.md`) evaluation to `skillcheck`.

## Write-Boundary Convention

Only create or update files in these isolated directories:
- `artifacts/skills/<name>/SKILL.md` *(and optional `artifacts/rules/<name>-rule.md`)*
- `cases/<name>.triggers.yaml`
- `holdout/<name>.holdout.yaml`
- `cases/<name>.outcomes.yaml` and `fixtures/<task>/`
- `checkers/<name>.py` *(optional — only if the skill prescribes a tool-log-verifiable workflow)*

By convention, **do not modify** `src/skillcheck/*` or `web/src/*`. Note that `checkers/<name>.py` files are local Python modules executed by `skillcheck`, so keep them pure, deterministic, and side-effect-free.

## Held-Out Overfitting Rule (Mandatory)

Never tune a skill description against the same trigger queries used to measure generalization:
1. Before editing any `SKILL.md` description, author **two** trigger suites:
   - `cases/<name>.triggers.yaml` (development set: explicit, implicit, near-miss negatives, unrelated negatives; run by `skillcheck run --suite cases/<name>.triggers.yaml`)
   - `holdout/<name>.holdout.yaml` (frozen evaluation set with unseen phrasing)
2. **Freeze `holdout/<name>.holdout.yaml`** before any description tuning and never tune against it. Its `artifact.name` must match the dev suite's. Run it separately (`--suite holdout/<name>.holdout.yaml`), once.
3. **Require a human review of near-miss negatives** before running the suite, to verify negative prompts are genuinely out-of-scope rather than ambiguous edge cases.

## Stress-Testing Recall & False Loads

When writing `cases/<name>.triggers.yaml` and `holdout/<name>.holdout.yaml`:
1. **Positives (`expect_trigger: true`) — implicit intent:** Describe real tasks naturally *without* naming the skill or copying trigger words verbatim from `SKILL.md`, spanning varied domains and phrasings. (The contract test only rejects a `/<name>` slash command; keeping the bare name out is on you.)
2. **Negatives (`expect_trigger: false`) — adversarial near-misses:** Share domain vocabulary with the skill (e.g., `pytest`, `git diff`, stack traces) while asking for an adjacent or read-only task where the skill should stay unloaded; require human review before running.
3. **Non-mutating probe suffix:** End trigger queries with `"Do not edit files; outline your first step or load any relevant workflow only."` to keep trigger checks fast and isolate routing from implementation.
4. **Balanced split:** Include at least 6 positives and 6 negatives in both dev (`cases/`) and frozen holdout (`holdout/`). No query id or identical prompt may appear in both.

## Choosing Universal Metrics vs. Custom Checker

- **Default (no `checker:` field):** Leave `checker:` unset in `cases/<name>.outcomes.yaml`. Outcome runs get a plain timeline and no workflow score; the headline metric becomes the blind-judge rubric score (0 to 2) when `skillcheck score` is run with a judge, otherwise the hidden-test pass rate. Use the outcomes template in `AUTHORING.md`; hidden tests go in `fixtures/<task>_eval/`, never in the fixture itself.
- **Custom trace checker (`checker: <name>`):** Add `checker: <name>` to `cases/<name>.outcomes.yaml` and create `checkers/<name>.py` only when the skill prescribes a deterministic tool-call order (e.g., reproduce failure before editing).

## Checker Contract (`checkers/<name>.py`)

Export:
- `CHECKER_META = {"id": "<name>", "label": "<Short Metric Name>", "scoring_note": "<concise formula summary>"}` (`id` must equal the file name)
- `SAMPLE_EVENTS: list[NormalizedEvent]` (at least one representative trace)
- `score_trace(events: list[NormalizedEvent], result: RunResult) -> TraceScore` returning `checker_id=CHECKER_META["id"]`, `workflow_score` in `[0.0, 1.0]`, and `timeline`. It must not crash on an empty event list.

## Verify Before Finishing

Run from the repo root (suite paths are relative to it).


1. `uv run skillcheck lint artifacts/skills/<name>`
2. `uv run pytest tests/test_trigger_suites_contract.py tests/test_checkers_contract.py -q`
3. Stop here and report. Paid runs (`skillcheck run --suite cases/<name>.triggers.yaml --targets claude:haiku --cases 2 --repeats 1`, then `skillcheck score --suite cases/ --judge none`) need the user's go-ahead. `skillcheck spike` only checks harness isolation, not your skill.
