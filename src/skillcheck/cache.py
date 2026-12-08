"""Content-addressed disk cache for skillcheck runs, threads, judges, and blinding checks."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import threading
from pathlib import Path

from skillcheck.models import (
    BlindingCheckResult,
    HandLabel,
    JudgePairResult,
    RunConfig,
    RunResult,
)

_log = logging.getLogger(__name__)

# Bump when key semantics change; old keys then simply miss (score/report read result.json by path).
KEY_SCHEMA = 2
# Bump when the judge rubric/prompt changes so stale judge results are not reused.
# It is part of every judge cache filename (see RunStore._judge_file).
JUDGE_CACHE_VERSION = "1"

_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_UNSAFE = re.compile(r"[^A-Za-z0-9_.-]")
_labels_lock = threading.Lock()


def _safe(name: str) -> str:
    return _UNSAFE.sub("_", name).replace("..", "_")


def _atomic_write(path: Path, text: str) -> None:
    """Write via a unique temp file in the same dir, then os.replace (no torn files)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _isolation_mode(harness: str) -> str:
    if harness == "cursor" and not os.environ.get("CURSOR_API_KEY"):
        return "real_user_setup"
    return "clean"


def compute_cache_key(
    cfg: RunConfig,
    harness_version: str = "",
    fixture_hash: str = "",
) -> str:
    payload = {
        "key_schema": KEY_SCHEMA,
        "timeout_s": cfg.timeout_s,
        "max_budget_usd": cfg.max_budget_usd,
        "isolation_mode": _isolation_mode(cfg.target.harness),
        "harness": cfg.target.harness,
        "harness_version": harness_version,
        "model": cfg.target.model,
        "effort": cfg.target.effort,
        "artifact_name": cfg.artifact.name,
        "artifact_kind": cfg.artifact.kind,
        "artifact_hash": cfg.artifact.content_hash,
        "condition": cfg.condition,
        "mode": cfg.mode,
        "case_id": cfg.case_id,
        "prompt": cfg.prompt,
        "fixture_hash": fixture_hash,
        "repeat": cfg.repeat,
    }
    raw = json.dumps(payload, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:20]


class RunStore:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.runs_dir = self.root / "items"
        self.judge_dir = self.root / "judge"
        self.blinding_dir = self.root / "blinding"
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.judge_dir.mkdir(parents=True, exist_ok=True)
        self.blinding_dir.mkdir(parents=True, exist_ok=True)

    def run_dir(self, cache_key: str) -> Path:
        if not _KEY_RE.match(cache_key) or cache_key in (".", ".."):
            raise ValueError(f"invalid run key: {cache_key!r}")
        d = (self.runs_dir / cache_key).resolve()
        if d.parent != self.runs_dir.resolve():
            raise ValueError(f"run key escapes the store: {cache_key!r}")
        return d

    def get(self, cache_key: str, *, allow_failed: bool = False) -> RunResult | None:
        try:
            path = self.run_dir(cache_key) / "result.json"
        except ValueError:
            return None
        if not path.exists():
            return None
        try:
            res = RunResult.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not allow_failed and (res.exit_code != 0 or res.timed_out or res.error):
            return None
        return res

    def save(
        self,
        result: RunResult,
        *,
        raw_thread_lines: list[str] | None = None,
        redacted_thread_md: str | None = None,
    ) -> Path:
        rdir = self.run_dir(result.cache_key)
        rdir.mkdir(parents=True, exist_ok=True)
        out_path = rdir / "result.json"
        _atomic_write(out_path, result.model_dump_json(indent=2))
        if result.git_diff:
            _atomic_write(rdir / "workspace.patch", result.git_diff)
        if raw_thread_lines is not None:
            _atomic_write(rdir / "thread.raw.jsonl", "\n".join(raw_thread_lines) + "\n")
        if redacted_thread_md is not None:
            _atomic_write(rdir / "thread.redacted.md", redacted_thread_md)
        return out_path

    def read_redacted_thread(self, cache_key: str) -> str:
        p = self.run_dir(cache_key) / "thread.redacted.md"
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def read_raw_thread(self, cache_key: str) -> str:
        p = self.run_dir(cache_key) / "thread.raw.jsonl"
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def list_runs(self) -> list[RunResult]:
        results: list[RunResult] = []
        if not self.runs_dir.exists():
            return results
        for p in sorted(self.runs_dir.glob("*/result.json")):
            try:
                results.append(
                    RunResult.model_validate_json(p.read_text(encoding="utf-8"))
                )
            except Exception as exc:
                _log.warning("skipping unreadable run file %s: %s", p, exc)
        return results

    def _judge_file(self, pair_id: str, judge_harness: str, judge_model: str, input_mode: str) -> Path:
        safe = _safe(f"{pair_id}__{judge_harness}_{judge_model}_{input_mode}_v{JUDGE_CACHE_VERSION}")
        return self.judge_dir / f"{safe}.json"

    def get_judge(
        self, pair_id: str, judge_harness: str, judge_model: str, input_mode: str
    ) -> JudgePairResult | None:
        p = self._judge_file(pair_id, judge_harness, judge_model, input_mode)
        if not p.exists():
            return None
        try:
            return JudgePairResult.model_validate_json(p.read_text(encoding="utf-8"))
        except Exception:
            return None

    def save_judge(self, pair: JudgePairResult) -> Path:
        p = self._judge_file(
            pair.pair_id, pair.judge_harness, pair.judge_model, pair.judge_input_mode
        )
        _atomic_write(p, pair.model_dump_json(indent=2))
        return p

    def list_judge_results(self) -> list[JudgePairResult]:
        out: list[JudgePairResult] = []
        for p in sorted(self.judge_dir.glob("*.json")):
            try:
                out.append(
                    JudgePairResult.model_validate_json(p.read_text(encoding="utf-8"))
                )
            except Exception as exc:
                _log.warning("skipping unreadable file %s: %s", p, exc)
        return out

    def _blinding_file(self, pair_id: str, judge_harness: str, judge_model: str) -> Path:
        return self.blinding_dir / f"{_safe(f'{pair_id}__{judge_harness}_{judge_model}')}.json"

    def get_blinding(
        self, pair_id: str, judge_harness: str, judge_model: str
    ) -> BlindingCheckResult | None:
        p = self._blinding_file(pair_id, judge_harness, judge_model)
        if not p.exists():
            return None
        try:
            return BlindingCheckResult.model_validate_json(p.read_text(encoding="utf-8"))
        except Exception as exc:
            _log.warning("unreadable blinding file %s: %s", p, exc)
            return None

    def save_blinding(self, b: BlindingCheckResult) -> Path:
        p = self._blinding_file(b.pair_id, b.judge_harness, b.judge_model)
        _atomic_write(p, b.model_dump_json(indent=2))
        return p

    def list_blinding_results(self) -> list[BlindingCheckResult]:
        out: list[BlindingCheckResult] = []
        for p in sorted(self.blinding_dir.glob("*.json")):
            try:
                out.append(
                    BlindingCheckResult.model_validate_json(p.read_text(encoding="utf-8"))
                )
            except Exception as exc:
                _log.warning("skipping unreadable file %s: %s", p, exc)
        return out


def load_hand_labels(path: Path) -> list[HandLabel]:
    if not path.exists():
        return []
    labels: list[HandLabel] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            labels.append(HandLabel.model_validate_json(line))
        except Exception as exc:
            _log.warning("skipping malformed hand label %s:%d: %s", path, n, exc)
    return labels


def _write_labels(path: Path, labels: list[HandLabel]) -> None:
    _atomic_write(
        path, "\n".join(h.model_dump_json() for h in labels) + ("\n" if labels else "")
    )


def append_hand_label(path: Path, label: HandLabel) -> None:
    with _labels_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(label.model_dump_json() + "\n")


def upsert_hand_label(path: Path, label: HandLabel) -> None:
    """Replace any existing label with the same pair_id, or append if new, writing atomically."""
    with _labels_lock:
        existing = [h for h in load_hand_labels(path) if h.pair_id != label.pair_id]
        existing.append(label)
        _write_labels(path, existing)


def delete_hand_label(path: Path, pair_id: str) -> bool:
    """Remove any label matching pair_id. Returns True if a label was removed."""
    with _labels_lock:
        existing = load_hand_labels(path)
        filtered = [h for h in existing if h.pair_id != pair_id]
        if len(filtered) == len(existing):
            return False
        _write_labels(path, filtered)
        return True
