"""Guard: the test suite must never modify real project data."""

import hashlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WATCHED = ["data", "eval/gold", "eval/reports", "eval/audits", "README.md", "schema"]


def _snapshot() -> dict[str, str]:
    snap = {}
    for w in WATCHED:
        p = ROOT / w
        files = [p] if p.is_file() else (sorted(x for x in p.rglob("*") if x.is_file()) if p.exists() else [])
        for f in files:
            if "__pycache__" in f.parts or f.suffix == ".duckdb":
                continue
            snap[str(f.relative_to(ROOT))] = hashlib.sha256(f.read_bytes()).hexdigest()
    return snap


@pytest.fixture(scope="session", autouse=True)
def project_data_untouched():
    before = _snapshot()
    yield
    after = _snapshot()
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    assert not changed, f"tests modified real project files: {changed}"
