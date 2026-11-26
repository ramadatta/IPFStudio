import json
from datetime import date

import pytest

from eval import verifier_audit as va
from pipeline import verify
from pipeline.llm import LLMError
from tests.fakes import FakeLLM
from tests.test_verify import SUPPORT_QUOTE, draft, verdict  # noqa: F401  (fixture)


def primary(d, status, run="ver-p"):
    upd = {"verification_status": status, "verification_reason": "r", "verification_run_id": run,
           "verified_on": date.today() if status == "verified" else None}
    return d.model_copy(update=upd)


@pytest.fixture
def runs(tmp_path, monkeypatch):
    monkeypatch.setattr(verify, "RUNS", tmp_path)
    (tmp_path / "ext-test.json").write_text(json.dumps({"model": "opus", "served_models": ["opus"]}))
    (tmp_path / "ver-p.json").write_text(json.dumps({"model": "sonnet", "served_models": ["sonnet"]}))
    return tmp_path


def test_audit_refuses_extractor_or_primary_model(draft, runs):
    ev = [primary(draft, "verified")]
    for bad in ("opus", "sonnet"):
        with pytest.raises(LLMError, match="also the extractor or primary verifier"):
            va.run([draft], ev, FakeLLM([verdict()]), bad, n=1)


def test_audit_reports_disagreement(draft, runs):
    ev = [primary(draft, "verified")]
    res = va.run([draft], ev, FakeLLM([verdict(verdict="not_found")]), "fable", n=1)
    assert res["disagreement_rate"] == 1.0
    assert res["primary_verified_audit_not"] == 1
    assert res["matrix_primary_to_audit"] == {"verified->failed": 1}


def test_stratified_sample_covers_statuses(draft):
    recs = [primary(draft.model_copy(update={"claim_id": f"c-{i}"}), s)
            for i, s in enumerate(["verified"] * 30 + ["failed"] * 3 + ["unverified"] * 2)]
    got = va.stratified_sample(recs, 20, seed=1)
    statuses = {r.verification_status for r in got}
    assert len(got) == 20 and statuses == {"verified", "failed", "unverified"}
    assert [r.claim_id for r in got] == [r.claim_id for r in va.stratified_sample(recs, 20, seed=1)]
