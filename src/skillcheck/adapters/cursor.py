"""Cursor / Grok Build (`agent -p`) adapter.

Honest isolation labeling:
- Uses clean temp HOME if CURSOR_API_KEY is set.
- Under subscription login, runs under the real HOME with isolation_mode='real_user_setup'
  (the user's own skills, hooks and MCP servers load) so it is never conflated with
  clean-room Claude Code vs. Antigravity comparisons.
"""

from __future__ import annotations

import json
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

_WRITE_KEYS = ("writeToolCall", "editToolCall", "editFileToolCall", "createFileToolCall")
_SHELL_KEYS = ("shellToolCall", "bashToolCall", "runTerminalCommandToolCall")


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def parse_cursor_stream(
    raw_lines: list[str],
    *,
    artifact_name: str,
    condition: str,
    mounted_dir: Path | None = None,
    cwd: Path | None = None,
) -> dict[str, Any]:
    """Pure parser for Cursor CLI stream-json NDJSON output (unit-testable)."""
    events: list[NormalizedEvent] = []
    triggered_skills: list[str] = []
    resolved_model = ""
    output_text = ""
    duration_s = 0.0
    num_turns = 0
    tokens_in = 0
    tokens_out = 0
    cache_read = 0
    cache_write = 0
    thinking_tokens = 0
    turn_1_input: int | None = None
    leakage_reasons: list[str] = []
    saw_init = False
    has_result = False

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

        etype = ev.get("type")
        sub = ev.get("subtype", "")
        call_id = str(ev.get("call_id") or "") or None

        if etype == "system" and sub == "init":
            saw_init = True
            resolved_model = str(ev.get("model") or "")
            events.append(
                NormalizedEvent(seq=seq, kind="init", text=f"model={resolved_model}")
            )
            seq += 1

        elif etype == "tool_call" and sub == "completed":
            tc = _dict(ev.get("tool_call"))
            # Cursor wraps tool calls under keys like readToolCall, writeToolCall, editToolCall, shellToolCall
            if "readToolCall" in tc:
                args = _dict(_dict(tc["readToolCall"]).get("args"))
                fpath = str(args.get("path") or "")
                skill_hit = extract_skill_from_path(fpath)
                if skill_hit and path_in_dir(fpath, mounted_dir, cwd):
                    triggered_skills.append(skill_hit)
                    events.append(
                        NormalizedEvent(
                            seq=seq,
                            kind="skill_load",
                            call_id=call_id,
                            tool_name="readToolCall",
                            tool_input=args,
                            file_path=fpath,
                            skill_name=skill_hit,
                        )
                    )
                else:
                    events.append(
                        NormalizedEvent(
                            seq=seq,
                            kind="tool_call",
                            call_id=call_id,
                            tool_name="read_file",
                            tool_input=args,
                            file_path=fpath or None,
                        )
                    )
                seq += 1
            elif any(k in tc for k in _WRITE_KEYS):
                key = next(k for k in _WRITE_KEYS if k in tc)
                args = _dict(_dict(tc[key]).get("args"))
                fpath = str(args.get("path") or args.get("file_path") or "")
                events.append(
                    NormalizedEvent(
                        seq=seq,
                        kind="tool_call",
                        call_id=call_id,
                        tool_name="write_file" if "write" in key.lower() or "create" in key.lower() else "edit_file",
                        tool_input=args,
                        file_path=fpath or None,
                    )
                )
                seq += 1
            elif any(k in tc for k in _SHELL_KEYS):
                key = next(k for k in _SHELL_KEYS if k in tc)
                obj = _dict(tc[key])
                args = _dict(obj.get("args"))
                res = _dict(obj.get("result"))
                succ = _dict(res.get("success") or res.get("error"))
                out_str = str(succ.get("stdout") or succ.get("output") or succ.get("stderr") or "")
                exit_code: int | None
                if succ.get("exitCode") is not None:
                    exit_code = to_int(succ["exitCode"], 1)
                elif "error" in res:
                    exit_code = 1
                else:
                    exit_code = exit_code_from_pytest_tail(out_str)
                events.append(
                    NormalizedEvent(
                        seq=seq,
                        kind="tool_call",
                        call_id=call_id,
                        tool_name="Bash",
                        tool_input=args,
                    )
                )
                seq += 1
                events.append(
                    NormalizedEvent(
                        seq=seq,
                        kind="tool_result",
                        call_id=call_id,
                        tool_name="Bash",
                        tool_output_preview=out_str[-500:],
                        tool_exit_code=exit_code,
                    )
                )
                seq += 1
            else:
                # Generic tool_call fallback
                key = next(iter(tc.keys()), "tool")
                events.append(
                    NormalizedEvent(
                        seq=seq,
                        kind="tool_call",
                        call_id=call_id,
                        tool_name=str(key),
                        tool_input=_dict(tc.get(key)),
                    )
                )
                seq += 1

        elif etype == "assistant":
            num_turns += 1
            msg = _dict(ev.get("message"))
            content = msg.get("content")
            if isinstance(content, str):
                txt = content
            else:
                txt = "".join(
                    str(c.get("text") or "")
                    for c in (content if isinstance(content, list) else [])
                    if isinstance(c, dict) and c.get("type") == "text"
                )
            # Only a genuine per-message usage counts as turn-1 input; result totals are cumulative.
            usage = _dict(msg.get("usage"))
            if turn_1_input is None and usage:
                t1 = (
                    to_int(usage.get("inputTokens", usage.get("input_tokens")))
                    + to_int(usage.get("cacheReadTokens", usage.get("cache_read_input_tokens")))
                    + to_int(usage.get("cacheWriteTokens", usage.get("cache_creation_input_tokens")))
                )
                turn_1_input = t1 or None
            if txt.strip():
                output_text = txt
                events.append(NormalizedEvent(seq=seq, kind="assistant_text", text=txt))
                seq += 1

        elif etype == "result":
            has_result = True
            duration_s = to_float(ev.get("duration_ms")) / 1000.0
            if ev.get("result"):
                output_text = str(ev.get("result"))
            usage = _dict(ev.get("usage"))
            tokens_in = to_int(usage.get("inputTokens"))
            tokens_out = to_int(usage.get("outputTokens"))
            cache_read = to_int(usage.get("cacheReadTokens"))
            cache_write = to_int(usage.get("cacheWriteTokens"))
            thinking_tokens = to_int(usage.get("thinkingTokens"))
            events.append(
                NormalizedEvent(seq=seq, kind="result", text=output_text[:400], usage=usage)
            )
            seq += 1

    tclass, tname = classify_trigger(triggered_skills, artifact_name, "cursor")
    if condition == "off" and tclass == "ours":
        leakage_reasons.append(f"Target skill '{tname}' triggered during OFF run")

    return {
        "resolved_model": resolved_model,
        "output": output_text,
        "latency_s": round(duration_s, 3),
        "num_turns": max(1, num_turns),
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cache_read_tokens": cache_read,
        "cache_write_5m_tokens": cache_write,
        "cache_write_1h_tokens": 0,
        "thinking_tokens": thinking_tokens,
        "reported_cost_usd": None,
        "turn_1_input_tokens": turn_1_input,
        "events": events,
        "triggered_skills": triggered_skills,
        "trigger_class": tclass,
        "triggered_skill_name": tname,
        "leakage_error": bool(leakage_reasons),
        "leakage_details": "; ".join(leakage_reasons),
        "recognised": saw_init or has_result,
        "has_result": has_result,
    }


class CursorAdapter(CliAdapter):
    name = "cursor"
    binary = "agent"
    label = "Cursor"
    thinking_included_in_output = False  # reported separately, so billed and counted on top

    def build_cmd(self, cfg: RunConfig, iso: IsolatedWorkspace) -> list[str]:
        return [
            "agent",
            "-p",
            "--trust",
            "--force",
            "--output-format",
            "stream-json",
            "--model",
            cfg.target.model,
            "--workspace",
            str(iso.workspace),
            cfg.prompt,
        ]

    def parse(self, raw_lines: list[str], cfg: RunConfig, iso: IsolatedWorkspace) -> dict[str, Any]:
        return parse_cursor_stream(
            raw_lines,
            artifact_name=cfg.artifact.name,
            condition=cfg.condition,
            mounted_dir=iso.workspace / ".agents" / "skills",
            cwd=iso.workspace,
        )

    def price_model(self, cfg: RunConfig, parsed: dict[str, Any]) -> str:
        # Cursor's init.model is display text, so price by the requested model.
        return cfg.target.model

    def judge_cmd(self, prompt: str, model: str, json_schema: dict[str, Any], empty_ws: Path) -> list[str]:
        schema_prompt = (
            f"{prompt}\n\nRespond ONLY with a valid JSON object matching this schema:\n"
            f"{json.dumps(json_schema)}"
        )
        return [
            "agent",
            "-p",
            "--mode",
            "ask",
            "--trust",
            "--output-format",
            "json",
            "--model",
            model,
            "--workspace",
            str(empty_ws),
            schema_prompt,
        ]

    def judge_extract(self, stdout: str) -> dict[str, Any]:
        envelope = json.loads(stdout)
        return parse_json_from_text(str(envelope.get("result") or stdout))
