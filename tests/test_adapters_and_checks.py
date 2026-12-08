"""WP2 unit tests: stream-json parsers (all 3 harnesses), init leak checks, redactor, trace checks."""

from __future__ import annotations

import json
from pathlib import Path

from skillcheck.adapters.antigravity import parse_antigravity_stream
from skillcheck.adapters.base import classify_trigger
from skillcheck.adapters.claude import parse_claude_stream
from skillcheck.adapters.cursor import parse_cursor_stream
from skillcheck.checks import analyze_trace, run_deterministic_checks
from skillcheck.models import DeterministicCheckSpec, NormalizedEvent, RunResult
from skillcheck.redactor import build_redacted_thread, scrub_text


class TestClaudeParser:
    def test_clean_skill_on_and_init_leak_check(self) -> None:
        lines = [
            json.dumps({
                "type": "system",
                "subtype": "init",
                "model": "claude-haiku-5-5",
                "skills": ["deep-research", "code-review", "sc:tdd"],
                "plugins": [
                    {"name": "sc", "source": "sc@inline"},
                    {"name": "cc-plugin-privacy", "source": "cc-plugin-privacy@builtin"},
                ],
                "mcp_servers": [],
            }),
            json.dumps({
                "type": "assistant",
                "message": {
                    "usage": {"input_tokens": 2, "cache_read_input_tokens": 12000, "cache_creation_input_tokens": 500},
                    "content": [{"type": "tool_use", "id": "tu1", "name": "Skill", "input": {"skill": "sc:tdd"}}],
                },
            }),
            json.dumps({
                "type": "result",
                "subtype": "success",
                "duration_ms": 4200,
                "num_turns": 2,
                "total_cost_usd": 0.0021,
                "permission_denials": [],
                "result": "Done",
                "usage": {
                    "input_tokens": 4,
                    "output_tokens": 50,
                    "cache_read_input_tokens": 12000,
                    "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 500},
                },
            }),
        ]
        parsed = parse_claude_stream(lines, artifact_name="tdd", condition="skill_on")
        assert parsed["leakage_error"] is False
        assert parsed["trigger_class"] == "ours"
        assert parsed["triggered_skill_name"] == "sc:tdd"
        assert parsed["reported_cost_usd"] == 0.0021
        assert parsed["turn_1_input_tokens"] == 12502

    def test_detects_extra_plugin_and_mcp_leak_in_init(self) -> None:
        lines = [
            json.dumps({
                "type": "system",
                "subtype": "init",
                "model": "claude-haiku-5-5",
                "skills": ["deep-research", "other-review"],
                "plugins": [{"name": "extra-plugin", "source": "extra-plugin@user"}],
                "mcp_servers": [{"name": "scanner"}],
            }),
        ]
        parsed = parse_claude_stream(lines, artifact_name="tdd", condition="off")
        assert parsed["leakage_error"] is True
        assert "extra-plugin" in parsed["leakage_details"]
        assert "scanner" in parsed["leakage_details"]

    def test_classifies_builtin_skill_clash(self) -> None:
        assert classify_trigger(["sc:code-review"], "code-review", "claude") == ("ours", "sc:code-review")
        assert classify_trigger(["code-review"], "code-review", "claude") == ("builtin", "code-review")
        assert classify_trigger(["debug"], "diagnosing-bugs", "claude") == ("builtin", "debug")
        assert classify_trigger(["other-review"], "code-review", "cursor") == ("other", "other-review")
        assert classify_trigger([], "tdd", "antigravity") == ("none", None)


class TestAntigravityAndCursorParsers:
    def test_agy_parser_extracts_skill_load_and_thinking_tokens(self) -> None:
        lines = [
            json.dumps({"event": "init", "init": {"model": "gemini-4-hydrogen-low", "tools": ["read_file", "write_file", "run_command"]}}),
            json.dumps({"event": "step_update", "step_update": {"step_index": 1, "state": "DONE", "step_type": "agent_response", "usage": {"input_tokens": 10000, "cache_read_tokens": 0}}}),
            json.dumps({"event": "step_update", "step_update": {"step_index": 2, "state": "DONE", "step_type": "tool", "tool_name": "read_file", "tool_info": {"parameters": {"Path": "/tmp/ws/.agents/skills/tdd/SKILL.md"}, "output": "38 lines"}}}),
            json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "Done", "duration_seconds": 5.5, "num_turns": 2, "usage": {"input_tokens": 12000, "output_tokens": 200, "thinking_tokens": 150, "cache_read_tokens": 5000}}}),
        ]
        parsed = parse_antigravity_stream(lines, artifact_name="tdd", condition="skill_on")
        assert parsed["leakage_error"] is False
        assert parsed["trigger_class"] == "ours"
        assert parsed["thinking_tokens"] == 150
        assert parsed["turn_1_input_tokens"] == 10000

    def test_agy_parser_catches_external_mcp_leak(self) -> None:
        lines = [
            json.dumps({"event": "init", "init": {"model": "gemini-4-hydrogen-low", "tools": ["read_file", "migrated-settings_scanner_scan"]}}),
        ]
        parsed = parse_antigravity_stream(lines, artifact_name="tdd", condition="off")
        assert parsed["leakage_error"] is True
        assert "scanner" in parsed["leakage_details"].lower()

    def test_cursor_parser_extracts_readtoolcall_skill_and_usage(self) -> None:
        lines = [
            json.dumps({"type": "system", "subtype": "init", "model": "Claude Haiku 5.5 300K Low No Thinking"}),
            json.dumps({"type": "tool_call", "subtype": "completed", "tool_call": {"readToolCall": {"args": {"path": "/tmp/ws/.agents/skills/tdd/SKILL.md"}}}}),
            json.dumps({"type": "result", "subtype": "success", "duration_ms": 7106, "result": "OK", "usage": {"inputTokens": 10, "outputTokens": 135, "cacheReadTokens": 30000, "cacheWriteTokens": 5000}}),
        ]
        parsed = parse_cursor_stream(lines, artifact_name="tdd", condition="skill_on")
        assert parsed["trigger_class"] == "ours"
        assert parsed["tokens_out"] == 135
        assert parsed["cache_read_tokens"] == 30000


class TestRedactorAndTraceChecks:
    def test_redactor_scrubs_skills_rules_sc_prefix_and_self_mentions(self) -> None:
        res = RunResult(
            run_id="r1",
            cache_key="k1",
            harness="claude",
            requested_model="haiku",
            resolved_model="claude-haiku-5-5",
            artifact_name="tdd",
            artifact_kind="skill",
            condition="skill_on",
            mode="outcome",
            case_id="c1",
            repeat=0,
            output="Following the TDD skill and sc:tdd instructions in CLAUDE.md, I used claude-haiku-5-5 to pass tests.",
            events=[
                NormalizedEvent(seq=0, kind="skill_load", tool_name="Skill", skill_name="sc:tdd"),
                NormalizedEvent(seq=1, kind="tool_call", tool_name="Read", file_path="/tmp/skillcheck-claude-123/ws/.agents/skills/tdd/SKILL.md"),
                NormalizedEvent(seq=2, kind="tool_call", tool_name="Write", file_path="/tmp/skillcheck-claude-123/ws/test_calc.py"),
                NormalizedEvent(seq=3, kind="tool_call", tool_name="Bash", tool_input={"command": "pytest -q"}),
                NormalizedEvent(seq=4, kind="tool_result", tool_name="Bash", tool_exit_code=1, tool_output_preview="1 failed"),
                NormalizedEvent(seq=5, kind="tool_call", tool_name="Edit", file_path="/tmp/skillcheck-claude-123/ws/calc.py"),
                NormalizedEvent(seq=6, kind="tool_call", tool_name="Bash", tool_input={"command": "pytest -q"}),
                NormalizedEvent(seq=7, kind="tool_result", tool_name="Bash", tool_exit_code=0, tool_output_preview="1 passed"),
            ],
        )
        redacted = build_redacted_thread(res)
        for forbidden in ("SKILL.md", "CLAUDE.md", "sc:tdd", "claude-haiku", "Following the TDD skill"):
            assert forbidden not in redacted, f"Leaked token in redacted thread: {forbidden}"
        assert "Write file:** `test_calc.py`" in redacted
        assert "FAIL (exit 1)" in redacted
        assert "PASS (exit 0)" in redacted

        tr = analyze_trace(res, checker="tdd")
        assert tr.checker_id == "tdd"
        assert tr.test_before_impl is True
        assert tr.red_before_green is True
        assert tr.vertical_slice_cycles == 1
        assert tr.workflow_score == 0.9
        assert tr.tdd_compliance_score == 0.9

    def test_deterministic_checks_with_hidden_tests(self, tmp_path: Path) -> None:
        fix = tmp_path / "fix"
        fix.mkdir()
        (fix / "mathlib.py").write_text("def double(x):\n    raise NotImplementedError\n")
        hidden = tmp_path / "test_hidden.py"
        hidden.write_text(
            "from mathlib import double\n"
            "def test_pos(): assert double(3) == 6\n"
            "def test_zero(): assert double(0) == 0\n"
        )
        diff = (
            "diff --git a/mathlib.py b/mathlib.py\n"
            "--- a/mathlib.py\n+++ b/mathlib.py\n"
            "@@ -1,2 +1,2 @@\n def double(x):\n-    raise NotImplementedError\n+    return x * 2\n"
            "diff --git a/test_mathlib.py b/test_mathlib.py\n"
            "new file mode 100644\n"
            "--- /dev/null\n+++ b/test_mathlib.py\n"
            "@@ -0,0 +1,4 @@\n"
            "+from mathlib import double\n"
            "+def test_a(): assert double(2) == 4\n"
            "+def test_b(): assert double(-1) == -2\n"
            "+def test_c(): assert double(0) == 0\n"
        )
        res = RunResult(
            run_id="r2",
            cache_key="k2",
            harness="claude",
            requested_model="haiku",
            artifact_name="tdd",
            artifact_kind="skill",
            condition="skill_on",
            mode="outcome",
            case_id="c1",
            repeat=0,
            files_changed=["mathlib.py", "test_mathlib.py"],
            git_diff=diff,
        )
        score = run_deterministic_checks(
            res,
            fixture_dir=fix,
            check_spec=DeterministicCheckSpec(min_test_functions=3, hidden_eval_tests=str(hidden)),
        )
        assert score.agent_tests_pass is True
        assert score.new_test_functions == 3
        assert score.hidden_tests_pass is True
        assert score.hidden_pass_rate == 1.0
        assert score.composite_pass is True
