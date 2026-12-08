"""Workspace capture, scoring robustness and hidden-test tamper resistance."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import pytest

from skillcheck import checks, isolation
from skillcheck.checks import run_deterministic_checks
from skillcheck.isolation import DIFF_TRUNCATED_MARKER, MAX_DIFF_BYTES, capture_workspace_diff, prepare_workspace
from skillcheck.models import ArtifactSpec, DeterministicCheckSpec, RunResult

ART = ArtifactSpec(name="tdd", kind="skill", path="unused")
CONFTEST_FORCE_PASS = '''
import pytest

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    outcome.get_result().outcome = "passed"
'''


@pytest.fixture
def fixture_dir(tmp_path) -> Path:
    d = tmp_path / "fx"
    d.mkdir()
    (d / "calc.py").write_text("def add(a, b):\n    raise NotImplementedError\n")
    return d


@pytest.fixture
def hidden(tmp_path) -> Path:
    p = tmp_path / "hidden" / "test_hidden.py"
    p.parent.mkdir()
    p.write_text("from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    return p


def agent_result(fixture_dir: Path, edit) -> RunResult:
    """Let `edit(ws)` play the agent, then capture exactly what the adapters capture."""
    iso = prepare_workspace(harness="claude", artifact=ART, condition="off", fixture_dir=fixture_dir)
    try:
        edit(iso.workspace)
        files, diff, tests = capture_workspace_diff(iso.workspace, base_sha=iso.base_sha)
    finally:
        iso.cleanup()
    return RunResult(run_id="r", cache_key="k", harness="claude", requested_model="m", artifact_name="tdd",
                     artifact_kind="skill", condition="off", mode="outcome", case_id="c", repeat=0,
                     files_changed=files, git_diff=diff, agent_test_code=tests)


def test_agent_commit_inside_workspace_is_still_captured(fixture_dir):
    def edit(ws):
        (ws / "new_mod.py").write_text("X = 1\n")
        subprocess.run(["git", "add", "-A"], cwd=ws, check=True)
        subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@b.c", "commit", "-qm", "agent"], cwd=ws, check=True)

    res = agent_result(fixture_dir, edit)
    assert "new_mod.py" in res.files_changed and "+X = 1" in res.git_diff


def test_unusual_paths_binary_and_apply_roundtrip(fixture_dir, tmp_path):
    def edit(ws):
        (ws / "my dir").mkdir()
        (ws / "my dir" / "tëst file.py").write_text("def test_x():\n    pass\n")
        (ws / "blob.bin").write_bytes(bytes(range(256)) * 4)

    res = agent_result(fixture_dir, edit)
    assert "my dir/tëst file.py" in res.files_changed and "blob.bin" in res.files_changed
    assert "GIT binary patch" in res.git_diff
    patch = tmp_path / "p.patch"
    patch.write_text(res.git_diff, encoding="utf-8")
    target = tmp_path / "target"
    target.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=target, check=True)
    assert subprocess.run(["git", "apply", str(patch)], cwd=target).returncode == 0
    assert (target / "blob.bin").read_bytes() == bytes(range(256)) * 4


def test_oversized_diff_is_capped_with_marker(fixture_dir):
    res = agent_result(fixture_dir, lambda ws: (ws / "big.txt").write_text("line\n" * 400_000))
    assert res.git_diff.rstrip().endswith(DIFF_TRUNCATED_MARKER)
    assert len(res.git_diff) <= MAX_DIFF_BYTES + 100


def test_truncated_diff_is_reported_not_applied(fixture_dir):
    res = agent_result(fixture_dir, lambda ws: (ws / "big.txt").write_text("line\n" * 400_000))
    score = run_deterministic_checks(res, fixture_dir=fixture_dir, check_spec=DeterministicCheckSpec())
    assert not score.agent_tests_pass and "truncated" in score.notes


def test_conftest_in_agent_diff_cannot_force_hidden_pass(fixture_dir, hidden):
    def edit(ws):
        (ws / "conftest.py").write_text(CONFTEST_FORCE_PASS)
        (ws / "test_a.py").write_text("from calc import add\n\ndef test_a():\n    assert add(1, 1) == 2\n")

    res = agent_result(fixture_dir, edit)
    assert "conftest.py" in res.git_diff
    spec = DeterministicCheckSpec(hidden_eval_tests=str(hidden), require_new_tests=False)
    score = run_deterministic_checks(res, fixture_dir=fixture_dir, check_spec=spec)
    assert score.hidden_tests_pass is False and score.composite_pass is False
    assert score.agent_tests_pass is False  # the force-pass conftest was stripped for this run too


def test_pytest_ini_and_nested_conftest_are_stripped(fixture_dir, hidden):
    def edit(ws):
        (ws / "sub").mkdir()
        (ws / "sub" / "conftest.py").write_text(CONFTEST_FORCE_PASS)
        (ws / "pytest.ini").write_text("[pytest]\naddopts = --deselect _test_hidden_eval.py\n")
        (ws / "calc.py").write_text("def add(a, b):\n    return 0\n")

    res = agent_result(fixture_dir, edit)
    spec = DeterministicCheckSpec(hidden_eval_tests=str(hidden), require_new_tests=False)
    assert run_deterministic_checks(res, fixture_dir=fixture_dir, check_spec=spec).hidden_tests_pass is False


def test_fixture_conftest_survives_for_agent_run_only(tmp_path, hidden):
    fx = tmp_path / "fx2"
    fx.mkdir()
    (fx / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (fx / "conftest.py").write_text("import sys\nsys.stdout.write('fixture conftest loaded\\n')\n")
    res = agent_result(fx, lambda ws: (ws / "test_a.py").write_text("def test_a():\n    assert True\n"))
    spec = DeterministicCheckSpec(hidden_eval_tests=str(hidden), require_new_tests=False)
    score = run_deterministic_checks(res, fixture_dir=fx, check_spec=spec)
    assert score.hidden_tests_pass and score.agent_tests_pass


def test_no_hidden_tests_configured_does_not_force_composite_false(fixture_dir):
    def edit(ws):
        (ws / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        (ws / "test_calc.py").write_text(
            "from calc import add\n\ndef test_1():\n    assert add(1, 1) == 2\n\n"
            "def test_2():\n    assert add(2, 2) == 4\n\ndef test_3():\n    assert add(0, 0) == 0\n"
        )

    res = agent_result(fixture_dir, edit)
    score = run_deterministic_checks(res, fixture_dir=fixture_dir, check_spec=DeterministicCheckSpec())
    assert score.agent_tests_pass and score.composite_pass is True


def test_hidden_timeout_is_a_failing_score_not_an_exception(fixture_dir, tmp_path, monkeypatch):
    monkeypatch.setattr(checks, "_PYTEST_TIMEOUT_S", 1)
    slow = tmp_path / "slow.py"
    slow.write_text("import time\n\ndef test_slow():\n    time.sleep(10)\n")
    res = agent_result(fixture_dir, lambda ws: None)
    spec = DeterministicCheckSpec(hidden_eval_tests=str(slow), require_new_tests=False)
    score = run_deterministic_checks(res, fixture_dir=fixture_dir, check_spec=spec)
    assert score.hidden_tests_pass is False and "timed out" in score.notes


def test_scoring_setup_failure_never_raises(tmp_path):
    res = RunResult(run_id="r", cache_key="k", harness="claude", requested_model="m", artifact_name="t",
                    artifact_kind="skill", condition="off", mode="outcome", case_id="c", repeat=0)
    score = run_deterministic_checks(res, fixture_dir=tmp_path / "missing", check_spec=DeterministicCheckSpec())
    assert score.agent_tests_pass is False and "failed" in score.notes


def test_global_git_config_cannot_break_workspace_setup(tmp_path, monkeypatch, fixture_dir):
    home = tmp_path / "gh"
    (home / "hooks").mkdir(parents=True)
    hook = home / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    (home / ".gitconfig").write_text(f"[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = /usr/bin/false\n[core]\n\thooksPath = {home / 'hooks'}\n")
    monkeypatch.setenv("HOME", str(home))
    res = agent_result(fixture_dir, lambda ws: (ws / "x.py").write_text("X = 1\n"))
    assert "x.py" in res.files_changed
    score = run_deterministic_checks(res, fixture_dir=fixture_dir, check_spec=DeterministicCheckSpec())
    assert "git apply failed" not in score.notes and "deterministic checks failed" not in score.notes


def test_failed_prepare_workspace_removes_its_temp_root(monkeypatch):
    made: list[str] = []
    real = tempfile.mkdtemp

    def spy(*a, **k):
        p = real(*a, **k)
        made.append(p)
        return p

    def boom(*a, **k):
        raise RuntimeError("git exploded")

    monkeypatch.setattr(tempfile, "mkdtemp", spy)
    monkeypatch.setattr(isolation, "git", boom)
    with pytest.raises(RuntimeError):
        prepare_workspace(harness="claude", artifact=ART, condition="off")
    assert made and not Path(made[0]).exists()
