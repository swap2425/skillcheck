"""Claude Code (`claude -p`) adapter with full init-event leak checking."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from skillcheck.adapters.base import (
    CliAdapter,
    classify_trigger,
    extract_skill_from_path,
    parse_json_from_text,
    path_in_dir,
    to_float,
    to_int,
)
from skillcheck.isolation import IsolatedWorkspace
from skillcheck.linter import CLAUDE_BUILTIN_SKILLS
from skillcheck.models import NormalizedEvent, RunConfig

CLAUDE_ALLOWED_TOOLS = [
    "Read",
    "Edit",
    "Write",
    "Glob",
    "Grep",
    "Skill",
    "TodoWrite",
    "Bash",
]

_EXIT_CODE_RE = re.compile(r"^\s*Exit code (\d+)")


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _blocks(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def parse_claude_stream(
    raw_lines: list[str],
    *,
    artifact_name: str,
    condition: str,
    mounted_dir: Path | None = None,
    cwd: Path | None = None,
) -> dict[str, Any]:
    """Pure parser for Claude Code stream-json NDJSON output (unit-testable).

    mounted_dir is the run's plugin dir: when given, a Read of some SKILL.md only counts as
    the skill firing if that file lives inside it.
    """
    events: list[NormalizedEvent] = []
    triggered_skills: list[str] = []
    available_skills: list[str] = []
    loaded_plugins: list[str] = []
    loaded_mcps: list[str] = []
    permission_denials: list[dict[str, Any]] = []
    resolved_model = ""
    output_text = ""
    duration_s = 0.0
    num_turns = 0
    tokens_in = 0
    tokens_out = 0
    cache_read = 0
    cache_w5m = 0
    cache_w1h = 0
    thinking_tokens = 0
    reported_cost: float | None = None
    turn_1_input: int | None = None
    leakage_reasons: list[str] = []
    saw_init = False
    has_result = False
    stream_error: str | None = None

    seq = 0
    pending_tool_names: dict[str, str] = {}
    skill_calls: dict[str, tuple[NormalizedEvent, str]] = {}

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

        etype = ev.get("type")
        sub = ev.get("subtype", "")

        if etype == "system" and sub == "init":
            saw_init = True
            resolved_model = str(ev.get("model") or "")
            raw_skills = ev.get("skills")
            available_skills = [str(s) for s in raw_skills] if isinstance(raw_skills, list) else []
            raw_plugins = ev.get("plugins")
            for p in raw_plugins if isinstance(raw_plugins, list) else []:
                if isinstance(p, dict):
                    src = str(p.get("source") or p.get("name") or "")
                    loaded_plugins.append(src)
                    # Leak check: only @builtin plugins and our inline sc plugin are permitted
                    if not src.endswith("@builtin") and p.get("name") != "sc":
                        leakage_reasons.append(f"Unexpected plugin loaded: {src}")
                else:
                    loaded_plugins.append(str(p))

            raw_mcps = ev.get("mcp_servers")
            for m in raw_mcps if isinstance(raw_mcps, list) else []:
                mname = m.get("name") if isinstance(m, dict) else str(m)
                loaded_mcps.append(str(mname))
            if loaded_mcps:
                leakage_reasons.append(f"Unexpected MCP servers loaded: {loaded_mcps}")

            # Check non-builtin skills in init.skills
            expected_sc = f"sc:{artifact_name}"
            for s in available_skills:
                if s in CLAUDE_BUILTIN_SKILLS:
                    continue
                if condition == "skill_on" and (s == expected_sc or s == artifact_name):
                    continue
                leakage_reasons.append(f"Unexpected skill in init.skills: {s}")
            if condition == "skill_on" and expected_sc not in available_skills and artifact_name not in available_skills:
                leakage_reasons.append(f"Expected skill '{expected_sc}' missing from init.skills")

            events.append(
                NormalizedEvent(
                    seq=seq,
                    kind="init",
                    text=f"model={resolved_model}",
                    usage={"skills_count": len(available_skills), "mcp_count": len(loaded_mcps)},
                )
            )
            seq += 1

        elif etype == "assistant":
            msg = _dict(ev.get("message"))
            usage = _dict(msg.get("usage"))
            if turn_1_input is None and usage:
                t1 = (
                    to_int(usage.get("input_tokens"))
                    + to_int(usage.get("cache_read_input_tokens"))
                    + to_int(usage.get("cache_creation_input_tokens"))
                )
                if t1 > 0:
                    turn_1_input = t1

            for block in _blocks(msg.get("content")):
                btype = block.get("type")
                if btype == "tool_use":
                    tname = str(block.get("name") or "")
                    tinput = _dict(block.get("input"))
                    tid = str(block.get("id") or "")
                    if tid:
                        pending_tool_names[tid] = tname

                    if tname == "Skill":
                        sname = str(tinput.get("skill") or "").strip()
                        if sname:
                            triggered_skills.append(sname)
                            skill_ev = NormalizedEvent(
                                seq=seq,
                                kind="skill_load",
                                call_id=tid or None,
                                tool_name="Skill",
                                tool_input=tinput,
                                skill_name=sname,
                            )
                            events.append(skill_ev)
                            if tid:
                                skill_calls[tid] = (skill_ev, sname)
                            seq += 1
                    else:
                        fpath = tinput.get("file_path") or tinput.get("path") or tinput.get("notebook_path")
                        skill_from_read = (
                            extract_skill_from_path(str(fpath))
                            if tname == "Read" and fpath
                            else None
                        )
                        if skill_from_read and path_in_dir(str(fpath), mounted_dir, cwd):
                            if mounted_dir is not None:
                                skill_from_read = f"sc:{skill_from_read}"
                            triggered_skills.append(skill_from_read)
                            events.append(
                                NormalizedEvent(
                                    seq=seq,
                                    kind="skill_load",
                                    call_id=tid or None,
                                    tool_name=tname,
                                    tool_input=tinput,
                                    file_path=str(fpath),
                                    skill_name=skill_from_read,
                                )
                            )
                        else:
                            events.append(
                                NormalizedEvent(
                                    seq=seq,
                                    kind="tool_call",
                                    call_id=tid or None,
                                    tool_name=tname,
                                    tool_input=tinput,
                                    file_path=str(fpath) if fpath else None,
                                )
                            )
                        seq += 1
                elif btype == "text":
                    txt = str(block.get("text") or "")
                    if txt.strip():
                        output_text = txt
                        events.append(
                            NormalizedEvent(
                                seq=seq,
                                kind="assistant_text",
                                text=txt,
                            )
                        )
                        seq += 1

        elif etype == "user":
            # Tool results arrive as user message content blocks with type=tool_result
            for block in _blocks(_dict(ev.get("message")).get("content")):
                if block.get("type") == "tool_result":
                    tid = str(block.get("tool_use_id") or "")
                    tname = pending_tool_names.get(tid, "")
                    is_err = bool(block.get("is_error", False))
                    raw_c = block.get("content", "")
                    if isinstance(raw_c, list):
                        preview = " ".join(
                            str(c.get("text", "")) for c in raw_c if isinstance(c, dict)
                        )
                    else:
                        preview = str(raw_c)
                    if is_err and tid in skill_calls:
                        # A failed Skill call did not load the skill.
                        skill_ev, sname = skill_calls[tid]
                        skill_ev.kind = "tool_call"
                        triggered_skills.remove(sname)
                    exit_code: int | None = None
                    if tname == "Bash":
                        # Claude flags non-zero exits with is_error; output text is not evidence.
                        m = _EXIT_CODE_RE.match(preview)
                        exit_code = int(m.group(1)) if m else (1 if is_err else 0)
                    elif is_err:
                        exit_code = 1
                    events.append(
                        NormalizedEvent(
                            seq=seq,
                            kind="tool_result",
                            call_id=tid or None,
                            tool_name=tname or None,
                            tool_output_preview=preview[-500:] if tname == "Bash" else preview[:500],
                            tool_exit_code=exit_code,
                        )
                    )
                    seq += 1

        elif etype == "result":
            has_result = True
            duration_s = to_float(ev.get("duration_ms")) / 1000.0
            num_turns = to_int(ev.get("num_turns"))
            if ev.get("result"):
                output_text = str(ev.get("result"))
            if ev.get("total_cost_usd") is not None:
                reported_cost = to_float(ev["total_cost_usd"])
            denials = ev.get("permission_denials")
            permission_denials = [d for d in denials if isinstance(d, dict)] if isinstance(denials, list) else []
            if ev.get("is_error") or str(sub).startswith("error"):
                stream_error = f"{sub or 'error'}: {str(ev.get('result') or '')[:200]}".strip()

            usage = _dict(ev.get("usage"))
            tokens_in = to_int(usage.get("input_tokens"))
            tokens_out = to_int(usage.get("output_tokens"))
            cache_read = to_int(usage.get("cache_read_input_tokens"))
            cc = _dict(usage.get("cache_creation"))
            cache_w5m = to_int(cc.get("ephemeral_5m_input_tokens"))
            cache_w1h = to_int(cc.get("ephemeral_1h_input_tokens"))
            if cache_w5m == 0 and cache_w1h == 0:
                # Fallback if nested cache_creation breakdown absent
                cache_w1h = to_int(usage.get("cache_creation_input_tokens"))
            thinking_tokens = to_int(_dict(usage.get("output_tokens_details")).get("thinking_tokens"))

            model_usage = _dict(ev.get("modelUsage"))
            if not resolved_model and model_usage:
                resolved_model = next(iter(model_usage.keys()))

            events.append(
                NormalizedEvent(
                    seq=seq,
                    kind="result",
                    text=output_text[:400],
                    usage=usage,
                )
            )
            seq += 1

    tclass, tname = classify_trigger(triggered_skills, artifact_name, "claude")
    # Only our own skill counts: a builtin that shares the target's name is not a leak.
    if condition == "off" and tclass == "ours":
        leakage_reasons.append(f"Target skill '{tname}' triggered during OFF run")
    if not saw_init:
        leakage_reasons.append("isolation unverified: no init event in stream")

    return {
        "resolved_model": resolved_model,
        "output": output_text,
        "latency_s": round(duration_s, 3),
        "num_turns": num_turns,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cache_read_tokens": cache_read,
        "cache_write_5m_tokens": cache_w5m,
        "cache_write_1h_tokens": cache_w1h,
        "thinking_tokens": thinking_tokens,
        "reported_cost_usd": reported_cost,
        "turn_1_input_tokens": turn_1_input,
        "events": events,
        "triggered_skills": triggered_skills,
        "trigger_class": tclass,
        "triggered_skill_name": tname,
        "available_skills": available_skills,
        "loaded_plugins": loaded_plugins,
        "loaded_mcps": loaded_mcps,
        "permission_denials": permission_denials,
        "leakage_error": bool(leakage_reasons),
        "leakage_details": "; ".join(leakage_reasons),
        "recognised": saw_init or has_result,
        "has_result": has_result,
        "stream_error": stream_error,
    }


class ClaudeAdapter(CliAdapter):
    name = "claude"
    binary = "claude"
    label = "Claude"
    thinking_included_in_output = True  # result.usage.output_tokens already includes thinking
    verifies_isolation = True

    def build_cmd(self, cfg: RunConfig, iso: IsolatedWorkspace) -> list[str]:
        cmd = [
            "claude",
            "-p",
            cfg.prompt,
            "--output-format",
            "stream-json",
            "--verbose",
            "--model",
            cfg.target.model,
            "--effort",
            cfg.target.effort,
            "--setting-sources",
            "project",
            "--strict-mcp-config",
            "--plugin-dir",
            str(iso.plugin_dir),
            "--no-session-persistence",
            "--allowedTools",
            *CLAUDE_ALLOWED_TOOLS,
        ]
        if cfg.max_budget_usd is not None:
            cmd.extend(["--max-budget-usd", str(cfg.max_budget_usd)])
        return cmd

    def parse(self, raw_lines: list[str], cfg: RunConfig, iso: IsolatedWorkspace) -> dict[str, Any]:
        return parse_claude_stream(
            raw_lines,
            artifact_name=cfg.artifact.name,
            condition=cfg.condition,
            mounted_dir=iso.plugin_dir,
            cwd=iso.workspace,
        )

    def judge_cmd(self, prompt: str, model: str, json_schema: dict[str, Any], empty_ws: Path) -> list[str]:
        return [
            "claude",
            "-p",
            prompt,
            "--output-format",
            "json",
            "--model",
            model,
            "--tools",
            "",
            "--json-schema",
            json.dumps(json_schema),
            "--setting-sources",
            "project",
            "--strict-mcp-config",
            "--no-session-persistence",
        ]

    def judge_extract(self, stdout: str) -> dict[str, Any]:
        envelope = json.loads(stdout)
        if isinstance(envelope.get("structured_output"), dict):
            return envelope["structured_output"]
        return parse_json_from_text(str(envelope.get("result") or stdout))
