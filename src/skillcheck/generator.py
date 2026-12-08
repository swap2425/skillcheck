"""Anti-leakage YAML trigger case generator (`skillcheck generate`)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from skillcheck.adapters import get_adapter
from skillcheck.linter import load_artifact
from skillcheck.models import TriggerSuite

MAX_SKILL_CHARS = 20000

_GEN_SCHEMA = {
    "type": "object",
    "properties": {
        "queries": {
            "type": "array",
            "minItems": 12,
            "maxItems": 12,
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "expect_trigger": {"type": "boolean"},
                    "category": {"type": "string"},
                    "prompt": {"type": "string"},
                },
                "required": ["id", "expect_trigger", "category", "prompt"],
            },
        }
    },
    "required": ["queries"],
}


def _validate_generated(doc: dict, skill_name: str) -> None:
    """Reject model output that is malformed, unbalanced, duplicated, or leaks the skill name."""
    suite = TriggerSuite.model_validate(doc)
    pos = [q for q in suite.queries if q.expect_trigger]
    neg = [q for q in suite.queries if not q.expect_trigger]
    if len(pos) != 6 or len(neg) != 6:
        raise ValueError(f"expected 6 positive and 6 negative queries, got {len(pos)} and {len(neg)}")
    ids = [q.id for q in suite.queries]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate query ids in generated suite")
    name_re = re.compile(rf"(?<![\w-]){re.escape(skill_name)}(?![\w-])", re.IGNORECASE)
    for q in pos:
        if not q.prompt.strip():
            raise ValueError(f"empty prompt for {q.id}")
        if name_re.search(q.prompt) or f"/{skill_name.lower()}" in q.prompt.lower():
            raise ValueError(f"positive query {q.id} leaks the skill name {skill_name!r}")


def generate_trigger_yaml(
    artifact_path: Path,
    out_path: Path,
    *,
    harness: str = "claude",
    model: str = "haiku",
    overwrite: bool = False,
) -> Path:
    if out_path.exists() and not overwrite:
        raise FileExistsError(f"{out_path} already exists; pass overwrite=True to replace it")
    art = load_artifact(artifact_path)
    skill_md = Path(art.path) / "SKILL.md" if art.kind == "skill" else Path(art.path)
    content = skill_md.read_text(encoding="utf-8")
    if len(content) > MAX_SKILL_CHARS:
        raise ValueError(
            f"{skill_md} is {len(content)} chars (limit {MAX_SKILL_CHARS}); "
            "refusing to generate queries from a truncated skill"
        )

    prompt = (
        "Generate 12 evaluation queries (6 expect_trigger=true, 6 expect_trigger=false) to test "
        "whether a coding agent automatically loads the following Agent Skill.\n"
        "ANTI-LEAKAGE RULES:\n"
        "- The 6 positive queries MUST express natural, implicit user intent WITHOUT mentioning the "
        f"skill name ('{art.name}'), slash commands, or copying distinctive wording from its description.\n"
        "- The 6 negative queries MUST be adversarial near-misses sharing domain vocabulary while asking "
        "for an unrelated action (explaining, renaming, reading logs, etc.).\n"
        "- End every prompt with: 'Do not edit files; outline your first step or load any relevant workflow only.'\n\n"
        f"## Skill Content\n{content}\n"
    )
    adapter = get_adapter(harness)
    raw = adapter.run_toolless_judge(prompt=prompt, model=model, json_schema=_GEN_SCHEMA, timeout_s=90)
    doc = {
        "artifact": {
            "name": art.name,
            "kind": art.kind,
            "path": str(artifact_path),
        },
        "queries": raw.get("queries") if isinstance(raw, dict) else None,
    }
    _validate_generated(doc, art.name)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(yaml.safe_dump(doc, sort_keys=False, width=100), encoding="utf-8")
    return out_path
