"""TDD trace checker: RED must be a real failing test after a test write."""

from __future__ import annotations

from skillcheck.checker_loader import load_checker
from skillcheck.models import NormalizedEvent as E
from skillcheck.models import RunResult

tdd = load_checker("tdd")


def score(*events: E):
    res = RunResult(run_id="r", cache_key="k", harness="claude", requested_model="m", artifact_name="tdd",
                    artifact_kind="skill", condition="skill_on", mode="outcome", case_id="c", repeat=0)
    return tdd.score_trace(list(events), res)


def write(seq, path, tool="Write"):
    return E(seq=seq, kind="tool_call", tool_name=tool, file_path=path)


def sh(seq, cmd, call_id=None):
    return E(seq=seq, kind="tool_call", tool_name="Bash", tool_input={"command": cmd}, call_id=call_id)


def res(seq, out, code=None, call_id=None):
    return E(seq=seq, kind="tool_result", tool_name="Bash", tool_output_preview=out, tool_exit_code=code, call_id=call_id)


def test_red_before_any_test_write_does_not_count():
    s = score(sh(0, "pytest"), res(1, "1 failed", 1), write(2, "test_a.py"), sh(3, "pytest"), res(4, "1 passed", 0))
    assert s.red_before_green is False


def test_normal_red_green_cycle():
    s = score(write(0, "test_a.py"), sh(1, "pytest -q"), res(2, "1 failed", 1), write(3, "a.py"), sh(4, "pytest"), res(5, "1 passed", 0))
    assert s.red_before_green and s.pytest_failures == 1 and s.pytest_passes == 1


def test_exit_code_5_and_import_errors_are_not_red():
    s = score(write(0, "test_a.py"), sh(1, "pytest"), res(2, "no tests ran", 5),
              sh(3, "pytest"), res(4, "ModuleNotFoundError: No module named 'a'\n1 error", 2),
              sh(5, "pytest"), res(6, "1 passed", 0))
    assert s.red_before_green is False


def test_word_failed_in_a_name_is_not_red():
    s = score(write(0, "test_a.py"), sh(1, "pytest"), res(2, "test_failed_login.py 3 passed", None))
    assert s.pytest_failures == 0 and s.pytest_passes == 1


def test_non_python_test_names_are_not_test_files():
    s = score(write(0, "test_notes.txt"), write(1, "a.py"))
    assert s.test_write_count == 0 and s.test_before_impl is False


def test_results_pair_by_call_id_not_adjacency():
    s = score(write(0, "test_a.py"), sh(1, "pytest", "p"), sh(2, "ls", "l"),
              res(3, "a.py\ntest_a.py", 0, "l"), res(4, "1 failed", 1, "p"))
    assert (s.pytest_runs, s.pytest_failures, s.pytest_passes) == (1, 1, 0)


def test_multiedit_and_notebookedit_are_write_tools():
    s = score(write(0, "test_a.py", "MultiEdit"), write(1, "a.py", "MultiEdit"), write(2, "nb.ipynb", "NotebookEdit"))
    assert (s.test_write_count, s.impl_write_count, s.test_before_impl) == (1, 1, True)


def test_shell_written_test_files_are_detected_and_heredoc_is_not_a_pytest_run():
    heredoc = "cat > tests/test_x.py <<'EOF'\nimport pytest\n\ndef test_x():\n    assert 1\nEOF"
    s = score(sh(0, heredoc), sh(1, "echo 'def test_y(): pass' | tee test_y.py"),
              sh(2, "sed -i 's/a/b/' test_z.py"), sh(3, "echo 'x = 1' > impl.py"))
    assert s.test_write_count == 3 and s.impl_write_count == 1 and s.pytest_runs == 0
    assert s.test_before_impl is True


def test_pip_install_pytest_is_not_a_run():
    assert score(sh(0, "pip install pytest")).pytest_runs == 0
