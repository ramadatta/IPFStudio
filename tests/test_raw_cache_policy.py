"""Size policy for data/raw/ (see CLAUDE.md "Raw cache policy")."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
MAX_FILE_BYTES = 25 * 1024 * 1024      # one source document
MAX_TOTAL_BYTES = 1024 * 1024 * 1024   # whole cache; revisit storage before raising
ALLOWED_TOP = {"papers", "trials", "url", "search"}


def _files():
    return [p for p in RAW.rglob("*") if p.is_file()] if RAW.exists() else []


def test_no_file_over_cap():
    big = [(str(p.relative_to(ROOT)), p.stat().st_size) for p in _files() if p.stat().st_size > MAX_FILE_BYTES]
    assert not big, f"raw files over {MAX_FILE_BYTES} bytes: {big}"


def test_total_under_cap():
    total = sum(p.stat().st_size for p in _files())
    assert total <= MAX_TOTAL_BYTES, f"data/raw is {total} bytes (cap {MAX_TOTAL_BYTES})"


def test_every_cached_source_has_a_meta_sidecar():
    content = [p for p in _files() if not p.name.endswith(".meta.json") and p.name != "paper.json"]
    missing = [str(p.relative_to(ROOT)) for p in content if not p.with_name(p.name + ".meta.json").exists()]
    assert not missing, f"cached files without provenance sidecar: {missing}"


def test_only_known_layout():
    tops = {p.relative_to(RAW).parts[0] for p in _files()}
    assert tops <= ALLOWED_TOP, f"unexpected data/raw subdirectories: {tops - ALLOWED_TOP}"


LLM_CACHE = ROOT / "data" / "llm_cache"
MAX_LLM_CACHE_BYTES = 200 * 1024 * 1024


def test_llm_cache_under_cap():
    total = sum(p.stat().st_size for p in LLM_CACHE.rglob("*") if p.is_file()) if LLM_CACHE.exists() else 0
    assert total <= MAX_LLM_CACHE_BYTES, f"data/llm_cache is {total} bytes (cap {MAX_LLM_CACHE_BYTES})"
