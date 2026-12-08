"""Artifact loader and pre-flight linter for SKILL.md and Rule files (v0.5).

Includes:
- Frontmatter & duplicate-block validation
- disable-model-invocation: true detection
- Broken sibling reference detection
- External subagent dependency detection
- Global user-dir collision warnings (~/.cursor/skills, ~/.claude/skills, ~/.agents/skills)
- Built-in harness skill collision warnings (Claude Code & Antigravity built-in catalogs)
- Token context-tax estimate
"""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

import yaml

from skillcheck.models import ArtifactKind, ArtifactSpec, LintFinding, LintReport

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
_MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)\)")
_SUBAGENT_RE = re.compile(
    r"\binvokes\s+the\s+\*{0,2}([a-zA-Z0-9_-]+)\*{0,2}\s+agent\b", re.IGNORECASE
)

_FENCE_RE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
_NAME_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
# Agent Skills spec limits
MAX_NAME_CHARS = 64
MAX_DESCRIPTION_CHARS = 1024

# Built-in skill catalogs are point-in-time snapshots from clean OFF init runs
# (Claude Code 2.1.336 & AGY 1.5.25); newer harness versions may add more.
CLAUDE_BUILTIN_SKILLS: frozenset[str] = frozenset(
    {
        "deep-research",
        "design",
        "design-sync",
        "dataviz",
        "update-config",
        "verify",
        "debug",
        "code-review",
        "simplify",
        "batch",
        "fewer-permission-prompts",
        "doctor",
        "loop",
        "schedule",
        "claude-api",
        "workflow-authoring",
        "run",
        "run-skill-generator",
        "plugin-authoring",
        "claude-approvals",
        "init",
        "security-review",
        "keybindings-help",
    }
)

AGY_BUILTIN_SKILLS: frozenset[str] = frozenset(
    {
        "agy-customizations",
        "antigravity-guide",
        "conversations",
        "run-workflow",
        "swarm_monitor",
        "swarm_pane",
    }
)

ALL_BUILTIN_SKILLS: dict[str, frozenset[str]] = {
    "claude": CLAUDE_BUILTIN_SKILLS,
    "antigravity": AGY_BUILTIN_SKILLS,
    "cursor": frozenset(),
}


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


def hash_path(path: Path) -> str:
    h = hashlib.sha256()
    if path.is_file():
        h.update(path.read_bytes())
        return h.hexdigest()[:16]
    for p in sorted(path.rglob("*")):
        rel_parts = p.relative_to(path).parts
        if any(part.startswith(".") or part == "__pycache__" for part in rel_parts) or p.is_symlink():
            continue
        if p.is_file():
            rel = p.relative_to(path).as_posix()
            h.update(rel.encode("utf-8"))
            h.update(b"\0")
            h.update(p.read_bytes())
            h.update(b"\0")
    return h.hexdigest()[:16]


def _parse_bool(value: object) -> bool:
    """YAML-ish boolean: the string "false" is False, not truthy."""
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "1")
    return bool(value)


def parse_frontmatter(text: str) -> tuple[dict | None, str, bool]:
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return None, text, False
    raw_yaml = m.group(1)
    body = text[m.end() :]
    try:
        parsed = yaml.safe_load(raw_yaml)
    except yaml.YAMLError:
        return None, body, False
    if not isinstance(parsed, dict):
        return None, body, False
    has_dup = bool(_FRONTMATTER_RE.match(body.lstrip()))
    return parsed, body, has_dup


def load_artifact(path: Path, kind: ArtifactKind | None = None) -> ArtifactSpec:
    path = path.resolve()
    if kind is None:
        kind = "skill" if (path.is_dir() or path.name == "SKILL.md") else "rule"

    if kind == "skill":
        skill_dir = path if path.is_dir() else path.parent
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.exists():
            raise FileNotFoundError(f"Missing SKILL.md in {skill_dir}")
        text = skill_md.read_text(encoding="utf-8")
        fm, body, _ = parse_frontmatter(text)
        fm = fm or {}
        name = str(fm.get("name") or skill_dir.name)
        desc = str(fm.get("description") or "").strip()
        dmi = _parse_bool(fm.get("disable-model-invocation", False))
        # Count body + sibling markdown reference files for full activation size
        full_body_chars = len(body)
        for sib in sorted(skill_dir.glob("*.md")):
            if sib.name != "SKILL.md":
                full_body_chars += len(sib.read_text(encoding="utf-8"))
        return ArtifactSpec(
            name=name,
            kind="skill",
            path=str(skill_dir),
            description=desc,
            disable_model_invocation=dmi,
            frontmatter_tokens=estimate_tokens(f"{name}: {desc}"),
            body_tokens=max(1, math.ceil(full_body_chars / 4)),
            content_hash=hash_path(skill_dir),
        )

    if not path.is_file():
        raise FileNotFoundError(f"Rule file not found: {path}")
    text = path.read_text(encoding="utf-8")
    return ArtifactSpec(
        name=path.stem,
        kind="rule",
        path=str(path),
        description=f"Always-on rule ({path.name})",
        disable_model_invocation=False,
        frontmatter_tokens=estimate_tokens(text),
        body_tokens=estimate_tokens(text),
        content_hash=hash_path(path),
    )


def find_global_collisions(skill_name: str, home_dir: Path | None = None) -> list[str]:
    home = home_dir or Path.home()
    hits: list[str] = []
    for rel in (".cursor/skills", ".claude/skills", ".agents/skills"):
        candidate = home / rel / skill_name
        if candidate.exists():
            hits.append(f"~/{rel}/{skill_name}")
    return hits


def find_builtin_collisions(skill_name: str) -> list[str]:
    hits: list[str] = []
    lower = skill_name.lower()
    for harness, builtins in ALL_BUILTIN_SKILLS.items():
        if lower in builtins:
            hits.append(f"{harness} built-in '{lower}'")
    # Flag close semantic built-in clash (e.g., diagnosing-bugs vs Claude's built-in 'debug')
    if {"bug", "debug"} & set(re.split(r"[^a-z0-9]+", lower)):
        if "claude built-in 'debug'" not in hits:
            hits.append("claude built-in 'debug' (topic overlap)")
    return hits


def lint_artifact(
    path: Path,
    kind: ArtifactKind | None = None,
    *,
    home_dir: Path | None = None,
) -> LintReport:
    path = path.resolve()
    findings: list[LintFinding] = []
    if kind is None:
        kind = "skill" if (path.is_dir() or path.name == "SKILL.md") else "rule"

    if kind == "rule":
        if not path.is_file():
            return LintReport(
                artifact_name=path.stem,
                artifact_kind="rule",
                path=str(path),
                valid=False,
                findings=[
                    LintFinding(
                        severity="error",
                        code="ERR_MISSING_RULE",
                        message=f"Rule file does not exist: {path}",
                    )
                ],
            )
        text = path.read_text(encoding="utf-8")
        tokens = estimate_tokens(text)
        if tokens == 0:
            findings.append(
                LintFinding(
                    severity="error",
                    code="ERR_EMPTY_RULE",
                    message="Rule file is empty.",
                )
            )
        elif tokens > 1500:
            findings.append(
                LintFinding(
                    severity="warning",
                    code="WARN_HIGH_CONTEXT_TAX",
                    message=f"Always-on rule is ~{tokens} tokens; injects context tax on every turn.",
                )
            )
        return LintReport(
            artifact_name=path.stem,
            artifact_kind="rule",
            path=str(path),
            valid=not any(f.severity == "error" for f in findings),
            frontmatter_tokens=tokens,
            body_tokens=tokens,
            findings=findings,
        )

    skill_dir = path if path.is_dir() else path.parent
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.exists():
        return LintReport(
            artifact_name=skill_dir.name,
            artifact_kind="skill",
            path=str(skill_dir),
            valid=False,
            findings=[
                LintFinding(
                    severity="error",
                    code="ERR_MISSING_SKILL_MD",
                    message=f"Missing SKILL.md inside {skill_dir}",
                )
            ],
        )

    text = skill_md.read_text(encoding="utf-8")
    fm, body, has_dup = parse_frontmatter(text)
    if fm is None:
        findings.append(
            LintFinding(
                severity="error",
                code="ERR_INVALID_FRONTMATTER",
                message="SKILL.md is missing valid YAML frontmatter (--- ... ---).",
            )
        )
        fm = {}

    if has_dup:
        findings.append(
            LintFinding(
                severity="warning",
                code="WARN_DUPLICATE_FRONTMATTER",
                message="SKILL.md contains a duplicate YAML frontmatter block in its body.",
            )
        )

    name = str(fm.get("name") or skill_dir.name)
    desc = str(fm.get("description") or "").strip()
    dmi = _parse_bool(fm.get("disable-model-invocation", False))

    if not fm.get("name"):
        findings.append(
            LintFinding(
                severity="warning",
                code="WARN_MISSING_NAME",
                message="Frontmatter is missing 'name'; falling back to folder name.",
            )
        )
    if fm.get("name") and (len(name) > MAX_NAME_CHARS or not _NAME_RE.fullmatch(name)):
        findings.append(
            LintFinding(
                severity="warning",
                code="WARN_INVALID_NAME",
                message=(
                    f"Name '{name}' should be lowercase letters, digits and single hyphens, "
                    f"at most {MAX_NAME_CHARS} chars (Agent Skills spec)."
                ),
            )
        )
    if not desc:
        findings.append(
            LintFinding(
                severity="error",
                code="ERR_MISSING_DESCRIPTION",
                message="Frontmatter is missing 'description'; harnesses cannot match trigger intent.",
            )
        )
    elif len(desc) > MAX_DESCRIPTION_CHARS:
        findings.append(
            LintFinding(
                severity="warning",
                code="WARN_LONG_DESCRIPTION",
                message=f"Description is {len(desc)} chars; the Agent Skills spec allows at most {MAX_DESCRIPTION_CHARS}.",
            )
        )
    elif len(desc) < 25:
        findings.append(
            LintFinding(
                severity="warning",
                code="WARN_VAGUE_DESCRIPTION",
                message=f"Description is very short ({len(desc)} chars); trigger precision/recall may suffer.",
            )
        )

    if dmi:
        findings.append(
            LintFinding(
                severity="warning",
                code="WARN_DMI_ENABLED",
                message="disable-model-invocation: true is set — auto-trigger tests will record 0% recall on compliant harnesses.",
            )
        )

    for hit in find_global_collisions(name, home_dir=home_dir):
        findings.append(
            LintFinding(
                severity="warning",
                code="WARN_GLOBAL_COLLISION",
                message=f"Skill '{name}' already exists globally at {hit}; may leak into unisolated harnesses.",
            )
        )

    for bhit in find_builtin_collisions(name):
        findings.append(
            LintFinding(
                severity="warning",
                code="WARN_BUILTIN_COLLISION",
                message=f"Skill '{name}' collides/overlaps with {bhit}; trigger check will classify 'ours' vs 'builtin'.",
            )
        )

    for target in _MD_LINK_RE.findall(_FENCE_RE.sub("", body)):
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        ref_path = (skill_dir / target).resolve()
        if not ref_path.exists():
            findings.append(
                LintFinding(
                    severity="warning",
                    code="WARN_BROKEN_LINK",
                    message=f"Referenced sibling file not found in skill folder: {target}",
                )
            )

    for agent_name in _SUBAGENT_RE.findall(body):
        findings.append(
            LintFinding(
                severity="warning",
                code="WARN_EXTERNAL_SUBAGENT",
                message=f"Skill references external subagent '{agent_name}' which may not exist across harnesses.",
            )
        )

    fm_tokens = estimate_tokens(f"{name}: {desc}")
    full_body_chars = len(body)
    for sib in sorted(skill_dir.glob("*.md")):
        if sib.name != "SKILL.md":
            full_body_chars += len(sib.read_text(encoding="utf-8"))
    body_tokens = max(1, math.ceil(full_body_chars / 4))

    return LintReport(
        artifact_name=name,
        artifact_kind="skill",
        path=str(skill_dir),
        valid=not any(f.severity == "error" for f in findings),
        disable_model_invocation=dmi,
        frontmatter_tokens=fm_tokens,
        body_tokens=body_tokens,
        findings=findings,
    )
