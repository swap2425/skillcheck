"""Hidden-test oracles: fail on stubs, pass on references, stay deterministic."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
MODULES = {
    "cache_ttl": "cache",
    "cron_matcher": "cron",
    "interval_merger": "intervals",
    "ledger_engine": "ledger",
    "rate_limiter": "limiter",
    "retry_queue": "queue_engine",
}
NAMES = sorted(MODULES)


def _run(tmp: Path, module_src: Path, hidden: Path) -> tuple[int, str]:
    shutil.copy2(module_src, tmp / module_src.name)
    shutil.copy2(hidden, tmp / "_test_hidden_eval.py")
    p = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "_test_hidden_eval.py"],
        cwd=tmp, capture_output=True, text=True, timeout=60,
    )
    return p.returncode, p.stdout + p.stderr


def _count(out: str, word: str) -> int:
    m = re.search(rf"(\d+) {word}", out)
    return int(m.group(1)) if m else 0


@pytest.mark.parametrize("name", NAMES)
def test_hidden_fails_on_stub(name: str, tmp_path: Path) -> None:
    hidden = FIXTURES / f"{name}_eval" / "test_hidden.py"
    n = len(re.findall(r"^def test_", hidden.read_text(), re.M))
    rc, out = _run(tmp_path, FIXTURES / name / f"{MODULES[name]}.py", hidden)
    assert rc != 0, out
    assert _count(out, "failed") == n and _count(out, "passed") == 0, out
    assert "ImportError" not in out and "ModuleNotFoundError" not in out and "errors" not in out.splitlines()[-1], out


@pytest.mark.parametrize("name", NAMES)
def test_hidden_passes_on_reference(name: str, tmp_path: Path) -> None:
    hidden = FIXTURES / f"{name}_eval" / "test_hidden.py"
    n = len(re.findall(r"^def test_", hidden.read_text(), re.M))
    rc, out = _run(tmp_path, FIXTURES / f"{name}_eval" / "reference" / f"{MODULES[name]}.py", hidden)
    assert rc == 0, out
    assert _count(out, "passed") == n and _count(out, "failed") == 0, out


@pytest.mark.parametrize("name", NAMES)
def test_hidden_is_deterministic(name: str) -> None:
    src = (FIXTURES / f"{name}_eval" / "test_hidden.py").read_text()
    banned = r"\b(random|time|uuid)\b|sleep|datetime\.(now|utcnow|today)|date\.today"
    assert not re.search(banned, src)
