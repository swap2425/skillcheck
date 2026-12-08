"""Antigravity CLI (`agy -p`) adapter with a 5-file state-only temp HOME."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from skillcheck.adapters.base import (
    CliAdapter,
    classify_trigger,
    exit_code_from_pytest_tail,
    extract_skill_from_path,
    parse_json_from_text,
    path_in_dir,
    to_float,
    to_int,
)
from skillcheck.isolation import IsolatedWorkspace
from skillcheck.models import NormalizedEvent, RunConfig

_EXITED_WITH_RE = re.compile(r"exited with code (-?\d+)", re.IGNORECASE)

# External MCP prefixes that must NEVER appear in clean-room AGY init.tools
_FORBIDDEN_MCP_KEYWORDS = ("chrome-devtools", "migrated-settings")
_NO_STEP = -(10**9)


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def parse_antigravity_stream(
    raw_lines: list[str],
    *,
    artifact_name: str,
    condition: str,
    mounted_dir: Path | None = None,
    cwd: Path | None = None,
) -> dict[str, Any]:
    """Pure parser for Antigravity CLI stream-json NDJSON output (unit-testable)."""
    events: list[NormalizedEvent] = []
    triggered_skills: list[str] = []
    loaded_mcps: list[str] = []
    resolved_model = ""
    output_text = ""
    duration_s = 0.0
    num_turns = 0
    tokens_in = 0
    tokens_out = 0
    cache_read = 0
    thinking_tokens = 0
    turn_1_input: int | None = None
    leakage_reasons: list[str] = []
    seen_tool_steps: set[int] = set()
    saw_init = False
    has_result = False
    auto_step = 0

    seq = 0
    for line in raw_lines:
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue

        etype = ev.get("event")
        if etype == "init":
            saw_init = True
            init_obj = _dict(ev.get("init"))
            resolved_model = str(init_obj.get("model") or "")
            raw_tools = init_obj.get("tools")
            tools = [str(t) for t in raw_tools] if isinstance(raw_tools, list) else []
            for t in tools:
                tl = t.lower()
                if any(k in tl for k in _FORBIDDEN_MCP_KEYWORDS):
                    loaded_mcps.append(t)
            if loaded_mcps:
                leakage_reasons.append(f"Unexpected external MCP tools in AGY init: {loaded_mcps}")
            events.append(
                NormalizedEvent(
                    seq=seq,
                    kind="init",
                    text=f"model={resolved_model}",
                    usage={"tools_count": len(tools)},
                )
            )
            seq += 1

        elif etype == "step_update":
            su = _dict(ev.get("step_update"))
            stype = su.get("step_type")
            state = su.get("state")
            step_idx = to_int(su.get("step_index"), _NO_STEP)
            if step_idx == _NO_STEP:
                auto_step += 1
                step_idx = _NO_STEP - auto_step  # unique, so steps without an index are not deduped

            if stype == "agent_response" and state == "DONE":
                usage = _dict(su.get("usage"))
                if turn_1_input is None and usage:
                    t1 = to_int(usage.get("input_tokens")) + to_int(usage.get("cache_read_tokens"))
                    if t1 > 0:
                        turn_1_input = t1
                txt = str(su.get("text") or su.get("response") or "")
                if txt.strip():
                    events.append(
                        NormalizedEvent(seq=seq, kind="assistant_text", text=txt, usage=usage)
                    )
                    seq += 1

            elif stype == "tool" and state == "DONE" and step_idx not in seen_tool_steps:
                seen_tool_steps.add(step_idx)
                call_id = f"step-{step_idx}"
                tname = str(su.get("tool_name") or "")
                tinfo = _dict(su.get("tool_info"))
                params = _dict(tinfo.get("parameters"))
                out_preview = str(tinfo.get("output") or "")
                fpath = params.get("Path") or params.get("path") or params.get("file_path")

                skill_from_read = (
                    extract_skill_from_path(str(fpath))
                    if tname in ("read_file", "view_file") and fpath
                    else None
                )
                if skill_from_read and path_in_dir(str(fpath), mounted_dir, cwd):
                    triggered_skills.append(skill_from_read)
                    events.append(
                        NormalizedEvent(
                            seq=seq,
                            kind="skill_load",
                            call_id=call_id,
                            tool_name=tname,
                            tool_input=params,
                            file_path=str(fpath),
                            skill_name=skill_from_read,
                            tool_output_preview=out_preview[:400],
                        )
                    )
                    seq += 1
                else:
                    # Emit tool_call + tool_result pair so trace analyzer handles uniformly
                    events.append(
                        NormalizedEvent(
                            seq=seq,
                            kind="tool_call",
                            call_id=call_id,
                            tool_name=tname,
                            tool_input=params,
                            file_path=str(fpath) if fpath else None,
                        )
                    )
                    seq += 1
                    exit_code: int | None = None
                    if tname in ("run_command", "bash", "shell"):
                        m = _EXITED_WITH_RE.search(out_preview)
                        exit_code = int(m.group(1)) if m else exit_code_from_pytest_tail(out_preview)
                    events.append(
                        NormalizedEvent(
                            seq=seq,
                            kind="tool_result",
                            call_id=call_id,
                            tool_name=tname,
                            tool_output_preview=(
                                out_preview[-500:] if tname in ("run_command", "bash", "shell") else out_preview[:500]
                            ),
                            tool_exit_code=exit_code,
                        )
                    )
                    seq += 1

        elif etype == "result":
            has_result = True
            res_obj = _dict(ev.get("result"))
            output_text = str(res_obj.get("response") or "")
            duration_s = to_float(res_obj.get("duration_seconds"))
            num_turns = to_int(res_obj.get("num_turns"))
            usage = _dict(res_obj.get("usage"))
            tokens_in = to_int(usage.get("input_tokens"))
            tokens_out = to_int(usage.get("output_tokens"))
            thinking_tokens = to_int(usage.get("thinking_tokens"))
            cache_read = to_int(usage.get("cache_read_tokens"))
            events.append(
                NormalizedEvent(seq=seq, kind="result", text=output_text[:400], usage=usage)
            )
            seq += 1

    tclass, tname = classify_trigger(triggered_skills, artifact_name, "antigravity")
    if condition == "off" and tclass == "ours":
        leakage_reasons.append(f"Target skill '{tname}' triggered during OFF run")

    return {
        "resolved_model": resolved_model,
        "output": output_text,
        "latency_s": round(duration_s, 3),
        "num_turns": num_turns,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cache_read_tokens": cache_read,
        "cache_write_5m_tokens": 0,
        "cache_write_1h_tokens": 0,
        "thinking_tokens": thinking_tokens,
        "reported_cost_usd": None,
        "turn_1_input_tokens": turn_1_input,
        "events": events,
        "triggered_skills": triggered_skills,
        "trigger_class": tclass,
        "triggered_skill_name": tname,
        "loaded_mcps": loaded_mcps,
        "leakage_error": bool(leakage_reasons),
        "leakage_details": "; ".join(leakage_reasons),
        "recognised": saw_init or has_result,
        "has_result": has_result,
    }


class AntigravityAdapter(CliAdapter):
    name = "antigravity"
    binary = "agy"
    label = "AGY"
    thinking_included_in_output = False  # reported separately, so billed and counted on top

    def build_cmd(self, cfg: RunConfig, iso: IsolatedWorkspace) -> list[str]:
        return [
            "agy",
            "-p",
            cfg.prompt,
            "--output-format",
            "stream-json",
            "--model",
            cfg.target.model,
            "--effort",
            cfg.target.effort,
            "--dangerously-skip-permissions",
        ]

    def parse(self, raw_lines: list[str], cfg: RunConfig, iso: IsolatedWorkspace) -> dict[str, Any]:
        return parse_antigravity_stream(
            raw_lines,
            artifact_name=cfg.artifact.name,
            condition=cfg.condition,
            mounted_dir=iso.workspace / ".agents" / "skills",
            cwd=iso.workspace,
        )

    def judge_cmd(self, prompt: str, model: str, json_schema: dict[str, Any], empty_ws: Path) -> list[str]:
        return [
            "agy",
            "-p",
            prompt,
            "--output-format",
            "json",
            "--model",
            model,
            "--mode",
            "plan",
            "--disable-slash-commands",
            "--json-schema",
            json.dumps(json_schema),
        ]

    def judge_extract(self, stdout: str) -> dict[str, Any]:
        return parse_json_from_text(str(json.loads(stdout).get("response") or ""))
