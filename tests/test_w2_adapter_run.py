"""End-to-end adapter runs against fake CLIs (never the real claude/agy/agent binaries)."""

from __future__ import annotations

import json
import os
import shutil
import stat
import time
from pathlib import Path

import pytest

from skillcheck.adapters import base
from skillcheck.adapters.antigravity import AntigravityAdapter
from skillcheck.adapters.base import get_adapter, run_cli
from skillcheck.adapters.claude import ClaudeAdapter
from skillcheck.adapters.cursor import CursorAdapter
from skillcheck.isolation import build_base_env
from skillcheck.models import ArtifactSpec, RunConfig, TargetSpec

BIN = {"claude": "claude", "antigravity": "agy", "cursor": "agent"}
ADAPTERS = {"claude": ClaudeAdapter, "antigravity": AntigravityAdapter, "cursor": CursorAdapter}

CLAUDE_OK = "\n".join(
    json.dumps(e)
    for e in (
        {"type": "system", "subtype": "init", "model": "claude-haiku-5-5", "skills": [], "plugins": [{"name": "sc", "source": "sc@inline"}], "mcp_servers": []},
        {"type": "result", "subtype": "success", "result": "done", "duration_ms": 10, "num_turns": 1, "usage": {"input_tokens": 3, "output_tokens": 4}},
    )
)


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    """Fake bin dir first on PATH, throwaway HOME, fresh version memo."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    (tmp_path / "bin").mkdir()
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("CURSOR_API_KEY", raising=False)
    monkeypatch.setattr(base, "_VERSIONS", {})
    return tmp_path


def install_fake(tmp_path: Path, harness: str, stdout: str = "", rc: int = 0, stderr: str = "",
                 version_cmd: str = "echo 9.9.9", prelude: str = "") -> Path:
    name = BIN[harness]
    out = tmp_path / f"{name}.out"
    out.write_text(stdout)
    script = tmp_path / "bin" / name
    script.write_text(
        f"""#!/bin/sh
echo "$@" >> "{tmp_path}/{name}.calls"
if [ "$1" = "--version" ]; then {version_cmd}; exit 0; fi
{prelude}
cat "{out}"
printf '%s' '{stderr}' >&2
exit {rc}
"""
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    assert shutil.which(name) == str(script), "fake CLI must shadow the real one"
    return tmp_path / f"{name}.calls"


def cfg(harness: str = "claude", timeout_s: int = 20) -> RunConfig:
    return RunConfig(
        target=TargetSpec(harness=harness, model="haiku"),  # type: ignore[arg-type]
        artifact=ArtifactSpec(name="tdd", kind="skill", path="unused"),
        condition="off",
        mode="trigger",
        case_id="c1",
        prompt="hello",
        timeout_s=timeout_s,
    )


def run(harness: str, **kw):
    return ADAPTERS[harness]().run(cfg(harness, **kw), cache_key="k", run_id="r")


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_timeout_kills_whole_process_group(sandbox):
    pidfile = sandbox / "child.pid"
    script = sandbox / "hang.sh"
    script.write_text(f"#!/bin/sh\nsleep 30 &\necho $! > {pidfile}\necho partial\nsleep 30\n")
    script.chmod(0o755)
    t0 = time.monotonic()
    rc, out, _, timed_out = run_cli([str(script)], cwd=sandbox, env=build_base_env(), timeout_s=1)
    assert timed_out and "partial" in out and time.monotonic() - t0 < 10
    pid = int(pidfile.read_text())
    for _ in range(40):
        if not alive(pid):
            break
        time.sleep(0.05)
    assert not alive(pid)


def test_run_timeout_is_marked_partial_and_not_lost(sandbox):
    install_fake(sandbox, "claude", prelude="sleep 30")
    res, _ = run("claude", timeout_s=1)
    assert res.timed_out and res.exit_code == 124
    assert "partial" in (res.error or "")


@pytest.mark.parametrize("harness", ["claude", "antigravity", "cursor"])
@pytest.mark.parametrize("stdout", ["garbage line\nnot json", "Error: login required"])
def test_unrecognised_stream_sets_error(sandbox, harness, stdout):
    install_fake(sandbox, harness, stdout=stdout)
    res, raw = run(harness)
    assert res.error == "unrecognised stream"
    assert raw
    if harness == "claude":
        assert res.leakage_error and "isolation unverified" in res.leakage_details


def test_nonzero_exit_without_result_is_flagged_with_stderr_tail(sandbox):
    install_fake(sandbox, "claude", stdout=CLAUDE_OK.splitlines()[0], rc=2, stderr="x" * 600 + "TAIL")
    res, _ = run("claude")
    assert res.error.startswith("unrecognised stream") and res.error.endswith("TAIL")


@pytest.mark.parametrize("subtype", ["error_max_turns", "error_during_execution", "error_max_budget_usd"])
def test_claude_error_result_sets_error_even_with_rc0(sandbox, subtype):
    lines = CLAUDE_OK.splitlines()
    lines[1] = json.dumps({"type": "result", "subtype": subtype, "is_error": True, "result": "boom", "usage": {}})
    install_fake(sandbox, "claude", stdout="\n".join(lines))
    res, _ = run("claude")
    assert res.exit_code == 0 and subtype in (res.error or "")


def test_good_claude_run_has_no_error(sandbox):
    install_fake(sandbox, "claude", stdout=CLAUDE_OK)
    res, _ = run("claude")
    assert res.error is None and not res.leakage_error
    assert res.tokens_in == 3 and res.thinking_included_in_output is True
    assert res.harness_version == "9.9.9"


def test_parse_failure_keeps_run_and_raw_lines(sandbox, monkeypatch):
    install_fake(sandbox, "claude", stdout=CLAUDE_OK)

    def boom(self, raw_lines, cfg, iso):
        raise KeyError("kaboom")

    monkeypatch.setattr(ClaudeAdapter, "parse", boom)
    res, raw = run("claude")
    assert res.error.startswith("parse failed") and "kaboom" in res.error
    assert len(raw) == 2
    assert res.leakage_error and "isolation unverified" in res.leakage_details


def test_slow_version_does_not_lose_the_run(sandbox, monkeypatch):
    monkeypatch.setattr(base, "VERSION_TIMEOUT_S", 0.5)
    install_fake(sandbox, "claude", stdout=CLAUDE_OK, version_cmd="sleep 30")
    t0 = time.monotonic()
    res, _ = run("claude")
    assert res.harness_version == "unknown" and res.error is None
    assert time.monotonic() - t0 < 15


def test_version_resolved_once_per_harness_and_adapters_memoised(sandbox):
    calls = install_fake(sandbox, "claude", stdout=CLAUDE_OK)
    run("claude")
    run("claude")
    assert calls.read_text().count("--version") == 1
    assert get_adapter("claude") is get_adapter(" Claude ")


def test_agent_commit_inside_workspace_still_reported(sandbox):
    prelude = (
        "echo 'def f(): return 1' > mod.py; git add -A; "
        "git -c user.name=a -c user.email=a@b.c commit -qm agent"
    )
    install_fake(sandbox, "claude", stdout=CLAUDE_OK, prelude=prelude)
    res, _ = run("claude")
    assert "mod.py" in res.files_changed and "+def f()" in res.git_diff


def test_build_base_env_allowlist_and_path_order(monkeypatch, tmp_path):
    monkeypatch.setenv("SKILLCHECK_SENTINEL_SECRET", "hunter2")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setenv("MY_EXTRA", "1")
    monkeypatch.setenv("PATH", "/custom/bin:/usr/bin")
    env = build_base_env()
    assert "SKILLCHECK_SENTINEL_SECRET" not in env and "MY_EXTRA" not in env
    assert env["ANTHROPIC_API_KEY"] == "k"
    parts = env["PATH"].split(os.pathsep)
    assert parts[:2] == ["/custom/bin", "/usr/bin"] and parts[-1].endswith(".local/bin")
    assert build_base_env(extra_allow=["MY_EXTRA"])["MY_EXTRA"] == "1"
    assert build_base_env(extra_home=tmp_path)["HOME"] == str(tmp_path)


def test_judge_uses_group_kill_and_reports_failure(sandbox):
    install_fake(sandbox, "claude", stdout="not json", rc=3, stderr="bad")
    with pytest.raises(RuntimeError, match="rc=3"):
        ClaudeAdapter().run_toolless_judge(prompt="p", model="m", json_schema={}, timeout_s=5)
    install_fake(sandbox, "claude", stdout=json.dumps({"structured_output": {"ok": 1}}))
    assert ClaudeAdapter().run_toolless_judge(prompt="p", model="m", json_schema={}) == {"ok": 1}
