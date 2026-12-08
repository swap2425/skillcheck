"""Layer 1 (deterministic pytest + hidden tests) and Layer 2 (stream-json TDD trace) checks."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from skillcheck.adapters.base import run_cli
from skillcheck.isolation import DIFF_TRUNCATED_MARKER, build_base_env, git
from skillcheck.models import (
    DeterministicCheckSpec,
    DeterministicScore,
    NormalizedEvent,
    RunResult,
    TraceScore,
)

_TEST_FN_RE = re.compile(r"^\s*def\s+test_[a-zA-Z0-9_]+\s*\(", re.MULTILINE)
_PYTEST_PASSED_RE = re.compile(r"(\d+)\s+passed")
_PYTEST_FAILED_RE = re.compile(r"(\d+)\s+(?:failed|error)")


def _is_test_file(path: str | None) -> bool:
    if not path:
        return False
    name = Path(path).name.lower()
    return name.startswith("test_") or name.endswith("_test.py")


def _is_impl_py_file(path: str | None) -> bool:
    if not path:
        return False
    p = Path(path)
    if p.suffix.lower() != ".py":
        return False
    return not _is_test_file(path)


def _parse_pytest_counts(stdout: str, stderr: str) -> tuple[int, int]:
    combined = f"{stdout}\n{stderr}"
    passed = sum(int(m) for m in _PYTEST_PASSED_RE.findall(combined))
    failed = sum(int(m) for m in _PYTEST_FAILED_RE.findall(combined))
    return passed, passed + failed


# Files that can change how pytest collects, configures or rewrites results. The agent's diff
# must not be able to carry them into the scoring workspace.
_PROTECTED_FILES = ("conftest.py", "pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml", ".coveragerc")
_PYTEST_TIMEOUT_S = 60


def _count_diff_lines(diff: str) -> tuple[int, int]:
    added = sum(1 for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff.splitlines() if ln.startswith("-") and not ln.startswith("---"))
    return added, removed


def _pytest(args: list[str], ws: Path) -> tuple[bool, int, int, bool]:
    """Run pytest in ws with a scrubbed env; return (exit_ok, passed, total, timed_out)."""
    rc, out, err, timed_out = run_cli(args, cwd=ws, env=build_base_env(), timeout_s=_PYTEST_TIMEOUT_S)
    passed, total = _parse_pytest_counts(out, err)
    return (rc == 0 and total > 0 and not timed_out), passed, total, timed_out


def run_deterministic_checks(
    result: RunResult,
    *,
    fixture_dir: Path,
    check_spec: DeterministicCheckSpec,
    repo_root: Path | None = None,
) -> DeterministicScore:
    """Reconstruct post-run workspace from fixture + git_diff, run agent tests & hidden eval tests.

    Never raises for a bad run: setup or pytest failures come back as a failing score with a note.
    """
    tmp = Path(tempfile.mkdtemp(prefix="skillcheck-eval-"))
    added, removed = _count_diff_lines(result.git_diff)
    try:
        return _score(result, tmp, fixture_dir, check_spec, repo_root, added, removed)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError, OSError) as exc:
        return DeterministicScore(
            lines_added=added,
            lines_removed=removed,
            notes=f"deterministic checks failed: {type(exc).__name__}: {str(exc)[:200]}",
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _score(
    result: RunResult,
    tmp: Path,
    fixture_dir: Path,
    check_spec: DeterministicCheckSpec,
    repo_root: Path | None,
    lines_added: int,
    lines_removed: int,
) -> DeterministicScore:
    ws = tmp / "ws"
    shutil.copytree(
        fixture_dir,
        ws,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".git", "*_hidden*"),
    )
    git(ws, "init", "-q")
    git(ws, "add", "-A")
    git(ws, "commit", "-q", "-m", "base")

    notes: list[str] = []
    if result.git_diff.strip():
        if result.git_diff.rstrip().endswith(DIFF_TRUNCATED_MARKER):
            return DeterministicScore(
                lines_added=lines_added,
                lines_removed=lines_removed,
                notes="git diff was truncated at capture time; workspace cannot be reconstructed",
            )
        patch_path = tmp / "changes.patch"
        patch_path.write_text(result.git_diff, encoding="utf-8")
        excludes = [f"--exclude={pat}" for n in _PROTECTED_FILES for pat in (n, f"*/{n}")]
        ap = git(ws, "apply", "--whitespace=nowarn", *excludes, str(patch_path), check=False)
        if ap.returncode != 0:
            notes.append(f"git apply failed: {ap.stderr.decode('utf-8', 'replace').strip()[:200]}")
            return DeterministicScore(
                lines_added=lines_added,
                lines_removed=lines_removed,
                notes="; ".join(notes),
            )
    else:
        notes.append("Empty git diff (no files modified)")

    # Count new test functions in workspace test files
    new_test_fns = 0
    for fpath in result.files_changed:
        if _is_test_file(fpath):
            full = ws / fpath
            if full.is_file():
                new_test_fns += len(_TEST_FN_RE.findall(full.read_text(encoding="utf-8", errors="replace")))

    # Agent suite keeps the fixture's own conftest/config (never the agent's, see exclude above).
    pytest_bin = _find_pytest(repo_root)
    agent_tests_pass, a_passed, a_total, a_timeout = _pytest(
        [*pytest_bin, "-q", "--tb=short", "-p", "no:cacheprovider"], ws
    )
    if a_timeout:
        notes.append(f"Agent tests timed out after {_PYTEST_TIMEOUT_S}s")

    # Inject hidden evaluation test file ONLY now (never visible during agent execution)
    hidden_pass = False
    h_passed = 0
    h_total = 0
    if check_spec.hidden_eval_tests:
        h_src = Path(check_spec.hidden_eval_tests)
        if not h_src.is_absolute() and repo_root is not None:
            h_src = repo_root / h_src
        if h_src.exists():
            h_dst = ws / "_test_hidden_eval.py"
            shutil.copy2(h_src, h_dst)
            # No conftest, no ini file: nothing the agent or fixture ships can alter the verdict.
            hidden_pass, h_passed, h_total, h_timeout = _pytest(
                [
                    *pytest_bin, "-q", "--tb=short", "-p", "no:cacheprovider",
                    "--noconftest", "-c", os.devnull, "--rootdir", str(ws), str(h_dst),
                ],
                ws,
            )
            if h_timeout:
                notes.append(f"Hidden tests timed out after {_PYTEST_TIMEOUT_S}s")
            elif not hidden_pass:
                notes.append(f"Hidden tests: {h_passed}/{h_total} passed")
        else:
            notes.append(f"Hidden eval file not found: {h_src}")

    hidden_rate = round(h_passed / h_total, 4) if h_total > 0 else 0.0
    tests_req_ok = (not check_spec.require_new_tests) or (new_test_fns >= check_spec.min_test_functions)
    hidden_ok = hidden_pass if check_spec.hidden_eval_tests else True
    composite = hidden_ok and agent_tests_pass and tests_req_ok

    return DeterministicScore(
        agent_tests_pass=agent_tests_pass,
        agent_tests_passed_count=a_passed,
        agent_tests_total_count=a_total,
        new_test_functions=new_test_fns,
        hidden_tests_pass=hidden_pass,
        hidden_passed_count=h_passed,
        hidden_total_count=h_total,
        hidden_pass_rate=hidden_rate,
        lines_added=lines_added,
        lines_removed=lines_removed,
        composite_pass=composite,
        notes="; ".join(notes),
    )


def _find_pytest(repo_root: Path | None) -> list[str]:
    if repo_root is not None:
        venv_py = repo_root / ".venv" / "bin" / "pytest"
        if venv_py.exists():
            return [str(venv_py)]
    local_venv = Path(__file__).resolve().parents[2] / ".venv" / "bin" / "pytest"
    if local_venv.exists():
        return [str(local_venv)]
    return ["pytest"]


def _generic_trace(result: RunResult) -> TraceScore:
    """Build a generic tool-call timeline with no skill-specific workflow score."""
    timeline: list[dict[str, Any]] = []
    for ev in result.events:
        if ev.kind == "skill_load":
            timeline.append(
                {
                    "seq": ev.seq,
                    "type": "skill",
                    "label": f"Load skill: {ev.skill_name}",
                    "status": "info",
                }
            )
        elif ev.kind == "tool_call":
            tlow = (ev.tool_name or "").lower()
            if ev.file_path:
                fname = Path(ev.file_path).name
                timeline.append(
                    {"seq": ev.seq, "type": "impl_edit", "label": f"Edit file: {fname}", "status": "impl"}
                )
            elif tlow in ("bash", "run_command", "shell"):
                cmd = str(ev.tool_input.get("command") or ev.tool_input.get("CommandLine") or "").strip()
                if cmd:
                    timeline.append(
                        {"seq": ev.seq, "type": "shell", "label": f"Run: {cmd[:48]}", "status": "info"}
                    )
    return TraceScore(
        skill_triggered=(result.trigger_class == "ours"),
        trigger_class=result.trigger_class,
        triggered_skill_name=result.triggered_skill_name,
        checker_id=None,
        workflow_score=None,
        tdd_compliance_score=0.0,
        timeline=timeline[:40],
    )


def analyze_trace(
    result: RunResult,
    *,
    checker: str | None = None,
    checkers_dir: Path | None = None,
) -> TraceScore:
    """Layer 2: Dispatch to an isolated per-skill trace checker if declared, else build generic timeline."""
    if checker and checker.strip():
        from skillcheck.checker_loader import load_checker

        loaded = load_checker(checker.strip(), checkers_dir=checkers_dir)
        return loaded.score_trace(result.events, result)
    return _generic_trace(result)
