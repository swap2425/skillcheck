"""Parser hardening, trigger detection and exit-code evidence for the three harness parsers."""

from __future__ import annotations

import json
from pathlib import Path

from skillcheck.adapters.antigravity import parse_antigravity_stream
from skillcheck.adapters.claude import parse_claude_stream
from skillcheck.adapters.cursor import parse_cursor_stream

INIT = {"type": "system", "subtype": "init", "model": "m", "skills": [], "plugins": [], "mcp_servers": []}


def claude(*events, artifact="tdd", condition="off", **kw):
    lines = [json.dumps(e) for e in (INIT, *events)]
    return parse_claude_stream(lines, artifact_name=artifact, condition=condition, **kw)


def tool_use(tid, name, **inp):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}}


def tool_result(tid, content, is_error=False):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": content, "is_error": is_error}]}}


def test_claude_garbage_shapes_do_not_raise():
    parsed = claude(
        {"type": "assistant", "message": {"usage": {"input_tokens": "x"}, "content": "plain string"}},
        {"type": "assistant", "message": {"content": ["str", None, 3, {"type": "text", "text": "hi"}]}},
        {"type": "user", "message": {"content": "str"}},
        {"type": "user", "message": {"content": [None, {"type": "tool_result", "tool_use_id": None, "content": None}]}},
        {"type": "result", "duration_ms": "n/a", "num_turns": None, "total_cost_usd": "abc",
         "usage": {"input_tokens": "12", "output_tokens": None, "cache_creation": "bad"}, "permission_denials": "x"},
    )
    assert parsed["tokens_in"] == 12 and parsed["tokens_out"] == 0
    assert parsed["output"] == "hi" or parsed["output"] == "plain string"


def test_agy_missing_or_bad_step_index_is_not_deduped():
    def step(idx, name):
        su = {"state": "DONE", "step_type": "tool", "tool_name": name, "tool_info": {"parameters": {}, "output": ""}}
        if idx is not ...:
            su["step_index"] = idx
        return json.dumps({"event": "step_update", "step_update": su})

    lines = [step(..., "a"), step(None, "b"), step("zz", "c"), step(..., "a"), step(5, "d"), step(5, "d")]
    parsed = parse_antigravity_stream(lines, artifact_name="tdd", condition="off")
    calls = [e for e in parsed["events"] if e.kind == "tool_call"]
    assert [e.tool_name for e in calls] == ["a", "b", "c", "a", "d"]
    assert len({e.call_id for e in calls}) == 5


def test_cursor_null_args_do_not_raise():
    lines = [json.dumps({"type": "tool_call", "subtype": "completed", "tool_call": {"shellToolCall": {"args": None, "result": None}}}),
             json.dumps({"type": "assistant", "message": {"content": "text"}}),
             json.dumps({"type": "result", "usage": {"inputTokens": "5"}, "duration_ms": None})]
    parsed = parse_cursor_stream(lines, artifact_name="tdd", condition="off")
    assert parsed["tokens_in"] == 5


def test_off_leak_ignores_builtin_with_same_name_as_target():
    skill = lambda name: {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "1", "name": "Skill", "input": {"skill": name}}]}}
    assert claude(skill("code-review"), artifact="code-review")["leakage_error"] is False
    leaked = claude(skill("sc:code-review"), artifact="code-review")
    assert leaked["leakage_error"] and "OFF run" in leaked["leakage_details"]
    assert claude(skill("sc:tdd"), artifact="tdd")["leakage_error"]


def test_claude_bash_trusts_is_error_not_output_words():
    parsed = claude(
        tool_use("a", "Bash", command="echo"), tool_result("a", "test_failed_login ... FAILED ERROR in name"),
        tool_use("b", "Bash", command="pytest"), tool_result("b", "Exit code 2\n1 failed", is_error=True),
        tool_use("c", "Bash", command="false"), tool_result("c", "boom", is_error=True),
    )
    codes = [e.tool_exit_code for e in parsed["events"] if e.kind == "tool_result"]
    assert codes == [0, 2, 1]


def test_bash_preview_keeps_tail_and_events_carry_call_id():
    parsed = claude(tool_use("a", "Bash", command="pytest"), tool_result("a", "x" * 900 + "\n3 passed in 0.1s"))
    call, result = [e for e in parsed["events"] if e.kind in ("tool_call", "tool_result")]
    assert call.call_id == result.call_id == "a"
    assert result.tool_output_preview.endswith("3 passed in 0.1s") and len(result.tool_output_preview) == 500


def test_agy_exit_code_only_from_real_evidence():
    def run_cmd(out, i):
        return json.dumps({"event": "step_update", "step_update": {"step_index": i, "state": "DONE", "step_type": "tool",
                           "tool_name": "run_command", "tool_info": {"parameters": {}, "output": out}}})

    lines = [run_cmd("handled the error and failed softly", 1), run_cmd("== 3 failed, 1 passed in 0.2s ==", 2),
             run_cmd("== 4 passed in 0.2s ==", 3), run_cmd("Command exited with code 7.", 4)]
    parsed = parse_antigravity_stream(lines, artifact_name="tdd", condition="off")
    assert [e.tool_exit_code for e in parsed["events"] if e.kind == "tool_result"] == [None, 1, 0, 7]


def test_cursor_exit_code_unknown_is_not_guessed_and_turn1_not_cumulative():
    sh = lambda out: json.dumps({"type": "tool_call", "subtype": "completed", "call_id": "c1",
                                 "tool_call": {"shellToolCall": {"args": {}, "result": {"success": {"stdout": out}}}}})
    lines = [sh("nothing to see"), json.dumps({"type": "result", "usage": {"inputTokens": 10, "cacheReadTokens": 90}})]
    parsed = parse_cursor_stream(lines, artifact_name="tdd", condition="off")
    assert parsed["turn_1_input_tokens"] is None
    assert [e.tool_exit_code for e in parsed["events"] if e.kind == "tool_result"] == [None]
    assert {e.call_id for e in parsed["events"] if e.kind in ("tool_call", "tool_result")} == {"c1"}


def test_cursor_real_first_turn_usage_is_used():
    lines = [json.dumps({"type": "assistant", "message": {"content": "x", "usage": {"inputTokens": 7, "cacheReadTokens": 3}}})]
    assert parse_cursor_stream(lines, artifact_name="tdd", condition="off")["turn_1_input_tokens"] == 10


def test_skill_md_read_counts_only_inside_mounted_dir(tmp_path):
    mounted = tmp_path / "plugin"
    inside = mounted / "skills" / "tdd" / "SKILL.md"
    inside.parent.mkdir(parents=True)
    outside = tmp_path / "elsewhere" / "tdd" / "SKILL.md"
    out = claude(tool_use("1", "Read", file_path=str(outside)), condition="skill_on", mounted_dir=mounted)
    assert out["triggered_skills"] == [] and out["trigger_class"] == "none"
    ins = claude(tool_use("1", "Read", file_path=str(inside)), condition="skill_on", mounted_dir=mounted)
    assert ins["triggered_skills"] == ["sc:tdd"] and ins["trigger_class"] == "ours"


def test_read_of_mounted_skill_maps_to_sc_namespace_on_builtin_collision(tmp_path):
    mounted = tmp_path / "plugin"
    p = mounted / "skills" / "code-review" / "SKILL.md"
    p.parent.mkdir(parents=True)
    parsed = claude(tool_use("1", "Read", file_path=str(p)), artifact="code-review", condition="skill_on", mounted_dir=mounted)
    assert (parsed["trigger_class"], parsed["triggered_skill_name"]) == ("ours", "sc:code-review")


def test_agy_and_cursor_skill_read_outside_mount_ignored(tmp_path):
    mounted = tmp_path / "ws" / ".agents" / "skills"
    other = tmp_path / "other" / "tdd" / "SKILL.md"
    agy = json.dumps({"event": "step_update", "step_update": {"step_index": 1, "state": "DONE", "step_type": "tool",
                      "tool_name": "read_file", "tool_info": {"parameters": {"Path": str(other)}, "output": ""}}})
    assert parse_antigravity_stream([agy], artifact_name="tdd", condition="skill_on", mounted_dir=mounted)["triggered_skills"] == []
    cur = json.dumps({"type": "tool_call", "subtype": "completed", "tool_call": {"readToolCall": {"args": {"path": str(other)}}}})
    assert parse_cursor_stream([cur], artifact_name="tdd", condition="skill_on", mounted_dir=mounted)["triggered_skills"] == []


def test_failed_skill_call_is_not_counted():
    skill = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "s1", "name": "Skill", "input": {"skill": "sc:tdd"}}]}}
    parsed = claude(skill, tool_result("s1", "Unknown skill", is_error=True), artifact="tdd", condition="skill_on")
    assert parsed["triggered_skills"] == [] and parsed["trigger_class"] == "none"
    assert not any(e.kind == "skill_load" for e in parsed["events"])
    ok = claude(skill, tool_result("s1", "Launching skill"), artifact="tdd", condition="skill_on")
    assert ok["trigger_class"] == "ours"


def test_result_error_subtype_reported_by_parser():
    parsed = claude({"type": "result", "subtype": "error_max_turns", "usage": {}})
    assert parsed["stream_error"].startswith("error_max_turns")
