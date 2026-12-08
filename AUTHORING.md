# Authoring new skill evals and trace checkers

Adding a new Skill or Rule evaluation needs no edits to `src/skillcheck/*` or `web/src/*`: you add YAML files (and optionally one checker file), and `skillcheck` runs, scores and shows them. Limits:

- Trigger results compare every skill side by side, but coding (outcome) results cover one skill per run set: runs are grouped by harness, model and mode, not by skill. Give each skill's coding tasks their own folder, `skillcheck run --runs-dir runs_<skill>`, and view it with `skillcheck app --runs-dir runs_<skill>`. Mixing two skills' coding runs in one folder averages them together.
- The dashboard shows one workflow-metric label per run set, and some internal field names are still TDD-named (`tdd_compliance`).
- A skill whose name ends in `control` is treated as a deliberately weak control on the Overview page: it is expected to fail and is left out of the readiness count.

Run every command from the repo root: artifact and fixture paths in suite files are relative to it.

## Files you add

| File | What it is |
| :--- | :--- |
| `artifacts/skills/<name>/SKILL.md` | The skill under test. Optional rule variant: `artifacts/rules/<name>-rule.md`. |
| `cases/<name>.triggers.yaml` | Dev trigger suite: `artifact` (`name`, `kind`, `path`) and `queries` (`id`, `prompt`, `expect_trigger`; `category` is optional). |
| `holdout/<name>.holdout.yaml` | Frozen held-out trigger suite, same shape. Its `artifact.name` must match a dev suite. |
| `cases/<name>.outcomes.yaml` | Coding tasks: `artifact`, optional `rule_variant`, optional `checker`, and `cases` (`id`, `prompt`, `fixture`, optional `deterministic_checks.hidden_eval_tests`). See the template below. |
| `fixtures/<task>/` | The starting code for a task. Hidden tests go in a separate folder (e.g. `fixtures/<task>_eval/test_hidden.py`), never in the fixture. |
| `checkers/<name>.py` | Optional. Only when the skill prescribes a tool-call order you can check from logs. |

### Outcomes template

The shipped fixtures (`fixtures/rate_limiter/` and its hidden tests in `fixtures/rate_limiter_eval/`) work as a starting point:

```yaml
artifact:
  name: <name>
  kind: skill
  path: artifacts/skills/<name>
rule_variant:            # optional: the same guidance as an always-on rule
  name: <name>-rule
  kind: rule
  path: artifacts/rules/<name>-rule.md
checker: <name>          # optional: checkers/<name>.py
cases:
  - id: rate_limiter
    fixture: fixtures/rate_limiter
    prompt: |
      Implement the sliding-window rate limiter in `limiter.py` and add pytest tests.
    deterministic_checks:
      hidden_eval_tests: fixtures/rate_limiter_eval/test_hidden.py
```

`cases/tdd.outcomes.yaml` is a fuller example, but it needs the `tdd` skill, which is third-party and not shipped (see `artifacts/manifest.yaml`).

This boundary is a convention, not enforced. Checkers are local Python that `skillcheck` imports and runs, with no sandbox, on `run`, `score` and `report`/`app`.

## Held-out rule (against overfitting)

If the same agent writes a skill description and its trigger queries, it can overfit: 100% on its own queries, worse on new wording. So:
1. Write `holdout/<name>.holdout.yaml` before tuning any description, and freeze it. (Convention: nothing stops you editing it later.)
2. Have a human review the near-miss negatives before running.
3. Tune only against `cases/<name>.triggers.yaml`. Run the held-out set separately, once:
   `uv run skillcheck run --suite holdout/<name>.holdout.yaml --targets claude:haiku --mode trigger --runs-dir runs_holdout/<name>` (paid). It is not part of the `cases/` dev suites.

`tests/test_trigger_suites_contract.py` enforces: at least 6 positives and 6 negatives per suite, unique ids, non-empty prompts, an existing artifact path, no `/<name>` slash command in positives, and no shared ids or identical prompts (after lowercasing and collapsing spaces) between a held-out suite and the dev suite with the same `artifact.name`. It does not catch reworded near-duplicates, or the bare skill name in a positive. A suite file missing its top-level `queries:` (or `cases:` for outcomes) fails loudly in both the tests and the CLI.

## Checker contract (`checkers/<name>.py`)

| Symbol | Type | Rule |
| :--- | :--- | :--- |
| `CHECKER_META` | `dict[str, str]` | Keys `id`, `label` (UI metric name), `scoring_note` (UI subtitle), all non-empty. `id` must equal the file name. |
| `SAMPLE_EVENTS` | `list[NormalizedEvent]` | At least one event; the contract test scores it. |
| `score_trace(events, result)` | returns `TraceScore` | Sets `checker_id` to the `id`, `workflow_score` in `[0.0, 1.0]`, and `timeline`. Must not crash on an empty event list. |
| `checker: <name>` | YAML field | Top-level in `cases/<name>.outcomes.yaml`. `tests/test_checkers_contract.py` fails if it names a checker that does not exist. |

Without `checker:`, outcome runs get a plain timeline and no workflow score. The headline metric is then the blind-judge rubric score (0 to 2) if you ran `score` with a judge, otherwise the hidden-test pass rate.

If a checker raises during `skillcheck run`, the run is still saved (with no workflow score) and a warning is logged; fix the checker and re-run `skillcheck score`. During `skillcheck score` a broken checker stops the command with its error.

`NormalizedEvent` fields: `seq`, `ts_offset_s`, `kind` (`init`, `skill_load`, `tool_call`, `tool_result`, `assistant_text`, `result`, `error`), `tool_name`, `tool_input`, `tool_output_preview`, `tool_exit_code`, `file_path`, `skill_name`, `text`, `usage`.

## Check, run, score, view

1. Free checks: `uv run skillcheck lint artifacts/skills/<name>` and `uv run pytest tests/test_trigger_suites_contract.py tests/test_checkers_contract.py -q`.
2. Small paid run: `uv run skillcheck run --suite cases/<name>.triggers.yaml --targets claude:haiku --cases 2 --repeats 1`. (Run from a repo checkout; `cases/`, `fixtures/`, `checkers/` are not in the wheel. Third-party suites need their skills from `artifacts/manifest.yaml`; `cases/vague-control.triggers.yaml` works on a fresh clone. `skillcheck spike` only checks harness isolation and does not test your skill.)
3. Score: `uv run skillcheck score --suite cases/ --judge none` (add a judge for the blind-judge metric; that is paid too).
4. View: `uv run skillcheck app`. The new skill appears in Explore, Triggers once trigger runs exist.

## Copy-paste harness prompts

### 1. Universal eval (no checker, uses the blind judge)
```text
Read skills/skillcheck-author/SKILL.md. Create a trigger and outcome evaluation for <skill-name> (at artifacts/skills/<skill-name>/SKILL.md) with no checker: field. Write cases/<skill-name>.triggers.yaml and a frozen holdout/<skill-name>.holdout.yaml first, then stop so I can review the near-miss negatives. Verify with `uv run skillcheck lint artifacts/skills/<skill-name>` and `uv run pytest tests/test_trigger_suites_contract.py tests/test_checkers_contract.py -q`. Do not modify src/skillcheck/ or web/src/, and do not start paid runs.
```

### 2. Workflow eval with a trace checker
```text
Read skills/skillcheck-author/SKILL.md. Create an evaluation for <skill-name> with a trace checker in checkers/<skill-name>.py, declared as `checker: <skill-name>` in cases/<skill-name>.outcomes.yaml (use the outcomes template in AUTHORING.md). Include CHECKER_META (id equal to the file name), SAMPLE_EVENTS and score_trace. Write a frozen holdout/<skill-name>.holdout.yaml before any description edits. Verify with `uv run skillcheck lint artifacts/skills/<skill-name>` and `uv run pytest tests/test_trigger_suites_contract.py tests/test_checkers_contract.py -q`. Do not modify src/skillcheck/ or web/src/, and do not start paid runs.
```
