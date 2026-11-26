"""Full cycle on real cached sources with fake models: extract -> verify -> report -> metrics."""

import json

import pytest

from eval import metrics
from pipeline import extract, run_report, verify
from pipeline.llm import LLMRefusal
from pipeline.registry import Registry
from tests.fakes import EXT, VER, FakeLLM, RoutedFakeLLM
from tests.test_extract import PROV, claim, output


@pytest.fixture
def paths(tmp_path, monkeypatch):
    for mod, attr in [(extract, "DRAFTS"), (extract, "RUNS"), (verify, "RUNS"), (run_report, "RUNS"),
                      (run_report, "DRAFTS")]:
        monkeypatch.setattr(mod, attr, tmp_path / attr.lower())
    monkeypatch.setattr(verify, "EVIDENCE", tmp_path / "evidence.jsonl")
    monkeypatch.setattr(verify, "ALIASES", tmp_path / "aliases.jsonl")
    monkeypatch.setattr(run_report, "ROOT", tmp_path.parent / tmp_path.name)
    (tmp_path / "data").mkdir()
    return tmp_path


def test_full_cycle(paths, monkeypatch):
    ctx = extract.paper_context("34666752")
    null = claim(statement="3G9 alone does not reduce COL1A1 mRNA in IPF lung slices.",
                 entities=[{"type": "drug", "source_label": "3G9"}, {"type": "gene", "source_label": "COL1A1"}],
                 direction="unchanged", result=None,
                 supporting_quote="did not significantly reduce COL1A1 mRNA expression in PCLSs from the same individuals")
    ext = extract.run([ctx], RoutedFakeLLM({"results/1": output(claim(), null), "funding_coi": PROV}), EXT,
                      registry=Registry.load())
    run_id = ext["manifest"]["run_id"]
    assert ext["manifest"]["source_keys"] == ["pmid:34666752"]

    good = {"verdict": "supported", "quotes": ["significantly reduced collagen type I alpha I (COL1A1) mRNA expression by 54%"],
            "location": None, "species_in_source": "human", "direction_in_source": "down",
            "is_own_data": True, "reason": "ok"}
    ver = verify.run(ext["records"], FakeLLM([good, LLMRefusal("content filter on fam-b-verifier")]), VER)
    statuses = sorted(r.verification_status for r in ver["records"])
    assert statuses == ["unverified", "verified"]

    # the report reads the files written above
    monkeypatch.setattr(run_report, "ROOT", paths)
    (paths / "data" / "evidence.jsonl").write_text(verify.EVIDENCE.read_text())
    md = run_report.build(run_id, ver["manifest"]["run_id"])
    assert "verified: **1**" in md and "refusal" in md

    entries, sources = metrics.load_gold()
    r = metrics.evaluate(ext["records"], ver["records"], entries, sources, {"pmid:34666752"})
    assert r["before_verification"] is None  # no reviewed gold yet: nothing is scored
    assert r["verification_status_counts"] == {"verified": 1, "unverified": 1}
