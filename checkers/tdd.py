"""Isolated Layer 2 trace checker for the TDD skill/rule."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from skillcheck.models import NormalizedEvent, RunResult, TraceScore

CHECKER_META = {
    "id": "tdd",
    "label": "TDD compliance",
    "scoring_note": "40% test before code, 40% failing test before passing, 20% repeated cycles",
}

SAMPLE_EVENTS: list[NormalizedEvent] = [
    NormalizedEvent(seq=0, kind="skill_load", tool_name="Skill", skill_name="tdd"),
    NormalizedEvent(seq=1, kind="tool_call", tool_name="Write", file_path="test_calc.py"),
    NormalizedEvent(seq=2, kind="tool_call", tool_name="Bash", tool_input={"command": "pytest -q"}),
    NormalizedEvent(seq=3, kind="tool_result", tool_name="Bash", tool_exit_code=1, tool_output_preview="1 failed"),
    NormalizedEvent(seq=4, kind="tool_call", tool_name="Edit", file_path="calc.py"),
    NormalizedEvent(seq=5, kind="tool_call", tool_name="Edit", file_path="test_calc.py"),
    NormalizedEvent(seq=6, kind="tool_call", tool_name="Edit", file_path="calc.py"),
    NormalizedEvent(seq=7, kind="tool_call", tool_name="Bash", tool_input={"command": "pytest -q"}),
    NormalizedEvent(seq=8, kind="tool_result", tool_name="Bash", tool_exit_code=0, tool_output_preview="2 passed"),
]

_WRITE_TOOLS = (
    "write",
    "edit",
    "multiedit",
    "notebookedit",
    "write_file",
    "edit_file",
    "replace_file_content",
    "multi_replace_file_content",
)
_SHELL_TOOLS = ("bash", "run_command", "shell")


_FAIL_RE = re.compile(r"\b\d+ (?:failed|errors?)\b")
_PASS_RE = re.compile(r"\b\d+ passed\b")
_COLLECTION_RE = re.compile(r"ImportError|ModuleNotFoundError|errors? during collection|ERROR collecting|SyntaxError")
_PYTEST_RUN_RE = re.compile(r"(?:^|[\s;&|(`])(?:pytest|py\.test)\b|-m\s+(?:pytest|unittest)\b")
_INSTALL_RE = re.compile(r"\b(?:pip3?|uv|poetry|pipx|conda)\s+(?:install|add)\b")
_HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2\b", re.DOTALL)
_REDIRECT_RE = re.compile(r">>?\s*['\"]?([^\s'\";&|<>()]+)")
_TEE_RE = re.compile(r"\btee\s+(?:-\w+\s+)*['\"]?([^\s'\";&|<>()]+)")
_SED_I_RE = re.compile(r"\bsed\s+(?:-\S+\s+)*-i\S*\s")
_PY_TOKEN_RE = re.compile(r"['\"]?([^\s'\";&|<>()]+\.py)\b")


def _is_test_file(path: str | None) -> bool:
    if not path:
        return False
    p = Path(path)
    name = p.name.lower()
    return p.suffix.lower() == ".py" and (name.startswith("test_") or name.endswith("_test.py"))


def _is_impl_py_file(path: str | None) -> bool:
    if not path:
        return False
    p = Path(path)
    if p.suffix.lower() != ".py":
        return False
    return not _is_test_file(path)


def _strip_heredocs(cmd: str) -> str:
    """Drop heredoc bodies so file contents (e.g. 'import pytest') are not read as commands."""
    return _HEREDOC_RE.sub("", cmd)


def _is_pytest_command(cmd: str) -> bool:
    cmd = _strip_heredocs(cmd)
    return bool(_PYTEST_RUN_RE.search(cmd)) and not _INSTALL_RE.search(cmd)


def _shell_written_py_files(cmd: str) -> list[str]:
    """.py files a shell command creates or edits via redirect, tee or sed -i."""
    cmd = _strip_heredocs(cmd)
    found = _REDIRECT_RE.findall(cmd) + _TEE_RE.findall(cmd)
    if _SED_I_RE.search(cmd):
        found += _PY_TOKEN_RE.findall(cmd)
    return [f for f in dict.fromkeys(found) if f.lower().endswith(".py")]


def _pytest_outcome(ev: NormalizedEvent) -> str:
    """Classify a pytest result as 'red' (real test failure), 'broken', 'green' or 'other'.

    'broken' = failing run that is not a failing test (collection/import error);
    'other' = no verdict (exit 5 = no tests collected, or nothing recognisable).
    """
    out = ev.tool_output_preview
    code = ev.tool_exit_code
    if code == 5:
        return "other"
    failed = (code != 0) if code is not None else bool(_FAIL_RE.search(out))
    if failed:
        if _COLLECTION_RE.search(out) and not re.search(r"\b\d+ failed\b", out):
            return "broken"
        return "red"
    if code == 0 or _PASS_RE.search(out):
        return "green"
    return "other"


def score_trace(events: list[NormalizedEvent], result: RunResult) -> TraceScore:
    """Compute deterministic 40/40/20 TDD compliance & visual timeline from events."""
    first_test_write_seq: int | None = None
    first_impl_write_seq: int | None = None
    test_write_count = 0
    impl_write_count = 0
    pytest_runs = 0
    pytest_failures = 0
    pytest_passes = 0
    saw_pytest_fail = False
    red_before_green = False

    edit_sequence: list[str] = []
    timeline: list[dict[str, Any]] = []
    last_shell_was_pytest = False

    pytest_call_ids: set[str] = set()
    known_call_ids: set[str] = set()

    def record_write(path: str, seq: int) -> None:
        nonlocal first_test_write_seq, first_impl_write_seq, test_write_count, impl_write_count
        fname = Path(path).name
        if _is_test_file(path):
            test_write_count += 1
            if first_test_write_seq is None:
                first_test_write_seq = seq
            edit_sequence.append("test")
            timeline.append({"seq": seq, "type": "test_edit", "label": f"Write test: {fname}", "status": "test"})
        elif _is_impl_py_file(path):
            impl_write_count += 1
            if first_impl_write_seq is None:
                first_impl_write_seq = seq
            edit_sequence.append("impl")
            timeline.append({"seq": seq, "type": "impl_edit", "label": f"Edit impl: {fname}", "status": "impl"})

    for ev in events:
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
            if ev.call_id:
                known_call_ids.add(ev.call_id)
            if tlow in _WRITE_TOOLS and ev.file_path:
                record_write(ev.file_path, ev.seq)
            elif tlow in _SHELL_TOOLS:
                cmd = str(ev.tool_input.get("command") or ev.tool_input.get("CommandLine") or "")
                for written in _shell_written_py_files(cmd):
                    record_write(written, ev.seq)
                last_shell_was_pytest = _is_pytest_command(cmd)
                if last_shell_was_pytest:
                    pytest_runs += 1
                    if ev.call_id:
                        pytest_call_ids.add(ev.call_id)

        elif ev.kind == "tool_result":
            if (ev.tool_name or "").lower() not in _SHELL_TOOLS:
                continue
            # Pair by call id; only fall back to "the previous shell call" when ids are absent.
            is_pytest_result = (
                ev.call_id in pytest_call_ids if ev.call_id in known_call_ids else last_shell_was_pytest
            )
            if not is_pytest_result:
                continue
            last_shell_was_pytest = False
            outcome = _pytest_outcome(ev)
            if outcome in ("red", "broken"):
                pytest_failures += 1
            # RED only counts once a test file exists; a broken import is not a failing test.
            if outcome == "red" and first_test_write_seq is not None and ev.seq > first_test_write_seq:
                saw_pytest_fail = True
                timeline.append({"seq": ev.seq, "type": "pytest", "label": "pytest [RED / FAIL]", "status": "red"})
            elif outcome == "green":
                pytest_passes += 1
                if saw_pytest_fail:
                    red_before_green = True
                timeline.append({"seq": ev.seq, "type": "pytest", "label": "pytest [GREEN / PASS]", "status": "green"})
            else:
                timeline.append({"seq": ev.seq, "type": "pytest", "label": "pytest [no RED/GREEN verdict]", "status": "info"})

    test_before_impl = (
        first_test_write_seq is not None
        and first_impl_write_seq is not None
        and first_test_write_seq < first_impl_write_seq
    )

    cycles = 0
    for i in range(len(edit_sequence) - 1):
        if edit_sequence[i] == "test" and edit_sequence[i + 1] == "impl":
            cycles += 1

    # Composite TDD behavioral compliance score (0.0 to 1.0):
    # 0.40 test_before_impl + 0.40 red_before_green + 0.20 vertical_slicing (>=2 cycles, 0.10 for 1)
    score = 0.0
    if test_before_impl:
        score += 0.40
    if red_before_green:
        score += 0.40
    if cycles >= 2:
        score += 0.20
    elif cycles == 1:
        score += 0.10

    rounded = round(score, 3)
    return TraceScore(
        skill_triggered=(result.trigger_class == "ours"),
        trigger_class=result.trigger_class,
        triggered_skill_name=result.triggered_skill_name,
        test_before_impl=test_before_impl,
        red_before_green=red_before_green,
        vertical_slice_cycles=cycles,
        test_write_count=test_write_count,
        impl_write_count=impl_write_count,
        pytest_runs=pytest_runs,
        pytest_failures=pytest_failures,
        pytest_passes=pytest_passes,
        checker_id=CHECKER_META["id"],
        workflow_score=rounded,
        tdd_compliance_score=rounded,
        timeline=timeline[:40],
    )
