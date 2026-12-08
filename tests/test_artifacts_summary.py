from pathlib import Path

from skillcheck.dashboard import build_artifacts_summary


def test_artifacts_summary(tmp_path: Path) -> None:
    sk = tmp_path / "skills" / "demo"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Use when demoing.\n---\n\n# Demo\n\nFirst line\nsecond line.\n\nOther para.\n\n## One\nx\n## Two\ny\n"
    )
    (sk / "extra.md").write_text("more")
    (sk / "scripts").mkdir()
    (sk / "scripts" / "run.sh").write_text("#!/bin/sh\n")
    (sk / ".DS_Store").write_text("x")
    (tmp_path / "rules").mkdir()
    (tmp_path / "rules" / "demo-rule.md").write_text("# Rule\n\nDo things.\n## Sec\n")
    (tmp_path / "manifest.yaml").write_text(
        "skills:\n  - name: demo\n    source: up\nrules:\n  - name: demo-rule\n    source: generated from demo/SKILL.md (body)\n"
    )
    skill, rule = build_artifacts_summary(tmp_path, [])
    assert (skill["name"], skill["kind"]) == ("demo", "skill")
    assert skill["when_to_use"] == "Use when demoing."
    assert skill["what_it_does"] == "First line second line."
    assert skill["sections"] == ["One", "Two"]
    assert skill["files"] == ["SKILL.md", "extra.md", "scripts/run.sh"]
    assert skill["source"] == "up" and skill["derived_from"] is None
    assert skill["tested_in"] == []
    assert rule["when_to_use"] == "" and rule["frontmatter_tokens"] is None
    assert rule["derived_from"] == "demo" and rule["files"] == ["demo-rule.md"]
    assert rule["what_it_does"] == "Do things."
    assert build_artifacts_summary(tmp_path / "missing", []) == []


def test_artifacts_summary_logs_skipped_artifacts(tmp_path: Path, caplog) -> None:
    (tmp_path / "skills" / "broken").mkdir(parents=True)  # no SKILL.md
    with caplog.at_level("WARNING"):
        assert build_artifacts_summary(tmp_path, []) == []
    assert "skipping artifact" in caplog.text and "broken" in caplog.text
