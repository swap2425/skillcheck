"""Fair isolated workspace & skill/rule mounting for each harness.

Invariants:
- OFF, skill_on, and rule_on share identical workspace setup, git log, and CLI flags.
- Mounted skill/rule files are NEVER committed: they are excluded via .git/info/exclude
  in every condition so `git log`, `git status`, and `git diff` stay identical.
- Claude Code: --setting-sources project --strict-mcp-config --plugin-dir <tmp>
  (empty plugin dir for OFF; single skill dir for skill_on; workspace CLAUDE.md for rule_on).
- Antigravity: temp HOME copying ONLY 5 static auth/config files plus a ~/Library symlink.
  NEVER symlinks ~/.gemini/antigravity (zero brain/, conversations/, mcp/, plugins/).
  Known limitation: the ~/Library symlink is needed for auth and shares macOS app state
  (caches, keychain access) with the real user, so this is not a hermetic sandbox.
- Cursor: clean temp HOME if CURSOR_API_KEY is set; otherwise real HOME explicitly marked
  isolation_mode="real_user_setup" (the user's own skills, hooks and MCP servers load).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from skillcheck.models import ArtifactSpec, Condition, IsolationMode

CURSOR_REAL_SETUP_NOTE = (
    "Real user setup: the user's own skills, hooks and MCP servers load from the real HOME "
    "(excluded from pure-harness headline; set CURSOR_API_KEY for a clean temp HOME)"
)

MAX_DIFF_BYTES = 1_000_000
DIFF_TRUNCATED_MARKER = "[diff truncated]"

_GIT = [
    "git",
    "-c", "commit.gpgsign=false",
    "-c", "core.hooksPath=/dev/null",
    "-c", "core.quotepath=off",
    "-c", "user.name=skillcheck",
    "-c", "user.email=eval@skillcheck.local",
]

_EXCLUDE_ENTRIES = [
    ".agents/",
    ".claude/",
    "CLAUDE.md",
    "AGENTS.md",
    "__pycache__/",
    ".pytest_cache/",
]

# Exact 5 static auth/config files required by Antigravity CLI.
# NEVER symlink ~/.gemini/antigravity (which contains brain/, conversations/, mcp/).
AGY_MINIMAL_AUTH_FILES = (
    ".gemini/antigravity-cli/jetski_state.pbtxt",
    ".gemini/antigravity-cli/installation_id",
    ".gemini/antigravity/antigravity_state.pbtxt",
    ".gemini/antigravity/installation_id",
    ".gemini/config/config.json",
)


@dataclass
class IsolatedWorkspace:
    root: Path
    workspace: Path
    fake_home: Path | None
    plugin_dir: Path | None
    mounted_rule_path: Path | None
    mounted_skill_path: Path | None
    isolation_mode: IsolationMode
    isolation_note: str
    base_sha: str = ""

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    """Run git with signing, hooks and user/system config neutralised (output is bytes)."""
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run([*_GIT, *args], cwd=cwd, env=env, capture_output=True, check=check)


def prepare_workspace(
    *,
    harness: str,
    artifact: ArtifactSpec,
    condition: Condition,
    fixture_dir: Path | None = None,
) -> IsolatedWorkspace:
    root = Path(tempfile.mkdtemp(prefix=f"skillcheck-{harness}-"))
    try:
        return _prepare(root, harness, artifact, condition, fixture_dir)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)  # auth files copied into root must not leak
        raise


def _prepare(
    root: Path,
    harness: str,
    artifact: ArtifactSpec,
    condition: Condition,
    fixture_dir: Path | None,
) -> IsolatedWorkspace:
    ws = root / "ws"
    ws.mkdir()

    # Copy fixture files (excluding any hidden eval tests dir)
    if fixture_dir and fixture_dir.exists():
        shutil.copytree(
            fixture_dir,
            ws,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(
                "__pycache__", ".pytest_cache", ".git", "*_hidden*"
            ),
        )
    else:
        (ws / "README.md").write_text("# Eval Workspace\n", encoding="utf-8")

    # Initialize git repo & clean base commit
    git(ws, "init", "-q")
    git(ws, "add", "-A")
    git(ws, "commit", "-q", "--allow-empty", "-m", "base fixture")
    base_sha = git(ws, "rev-parse", "HEAD").stdout.decode().strip()

    # Always write harness/skill/rule exclusions to .git/info/exclude in EVERY condition
    # so `git log` and `git status` never leak condition state.
    exclude_path = ws / ".git" / "info" / "exclude"
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude_path.read_text(encoding="utf-8") if exclude_path.exists() else ""
    extra = "\n".join(_EXCLUDE_ENTRIES) + "\n"
    exclude_path.write_text(existing.rstrip() + "\n" + extra, encoding="utf-8")

    fake_home: Path | None = None
    plugin_dir: Path | None = None
    mounted_skill_path: Path | None = None
    mounted_rule_path: Path | None = None
    isolation_mode: IsolationMode = "clean"
    isolation_note = "Clean-room isolated"

    if harness == "claude":
        # Always pass --plugin-dir so CLI flags stay identical between OFF and ON
        plugin_dir = root / "plugin"
        (plugin_dir / ".claude-plugin").mkdir(parents=True)
        (plugin_dir / ".claude-plugin" / "plugin.json").write_text(
            json.dumps({"name": "sc", "version": "0.1.0"}), encoding="utf-8"
        )
        if condition == "skill_on":
            src = Path(artifact.path)
            dst = plugin_dir / "skills" / artifact.name
            shutil.copytree(src, dst)
            mounted_skill_path = dst
        elif condition == "rule_on":
            dst = ws / "CLAUDE.md"
            dst.write_text(_read_rule_text(artifact), encoding="utf-8")
            mounted_rule_path = dst
        isolation_note = "Clean-room (--setting-sources project --strict-mcp-config --plugin-dir; sc: namespace)"

    elif harness == "antigravity":
        fake_home = _build_agy_clean_home(root / "home")
        if condition == "skill_on":
            src = Path(artifact.path)
            dst = ws / ".agents" / "skills" / artifact.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, dst)
            mounted_skill_path = dst
        elif condition == "rule_on":
            dst = ws / "AGENTS.md"
            dst.write_text(_read_rule_text(artifact), encoding="utf-8")
            mounted_rule_path = dst
        isolation_note = (
            "Clean-room (5-file state-only temp HOME, zero plugins/MCP/history; "
            "~/Library is symlinked for auth, so macOS app state is shared)"
        )

    elif harness == "cursor":
        if os.environ.get("CURSOR_API_KEY"):
            fake_home = root / "home"
            fake_home.mkdir()
            isolation_mode = "clean"
            isolation_note = "Clean-room temp HOME (CURSOR_API_KEY)"
        else:
            fake_home = None
            isolation_mode = "real_user_setup"
            isolation_note = CURSOR_REAL_SETUP_NOTE
        if condition == "skill_on":
            src = Path(artifact.path)
            dst = ws / ".agents" / "skills" / artifact.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, dst)
            mounted_skill_path = dst
        elif condition == "rule_on":
            dst = ws / "AGENTS.md"
            dst.write_text(_read_rule_text(artifact), encoding="utf-8")
            mounted_rule_path = dst

    return IsolatedWorkspace(
        root=root,
        workspace=ws,
        fake_home=fake_home,
        plugin_dir=plugin_dir,
        mounted_rule_path=mounted_rule_path,
        mounted_skill_path=mounted_skill_path,
        isolation_mode=isolation_mode,
        isolation_note=isolation_note,
        base_sha=base_sha,
    )


def _build_agy_clean_home(fake_home: Path) -> Path:
    """Create a clean temp HOME for Antigravity CLI (5 static files + ~/Library)."""
    fake_home.mkdir(parents=True, exist_ok=True)
    real_home = Path.home()
    lib_src = real_home / "Library"
    if lib_src.exists():
        (fake_home / "Library").symlink_to(lib_src)
    for rel in AGY_MINIMAL_AUTH_FILES:
        src = real_home / rel
        if src.exists() and src.is_file():
            dst = fake_home / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    return fake_home


def prepare_empty_judge_dir(harness: str) -> tuple[Path, Path | None]:
    """Create a completely empty temp directory (+ clean HOME if applicable) for tool-less judging."""
    root = Path(tempfile.mkdtemp(prefix=f"skillcheck-judge-{harness}-"))
    empty_ws = root / "empty"
    empty_ws.mkdir()
    fake_home: Path | None = None
    if harness == "antigravity":
        fake_home = _build_agy_clean_home(root / "home")
    elif harness == "cursor" and os.environ.get("CURSOR_API_KEY"):
        fake_home = root / "home"
        fake_home.mkdir()
    return root, fake_home


def _read_rule_text(artifact: ArtifactSpec) -> str:
    p = Path(artifact.path)
    if p.is_dir():
        p = p / "SKILL.md"
    return p.read_text(encoding="utf-8")


_DIFF_EXCLUDES = [
    ":(exclude)__pycache__",
    ":(exclude).pytest_cache",
    ":(exclude).agents",
    ":(exclude).claude",
    ":(exclude)CLAUDE.md",
    ":(exclude)AGENTS.md",
]


def capture_workspace_diff(
    ws: Path, base_sha: str | None = None
) -> tuple[list[str], str, str]:
    """Return (changed_files, unified_diff, concatenated_test_files) excluding harness mounts.

    Diffs against `base_sha` (default HEAD) so files the agent committed still show up.
    The stored diff is capped at MAX_DIFF_BYTES and ends with DIFF_TRUNCATED_MARKER when cut;
    a truncated diff cannot be applied, so scoring must check for the marker.
    """
    base = base_sha or "HEAD"
    git(ws, "add", "-N", ".", check=False)
    names = git(ws, "diff", "--name-only", "-z", base, "--", ".", *_DIFF_EXCLUDES, check=False)
    untracked = git(
        ws, "ls-files", "--others", "--exclude-standard", "-z", "--", ".", *_DIFF_EXCLUDES, check=False
    )
    changed: list[str] = []
    for raw in (names.stdout + b"\0" + untracked.stdout).split(b"\0"):
        fpath = raw.decode("utf-8", "replace")
        if fpath and fpath not in changed:
            changed.append(fpath)

    raw_diff = git(ws, "diff", "--binary", base, "--", ".", *_DIFF_EXCLUDES, check=False).stdout
    diff = raw_diff[:MAX_DIFF_BYTES].decode("utf-8", "replace")
    if len(raw_diff) > MAX_DIFF_BYTES:
        diff += f"\n{DIFF_TRUNCATED_MARKER}\n"

    test_chunks: list[str] = []
    for fpath in sorted(changed):
        name = Path(fpath).name
        if name.startswith("test_") or name.endswith("_test.py"):
            full = ws / fpath
            if full.is_file():
                try:
                    test_chunks.append(
                        f"# === {fpath} ===\n{full.read_text(encoding='utf-8')}"
                    )
                except Exception:
                    pass
    return changed, diff, "\n\n".join(test_chunks)


_ENV_ALLOW = frozenset({
    "PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR", "USER", "SHELL", "TZ",
    "ANTHROPIC_API_KEY", "CURSOR_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
})


def build_base_env(
    extra_home: Path | None = None, extra_allow: Iterable[str] = ()
) -> dict[str, str]:
    """Allowlisted environment: a sentinel secret in the parent shell never reaches the CLI."""
    allow = _ENV_ALLOW | set(extra_allow)
    env = {
        k: v
        for k, v in os.environ.items()
        if k in allow or (k.startswith("XDG_") and extra_home is None)
    }
    local_bin = str(Path.home() / ".local" / "bin")
    parts = env.get("PATH", "").split(os.pathsep)
    if local_bin not in parts:  # appended, so a caller-supplied PATH wins
        env["PATH"] = os.pathsep.join(p for p in (*parts, local_bin) if p)
    if extra_home is not None:
        env["HOME"] = str(extra_home)
    return env
