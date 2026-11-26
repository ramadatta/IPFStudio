from datetime import date

import pytest

from eval import verifier_audit as va
from pipeline.llm import LLMError, ModelSpec
from schema.models import ClaimRecord
from tests.fakes import AUD, EXT, VER, FakeLLM
from tests.test_verify import draft, verdict  # noqa: F401  (fixture)


def primary(d, status, run="ver-p"):
    upd = {"verification_status": status, "verification_reason": "r", "verification_run_id": run,
           "verification_model": VER.ref(), "verified_on": date.today() if status == "verified" else None}
    return ClaimRecord.model_validate({**d.model_dump(), **upd})


@pytest.mark.parametrize("bad", [
    ModelSpec("audit", "fake", "fam-a-other", "fam-a"),   # extractor's family
    ModelSpec("audit", "fake", "fam-b-other", "fam-b"),   # primary verifier's family
    ModelSpec("audit", "fake", VER.id, "fam-z"),          # primary verifier itself
])
def test_audit_refuses_shared_model_or_family(draft, bad):
    with pytest.raises(LLMError):
        va.run([draft], [primary(draft, "verified")], FakeLLM([verdict()]), bad, n=1, primary=VER)


def test_audit_reports_disagreement(draft):
    res = va.run([draft], [primary(draft, "verified")], FakeLLM([verdict(verdict="not_found")]), AUD, n=1, primary=VER)
    assert res["disagreement_rate"] == 1.0 and res["primary_verified_audit_not"] == 1
    assert res["matrix_primary_to_audit"] == {"verified->failed": 1}
    assert res["audited"][0]["verification_model"]["family"] == "fam-c"
    assert "parse_metrics" in res


def test_stratified_sample_covers_statuses(draft):
    recs = [primary(draft.model_copy(update={"claim_id": f"c-{i}"}), s)
            for i, s in enumerate(["verified"] * 30 + ["failed"] * 3 + ["unverified"] * 2)]
    got = va.stratified_sample(recs, 20, seed=1)
    assert len(got) == 20 and {r.verification_status for r in got} == {"verified", "failed", "unverified"}
    assert [r.claim_id for r in got] == [r.claim_id for r in va.stratified_sample(recs, 20, seed=1)]
