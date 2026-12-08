"""Shared CLI plumbing for harness adapters: process runner, parsing helpers, run skeleton."""

from __future__ import annotations

import functools
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import Any, ClassVar, Protocol

from skillcheck.isolation import (
    IsolatedWorkspace,
    build_base_env,
    capture_workspace_diff,
    prepare_empty_judge_dir,
    prepare_workspace,
)
from skillcheck.linter import ALL_BUILTIN_SKILLS
from skillcheck.models import RunConfig, RunResult, TriggerClass
from skillcheck.pricing import PricingTable

VERSION_TIMEOUT_S = 10

_SKILL_MD_PATH_RE = re.compile(r"(?:^|[/\\])([^/\\]+)[/\\]SKILL\.md$", re.IGNORECASE)


class HarnessAdapter(Protocol):
    name: str

    def get_version(self) -> str: ...

    def run(
        self,
        cfg: RunConfig,
        *,
        cache_key: str,
        run_id: str,
    ) -> tuple[RunResult, list[str]]:
        """Execute a single isolated run; return (RunResult, raw_stream_json_lines)."""
        ...

    def run_toolless_judge(
        self,
        *,
        prompt: str,
        model: str,
        json_schema: dict[str, Any],
        timeout_s: int = 90,
    ) -> dict[str, Any]:
        """Run a single tool-less judge prompt in an empty dir and return parsed JSON."""
        ...


def extract_skill_from_path(path_str: str | None) -> str | None:
    """Return skill folder name if path_str points to a SKILL.md file, else None."""
    if not path_str:
        return None
    m = _SKILL_MD_PATH_RE.search(path_str.strip())
    if not m:
        return None
    return m.group(1)


def strip_plugin_prefix(skill_name: str) -> str:
    """Strip Claude plugin namespace prefix (e.g. 'sc:tdd' -> 'tdd')."""
    if ":" in skill_name:
        return skill_name.split(":", 1)[1]
    return skill_name


def classify_trigger(
    triggered_skills: list[str],
    target_skill: str,
    harness: str,
) -> tuple[TriggerClass, str | None]:
    """Classify which kind of skill fired: 'ours' / 'builtin' / 'other' / 'none'.

    On Claude Code, our mounted skill is always namespaced `sc:<name>`. If `<name>`
    collides with a Claude built-in (e.g. `code-review`), bare `code-review` is
    classified as `builtin` while `sc:code-review` is classified as `ours`.
    """
    if not triggered_skills:
        return ("none", None)

    target_norm = target_skill.lower().strip()
    builtins = ALL_BUILTIN_SKILLS.get(harness, frozenset())
    collides_with_claude_builtin = (harness == "claude") and (target_norm in builtins)

    # Prefer 'ours' if our target skill fired anywhere in the run
    for raw in triggered_skills:
        raw_low = raw.lower().strip()
        if collides_with_claude_builtin:
            if raw_low == f"sc:{target_norm}":
                return ("ours", raw)
        else:
            clean = strip_plugin_prefix(raw_low)
            if clean == target_norm:
                return ("ours", raw)

    # Otherwise classify the first triggered skill as builtin vs other
    first = triggered_skills[0]
    first_clean = strip_plugin_prefix(first).lower().strip()
    if first_clean in builtins:
        return ("builtin", first)
    return ("other", first)


def run_cli(
    cmd: list[str],
    *,
    cwd: Path | None,
    env: dict[str, str],
    timeout_s: float,
    stdin: int | None = subprocess.DEVNULL,
) -> tuple[int, str, str, bool]:
    """Run cmd in its own process group; on timeout SIGKILL the whole group.

    Returns (returncode, stdout, stderr, timed_out). Output gathered before the kill is kept.
    """
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdin=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        start_new_session=True,
    )
    timed_out = False
    try:
        out, err = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_group(proc.pid)
        out, err = proc.communicate()
    _kill_group(proc.pid)  # reap stragglers a finished CLI left behind
    return (124 if timed_out else proc.returncode), out or "", err or "", timed_out


def _kill_group(pgid: int) -> None:
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def to_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return default


def to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


_PYTEST_FAIL_RE = re.compile(r"\b\d+ (?:failed|errors?)\b")
_PYTEST_PASS_RE = re.compile(r"\b\d+ passed\b")


def exit_code_from_pytest_tail(output: str) -> int | None:
    """Last-resort exit code from pytest's summary line (only its tail is trusted)."""
    tail = output[-500:]
    if _PYTEST_FAIL_RE.search(tail):
        return 1
    return 0 if _PYTEST_PASS_RE.search(tail) else None


def path_in_dir(path: str, root: Path | None, cwd: Path | None) -> bool:
    """True if path (relative paths resolved against cwd) lies inside root; no root = no limit."""
    if root is None:
        return True
    p = Path(path)
    if not p.is_absolute() and cwd is not None:
        p = cwd / p
    try:
        return p.resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


_VERSIONS: dict[str, str] = {}


@functools.lru_cache(maxsize=None)
def _default_pricing() -> PricingTable:
    return PricingTable.load()


class CliAdapter:
    """Run skeleton shared by every harness; subclasses supply the per-CLI hooks."""

    name: ClassVar[str]
    binary: ClassVar[str]
    label: ClassVar[str]
    thinking_included_in_output: ClassVar[bool] = False
    verifies_isolation: ClassVar[bool] = False

    def __init__(self, pricing: PricingTable | None = None) -> None:
        self._pricing = pricing

    @property
    def pricing(self) -> PricingTable:
        return self._pricing if self._pricing is not None else _default_pricing()

    @pricing.setter
    def pricing(self, value: PricingTable) -> None:
        self._pricing = value

    # ---- hooks -------------------------------------------------------------------------
    def build_cmd(self, cfg: RunConfig, iso: IsolatedWorkspace) -> list[str]:
        raise NotImplementedError

    def env(self, iso: IsolatedWorkspace) -> dict[str, str]:
        return build_base_env(extra_home=iso.fake_home)

    def parse(self, raw_lines: list[str], cfg: RunConfig, iso: IsolatedWorkspace) -> dict[str, Any]:
        raise NotImplementedError

    def price_model(self, cfg: RunConfig, parsed: dict[str, Any]) -> str:
        return parsed.get("resolved_model") or cfg.target.model

    def judge_cmd(self, prompt: str, model: str, json_schema: dict[str, Any], empty_ws: Path) -> list[str]:
        raise NotImplementedError

    def judge_extract(self, stdout: str) -> dict[str, Any]:
        raise NotImplementedError

    # ---- shared behaviour ----------------------------------------------------------------
    def get_version(self) -> str:
        if self.name not in _VERSIONS:
            version = "unknown"
            try:
                rc, out, _, timed_out = run_cli(
                    [self.binary, "--version"],
                    cwd=None,
                    env=build_base_env(),
                    timeout_s=VERSION_TIMEOUT_S,
                )
                lines = out.strip().splitlines()
                if not timed_out and lines:
                    version = lines[0]
            except Exception:
                pass
            _VERSIONS[self.name] = version
        return _VERSIONS[self.name]

    def run(
        self,
        cfg: RunConfig,
        *,
        cache_key: str,
        run_id: str,
    ) -> tuple[RunResult, list[str]]:
        version = self.get_version()  # before the paid run so a slow --version cannot lose it
        iso = prepare_workspace(
            harness=self.name,
            artifact=cfg.artifact,
            condition=cfg.condition,
            fixture_dir=Path(cfg.fixture_dir) if cfg.fixture_dir else None,
        )
        try:
            t0 = time.monotonic()
            exit_code, stdout, stderr, timed_out = run_cli(
                self.build_cmd(cfg, iso),
                cwd=iso.workspace,
                env=self.env(iso),
                timeout_s=cfg.timeout_s,
            )
            raw_lines = [ln for ln in stdout.splitlines() if ln.strip()]
            error: str | None = None
            if timed_out:
                error = f"Timed out after {cfg.timeout_s}s (partial: tokens/cost unavailable)"
            elif exit_code != 0 and stderr.strip():
                error = stderr.strip()[-500:]

            parse_failed = False
            try:
                parsed = self.parse(raw_lines, cfg, iso)
            except Exception as exc:  # never lose a paid run to a parser bug
                parsed, parse_failed = {}, True
                error = f"parse failed: {exc}"

            leak = bool(parsed.get("leakage_error"))
            leak_details = str(parsed.get("leakage_details") or "")
            if parse_failed and self.verifies_isolation:
                leak, leak_details = True, "isolation unverified: parse failed"
            if not timed_out and not parse_failed and (
                (raw_lines and not parsed.get("recognised"))
                or (exit_code != 0 and not parsed.get("has_result"))
            ):
                error = "unrecognised stream" if error is None else f"unrecognised stream: {error}"
            if parsed.get("stream_error") and error is None:
                error = str(parsed["stream_error"])

            changed_files, git_diff, test_code = capture_workspace_diff(
                iso.workspace, base_sha=iso.base_sha or None
            )
            wall_s = round(time.monotonic() - t0, 3)

            model_for_price = self.price_model(cfg, parsed)
            est_cost = self.pricing.estimate_cost_usd(
                model_for_price,
                tokens_in=parsed.get("tokens_in", 0),
                tokens_out=parsed.get("tokens_out", 0),
                thinking_tokens=parsed.get("thinking_tokens", 0),
                cache_read_tokens=parsed.get("cache_read_tokens", 0),
                cache_write_5m_tokens=parsed.get("cache_write_5m_tokens", 0),
                cache_write_1h_tokens=parsed.get("cache_write_1h_tokens", 0),
                thinking_included_in_output=self.thinking_included_in_output,
            )
            reported = parsed.get("reported_cost_usd")
            fields = {k: v for k, v in parsed.items() if k in RunResult.model_fields}
            fields.update(
                run_id=run_id,
                cache_key=cache_key,
                harness=self.name,
                harness_version=version,
                isolation_mode=iso.isolation_mode,
                isolation_note=iso.isolation_note,
                requested_model=cfg.target.model,
                resolved_model=parsed.get("resolved_model") or cfg.target.model,
                effort=cfg.target.effort,
                model_tier=cfg.target.tier,
                artifact_name=cfg.artifact.name,
                artifact_kind=cfg.artifact.kind,
                condition=cfg.condition,
                mode=cfg.mode,
                case_id=cfg.case_id,
                repeat=cfg.repeat,
                expect_trigger=cfg.expect_trigger,
                prompt=cfg.prompt,
                files_changed=changed_files,
                git_diff=git_diff,
                agent_test_code=test_code,
                latency_s=parsed.get("latency_s") or wall_s,
                thinking_included_in_output=self.thinking_included_in_output,
                estimated_cost_usd=est_cost,
                cost_label=self.pricing.cost_label_for(self.name, model_for_price, reported),
                exit_code=exit_code,
                timed_out=timed_out,
                leakage_error=leak,
                leakage_details=leak_details,
                error=error,
            )
            return RunResult(**fields), raw_lines
        finally:
            iso.cleanup()

    def run_toolless_judge(
        self,
        *,
        prompt: str,
        model: str,
        json_schema: dict[str, Any],
        timeout_s: int = 90,
    ) -> dict[str, Any]:
        root, fake_home = prepare_empty_judge_dir(self.name)
        empty_ws = root / "empty"
        try:
            rc, out, err, timed_out = run_cli(
                self.judge_cmd(prompt, model, json_schema, empty_ws),
                cwd=empty_ws,
                env=build_base_env(extra_home=fake_home),
                timeout_s=timeout_s,
            )
            if timed_out:
                raise RuntimeError(f"{self.label} judge timed out after {timeout_s}s")
            if rc != 0:
                raise RuntimeError(f"{self.label} judge failed (rc={rc}): {err[-300:]}")
            return self.judge_extract(out)
        finally:
            shutil.rmtree(root, ignore_errors=True)


def get_adapter(harness: str) -> HarnessAdapter:
    return _adapter_for(harness.lower().strip())


@functools.lru_cache(maxsize=None)
def _adapter_for(key: str) -> HarnessAdapter:
    from skillcheck.adapters.antigravity import AntigravityAdapter
    from skillcheck.adapters.claude import ClaudeAdapter
    from skillcheck.adapters.cursor import CursorAdapter

    mapping: dict[str, type[Any]] = {
        "claude": ClaudeAdapter,
        "antigravity": AntigravityAdapter,
        "cursor": CursorAdapter,
    }
    if key not in mapping:
        raise ValueError(f"Unknown harness: {key!r}")
    return mapping[key]()


def parse_json_from_text(text: str) -> dict[str, Any]:
    """Extract a JSON object from model text (handles markdown code fences cleanly)."""
    import json

    s = text.strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if len(lines) >= 2:
            s = "\n".join(lines[1:-1] if lines[-1].strip().startswith("```") else lines[1:]).strip()
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    # Fallback: find outermost {...}
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end != -1 and end > start:
        obj = json.loads(s[start : end + 1])
        if isinstance(obj, dict):
            return obj
    raise ValueError(f"Could not parse JSON object from judge output: {text[:300]!r}")
