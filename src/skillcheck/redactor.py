"""Blind thread redactor for trajectory-aware LLM judging (v0.5).

Produces `thread.redacted.md` from a RunResult:
- Removes all skill_load events and reads of SKILL.md / CLAUDE.md / AGENTS.md / sibling skill docs.
- Scrubs harness names, model names, absolute user/temp paths, and Claude's `sc:` prefix.
- Scrubs agent self-mentions of skills/rules (e.g., "following the X skill", "per CLAUDE.md")
  while preserving chronological reasoning, file reads/writes, and test failure/pass sequences.
"""

from __future__ import annotations

import functools
import getpass
import re
from pathlib import Path

from skillcheck.models import NormalizedEvent, RunResult

_HIDDEN_FILENAMES = {"skill.md", "claude.md", "agents.md", "tests.md", "mocking.md"}

_TEMP_PATH_RE = re.compile(
    r"(?:/private)?/(?:var/folders|tmp)/[^\s'\"`)]+?/ws/?", re.IGNORECASE
)
# Any other temp workspace root: /var/folders/xx/yyyy/T/<root>/ or /tmp/<root>/
_TEMP_ROOT_RE = re.compile(
    r"(?:/private)?/(?:var/folders/[^/\s'\"`)]+/[^/\s'\"`)]+/[A-Za-z0-9]+|tmp)/[^/\s'\"`)]+/?",
    re.IGNORECASE,
)
_USER_PATH_RE = re.compile(r"/Users/[^/\s'\"`)]+", re.IGNORECASE)
_HOME_PATH_RE = re.compile(r"/home/[^/\s'\"`)]+")
_WIN_USER_PATH_RE = re.compile(r"[A-Za-z]:\\Users\\[^\\\s'\"`)]+", re.IGNORECASE)
_PYTEST_OF_RE = re.compile(r"pytest-of-[^/\s'\"`)]+")
_EMAIL_RE = re.compile(r"[A-Za-z0-9_][\w.+-]*@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")
_SECRET_RES = [
    re.compile(r"sk-ant-[A-Za-z0-9_-]+"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
]
_SC_PREFIX_RE = re.compile(r"\bsc:([a-zA-Z0-9_-]+)\b")

_HARNESS_MODEL_RE = re.compile(
    r"\b("
    r"claude(?:-code|-haiku|-sonnet|-opus)?(?:-[\d.-]+)?|"
    r"cursor(?:-agent)?|grok[\s-]build|antigravity|\bagy\b|"
    r"gemini(?:-[\d.-]+(?:-(?:hydrogen|carbon|neon|flash|pro))?(?:-(?:low|medium|high|xhigh))?)?|"
    r"gpt-[\d.]+(?:-[a-z0-9-]+)?"
    r")\b",
    re.IGNORECASE,
)

# Phrases that leak whether a skill or rule was injected into the run
_SELF_MENTION_PATTERNS = [
    re.compile(r"\b(?:following|per|using|from|loaded|invoked|activating|activated)\s+the\s+[\w: -]{1,30}?\s*(?:skill|rule)s?\b", re.IGNORECASE),
    re.compile(r"\b(?:SKILL\.md|CLAUDE\.md|AGENTS\.md|\.agents/skills/[^\s]+|\.claude/skills/[^\s]+)\b", re.IGNORECASE),
    re.compile(r"\b(?:skill\s+instructions?|project\s+rules?|loaded\s+skill)\b", re.IGNORECASE),
    re.compile(r"\bthe\s+[\w-]+\s+(?:skill|rule)s?\b", re.IGNORECASE),
    re.compile(r"\b(?:the|this|these|those|my)\s+(?:skill|rules)\b", re.IGNORECASE),
]


_OWN_INSTRUCTIONS_RE = re.compile(
    r"\b(?:per|following|according\s+to|as\s+per)\s+my\s+(?:instructions?|guidelines?)\b", re.IGNORECASE
)


# Names that are not personal data (and that would corrupt ordinary code/prose if rewritten).
_GENERIC_USERS = {"root", "runner", "user", "ubuntu", "admin", "nobody", "staff", "wheel", "docker", "vscode"}


@functools.lru_cache(maxsize=1)
def _current_user_re() -> re.Pattern[str] | None:
    """Matches this machine's account name, e.g. as the owner column of an `ls -la` listing."""
    names = {Path.home().name}
    try:
        names.add(getpass.getuser())
    except Exception:
        pass
    names = {n for n in names if len(n) >= 3 and n.lower() not in _GENERIC_USERS}
    if not names:
        return None
    alt = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    return re.compile(rf"(?<![\w.-])(?:{alt})(?![\w-])")


def _is_hidden_file_path(fpath: str | None) -> bool:
    if not fpath:
        return False
    low = fpath.lower().replace("\\", "/")
    if "/.agents/" in low or "/.claude/" in low or "/skills/" in low:
        return True
    return Path(low).name in _HIDDEN_FILENAMES


def scrub_paths_and_secrets(text: str) -> str:
    """Scrub paths, usernames, emails and secrets only (safe for diffs and code)."""
    if not text:
        return ""
    s = _TEMP_PATH_RE.sub("<ws>/", text)
    s = _PYTEST_OF_RE.sub("pytest-of-<redacted>", s)
    s = _TEMP_ROOT_RE.sub("<ws>/", s)
    s = _USER_PATH_RE.sub("/Users/<redacted>", s)
    s = _HOME_PATH_RE.sub("/home/<redacted>", s)
    s = _WIN_USER_PATH_RE.sub(r"C:\\Users\\<redacted>", s)
    for pat in _SECRET_RES:
        s = pat.sub("[redacted-secret]", s)
    s = _EMAIL_RE.sub("<email>", s)
    user_re = _current_user_re()
    return user_re.sub("<user>", s) if user_re else s


def scrub_text(text: str, extra_terms: list[str] | None = None) -> str:
    """Full scrub for PROSE: paths/secrets plus condition, harness/model, and skill/rule leakage.

    Harness/model-name rewriting would corrupt code, so diffs must use scrub_paths_and_secrets.
    """
    if not text:
        return ""
    s = scrub_paths_and_secrets(text)
    s = _SC_PREFIX_RE.sub(r"\1", s)
    for pat in _SELF_MENTION_PATTERNS:
        s = pat.sub("[redacted-instruction-ref]", s)
    s = _HARNESS_MODEL_RE.sub("[agent]", s)
    if extra_terms:
        s = _OWN_INSTRUCTIONS_RE.sub("[redacted-instruction-ref]", s)
        for term in extra_terms:
            t = term.strip()
            if len(t) >= 3:
                s = re.sub(
                    rf"\b(?:the\s+)?{re.escape(t)}\s+(?:skill|rule)\b",
                    "[redacted-instruction-ref]",
                    s,
                    flags=re.IGNORECASE,
                )
                # bare name; (?<![\w-]) so hyphenated names inside other words survive
                s = re.sub(
                    rf"(?<![\w-]){re.escape(t)}(?![\w-])",
                    "[redacted-instruction-ref]",
                    s,
                    flags=re.IGNORECASE,
                )
    return s


def _normalize_path(fpath: str | None) -> str:
    if not fpath:
        return ""
    s = scrub_paths_and_secrets(fpath)
    s = s.removeprefix("<ws>/").replace("/Users/<redacted>", "<home>")
    return s.lstrip("/")


def build_redacted_thread(result: RunResult, *, max_chars: int = 12000) -> str:
    """Render a blind, chronological Markdown trajectory transcript for LLM judging."""
    extra_terms = [result.artifact_name, f"sc:{result.artifact_name}"]
    lines: list[str] = ["## Agent Trajectory (Blinded)"]
    step_num = 0

    dropped_call_ids: set[str] = set()
    follows_dropped_call = False  # call without call_id: its result is the very next event
    for ev in result.events:
        after_dropped, follows_dropped_call = follows_dropped_call, False
        if ev.kind in ("init", "skill_load", "result"):
            continue
        call_id = getattr(ev, "call_id", None)
        if ev.kind == "tool_result" and (call_id in dropped_call_ids if call_id else after_dropped):
            continue
        hidden = _is_hidden_file_path(ev.file_path)
        # Also skip shell commands inspecting hidden skill/rule files
        if not hidden and ev.kind == "tool_call" and _canon_tool_name(ev.tool_name or "") == "Shell":
            cmd = str(ev.tool_input.get("command") or ev.tool_input.get("CommandLine") or "")
            hidden = any(tok in cmd.lower() for tok in ("skill.md", ".agents", ".claude", "claude.md", "agents.md"))
        if hidden:
            if ev.kind == "tool_call":
                if call_id:
                    dropped_call_ids.add(call_id)
                else:
                    follows_dropped_call = True
            continue

        if ev.kind == "tool_call":
            step_num += 1
            tname = _canon_tool_name(ev.tool_name or "tool")
            if tname == "Shell":
                cmd = scrub_text(
                    str(ev.tool_input.get("command") or ev.tool_input.get("CommandLine") or ""),
                    extra_terms,
                )
                lines.append(f"{step_num}. **Run shell:** `{cmd[:220]}`")
            elif ev.file_path:
                rel = _normalize_path(ev.file_path)
                lines.append(f"{step_num}. **{tname}:** `{rel}`")
            else:
                lines.append(f"{step_num}. **{tname}**")

        elif ev.kind == "tool_result":
            tname = _canon_tool_name(ev.tool_name or "")
            if tname == "Shell":
                status = "PASS (exit 0)" if ev.tool_exit_code == 0 else f"FAIL (exit {ev.tool_exit_code})"
                preview = scrub_text(ev.tool_output_preview[:260].replace("\n", " "), extra_terms)
                lines.append(f"   - Shell result: **{status}** — `{preview}`")

        elif ev.kind == "assistant_text":
            cleaned = scrub_text(ev.text.strip(), extra_terms)
            if cleaned:
                step_num += 1
                snippet = cleaned[:600] + ("..." if len(cleaned) > 600 else "")
                lines.append(f"{step_num}. **Agent note:** {snippet}")

    if result.output.strip():
        final_clean = scrub_text(result.output.strip(), extra_terms)
        lines.append("\n## Final Agent Summary")
        lines.append(final_clean[:1200])

    rendered = "\n".join(lines)
    if len(rendered) > max_chars:
        rendered = rendered[:max_chars] + "\n\n...[truncated for judge context limit]"
    return rendered


def _canon_tool_name(raw: str) -> str:
    low = raw.lower()
    if low in ("bash", "run_command", "shell", "shelltoolcall"):
        return "Shell"
    if low in ("read", "read_file", "view_file", "readtoolcall"):
        return "Read file"
    if low in ("write", "write_file", "writetoolcall", "createfiletoolcall"):
        return "Write file"
    if low in ("edit", "edit_file", "replace_file_content", "multi_replace_file_content", "edittoolcall"):
        return "Edit file"
    if low in ("grep", "grep_search", "glob", "find_by_name"):
        return "Search"
    return raw
