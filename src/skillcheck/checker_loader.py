"""Project-root-resolved loader for isolated per-skill trace checkers."""

from __future__ import annotations

import hashlib
import importlib.util
import logging
import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import yaml

from skillcheck.models import NormalizedEvent, RunResult, TraceScore

_VALID_CHECKER_NAME = re.compile(r"^[a-zA-Z0-9_-]+$")
_CHECKER_CACHE: dict[tuple[Path, int], LoadedChecker] = {}
_LOCK = threading.RLock()  # guards _CHECKER_CACHE and the sys.modules registration
_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class LoadedChecker:
    id: str
    label: str
    scoring_note: str
    path: Path
    sample_events: list[Any]
    score_trace: Callable[[list[NormalizedEvent], RunResult], TraceScore]


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def resolve_checkers_dir(base_path: Path | None = None) -> Path | None:
    """Resolve the checkers/ directory relative to a suite/cases path or the project root."""
    candidates: list[Path] = []
    if base_path is not None:
        bp = base_path.resolve()
        if bp.name == "checkers":
            candidates.append(bp)
        candidates.append(bp / "checkers")
        candidates.append(bp.parent / "checkers")
    candidates.append(_repo_root() / "checkers")

    for cand in candidates:
        if cand.is_dir():
            return cand.resolve()
    return None


def _explicit_dir(checkers_dir: Path) -> Path:
    """An explicitly given checkers dir is used as-is: no searching elsewhere."""
    if not checkers_dir.is_dir():
        raise FileNotFoundError(f"Checkers directory not found: {checkers_dir}")
    return checkers_dir.resolve()


def list_checker_names(checkers_dir: Path | None = None) -> list[str]:
    """Return sorted checker names discovered under checkers_dir."""
    cdir = _explicit_dir(checkers_dir) if checkers_dir is not None else resolve_checkers_dir()
    if cdir is None or not cdir.is_dir():
        return []
    return sorted(
        p.stem for p in cdir.glob("*.py") if p.is_file() and not p.name.startswith("_")
    )


def load_checker(checker_name: str, checkers_dir: Path | None = None) -> LoadedChecker:
    """Load an isolated checker module from checkers/<checker_name>.py via importlib."""
    if not _VALID_CHECKER_NAME.fullmatch(checker_name):
        raise ValueError(f"Invalid checker name {checker_name!r}")

    cdir = _explicit_dir(checkers_dir) if checkers_dir is not None else resolve_checkers_dir()
    if cdir is None:
        raise FileNotFoundError(f"Could not locate checkers/ directory for {checker_name!r}")

    file_path = (cdir / f"{checker_name}.py").resolve()
    if not file_path.is_file() or not file_path.is_relative_to(cdir):
        raise FileNotFoundError(f"Checker not found: {file_path}")

    cache_key = (file_path, file_path.stat().st_mtime_ns)
    with _LOCK:
        cached = _CHECKER_CACHE.get(cache_key)
        if cached is not None:
            return cached
        loaded = _import_checker(file_path)
        _CHECKER_CACHE[cache_key] = loaded
        return loaded


def _import_checker(file_path: Path) -> LoadedChecker:
    # Hash the full path: "a-b.py" and "a_b.py" (or same name in two dirs) must not share a module.
    digest = hashlib.sha1(str(file_path).encode()).hexdigest()[:12]
    mod_name = f"skillcheck_user_checker_{re.sub(r'[^0-9a-zA-Z_]', '_', file_path.stem)}_{digest}"
    spec = importlib.util.spec_from_file_location(mod_name, file_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Failed to create module spec for {file_path}")
    module = importlib.util.module_from_spec(spec)
    # Register before exec: dataclasses with string annotations look the module up in sys.modules.
    sys.modules[mod_name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(mod_name, None)
        raise

    meta = getattr(module, "CHECKER_META", None)
    score_fn = getattr(module, "score_trace", None)
    sample_events = getattr(module, "SAMPLE_EVENTS", [])
    if not isinstance(meta, dict):
        raise ValueError(f"Checker {file_path} missing CHECKER_META dict")
    for key in ("id", "label", "scoring_note"):
        val = meta.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"Checker {file_path} CHECKER_META[{key!r}] must be a non-empty string")
    if not callable(score_fn):
        raise ValueError(f"Checker {file_path} missing callable score_trace(events, result)")

    return LoadedChecker(
        id=meta["id"].strip(),
        label=meta["label"].strip(),
        scoring_note=meta["scoring_note"].strip(),
        path=file_path,
        sample_events=list(sample_events) if isinstance(sample_events, (list, tuple)) else [],
        score_trace=score_fn,
    )


def resolve_suite_checker(
    cases_dir: Path | None,
    outcome_artifact: str,
    checkers_dir: Path | None = None,
) -> LoadedChecker | None:
    """Find the checker declared for outcome_artifact in *.outcomes.yaml, if any."""
    if not outcome_artifact:
        return None

    c_root = cases_dir if (cases_dir is not None and cases_dir.is_dir()) else (_repo_root() / "cases")
    if not c_root.is_dir():
        return None

    targets = {p.strip() for p in outcome_artifact.split(",") if p.strip()}
    for ypath in sorted(c_root.glob("*.outcomes.yaml")):
        try:
            data = yaml.safe_load(ypath.read_text(encoding="utf-8")) or {}
        except Exception as exc:
            _log.warning("Skipping malformed suite file %s: %s", ypath, exc)
            continue
        if not isinstance(data, dict):
            _log.warning("Skipping suite file %s: top level is not a mapping", ypath)
            continue
        art_name = str((data.get("artifact") or {}).get("name", "")).strip()
        rule_name = str((data.get("rule_variant") or {}).get("name", "")).strip()
        if targets and (art_name in targets or rule_name in targets):
            checker_name = str(data.get("checker") or "").strip()
            if not checker_name:
                return None
            return load_checker(checker_name, checkers_dir or resolve_checkers_dir(c_root))
    return None
