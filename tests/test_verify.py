import json

import pytest

from pipeline import extract, verify
from pipeline.llm import LLMError, LLMRefusal
from pipeline.registry import Registry
from tests.fakes import FakeLLM
from tests.test_extract import PMID, claim, output

GOOD_QUOTE = "did not significantly reduce COL1A1 mRNA expression in PCLSs from the same individuals"
SUPPORT_QUOTE = "significantly reduced collagen type I alpha I (COL1A1) mRNA expression by 54% and 39%, respectively"


@pytest.fixture(scope="module")
def draft():
    ctx = extract.paper_context(PMID)
    out = extract.run([ctx], FakeLLM([output(claim())]), model="test-extractor",
                      registry=Registry.load(), run_id="ext-test", write=False)
    return out["records"][0]


def verdict(**over):
    v = {"verdict": "supported", "quotes": [SUPPORT_QUOTE], "location": "Results, Fig. 1A",
         "species_in_source": "human", "direction_in_source": "down", "is_own_data": True,
         "reason": "results text reports 54% reduction"}
    v.update(over)
    return v


def run(draft, *responses, served=None):
    fake = FakeLLM(responses, served_model=served)
    res = verify.run([draft], fake, model="test-verifier", run_id="ver-test", write=False)
    return res["records"][0], fake


# ---- the separation ------------------------------------------------------------
def test_verifier_never_sees_extraction_fields(draft):
    _, fake = run(draft, verdict())
    prompt = fake.prompts[0]
    shown = prompt["user"] + prompt["system"]
    for leaked in [draft.supporting_quote, draft.result, draft.limitation, draft.source.figure,
                   draft.comparator, draft.system, "ext-test", "test-extractor"]:
        assert leaked and leaked not in shown, f"leaked into verifier prompt: {leaked!r}"
    card = json.loads(prompt["user"].split("Claim to check:\n", 1)[1])
    assert set(card) == set(verify.CARD_FIELDS) | {"entities"}
    # The document is supplied, but as a separate cached block, not as the extraction.
    assert "54%" in prompt["cached_context"]


def test_same_model_refused(draft, monkeypatch, tmp_path):
    monkeypatch.setattr(verify, "RUNS", tmp_path)
    (tmp_path / "ext-test.json").write_text(json.dumps({"model": "m1", "served_models": ["m1"]}))
    with pytest.raises(LLMError, match="must differ"):
        verify.run([draft], FakeLLM([verdict()]), model="m1", write=False)


def test_served_model_equal_to_extractor_is_unverified(draft, monkeypatch, tmp_path):
    monkeypatch.setattr(verify, "RUNS", tmp_path)
    (tmp_path / "ext-test.json").write_text(json.dumps({"model": "m1", "served_models": ["m1"]}))
    fake = FakeLLM([verdict()], served_model="m1")
    rec = verify.run([draft], fake, model="m2", write=False)["records"][0]
    assert rec.verification_status == "unverified" and "extraction model" in rec.verification_reason


# ---- status mapping ------------------------------------------------------------
def test_supported_with_located_quote_is_verified(draft):
    rec, _ = run(draft, verdict())
    assert rec.verification_status == "verified"
    assert rec.verified_on and rec.verification_run_id == "ver-test"
    assert rec.supporting_quote == draft.supporting_quote


def test_invented_verifier_quote_is_unverified(draft):
    rec, _ = run(draft, verdict(quotes=["PLN-74809 cured fibrosis"]))
    assert rec.verification_status == "unverified" and "not found verbatim" in rec.verification_reason


@pytest.mark.parametrize("over,status", [
    ({"verdict": "not_found"}, "failed"),
    ({"is_own_data": False}, "failed"),
    ({"verdict": "contradicted", "quotes": [GOOD_QUOTE]}, "conflicting"),
    ({"verdict": "partially_supported"}, "conflicting"),
    ({"species_in_source": "mouse"}, "conflicting"),
    ({"direction_in_source": "unchanged"}, "conflicting"),
])
def test_status_mapping(draft, over, status):
    rec, _ = run(draft, verdict(**over))
    assert rec.verification_status == status and rec.verification_reason


def test_refusal_is_unverified_not_dropped(draft):
    rec, _ = run(draft, LLMRefusal("model refused (category=bio)"))
    assert rec.verification_status == "unverified" and "refused" in rec.verification_reason


def test_retracted_source_never_verified(draft):
    d = draft.model_copy(update={"source": draft.source.model_copy(update={"retracted": True})})
    rec, _ = run(d, verdict())
    assert rec.verification_status == "conflicting" and "retracted" in rec.verification_reason


def test_changed_source_bytes_are_unverified(draft):
    d = draft.model_copy(update={"source": draft.source.model_copy(update={"content_sha256": "0" * 64})})
    rec, fake = run(d, verdict())
    assert rec.verification_status == "unverified" and "sha256" in rec.verification_reason
    assert fake.prompts == []  # never asked the model


def test_missing_extractor_quote_filled_from_verifier(draft):
    d = draft.model_copy(update={"supporting_quote": None})
    rec, _ = run(d, verdict())
    assert rec.verification_status == "verified" and rec.supporting_quote == SUPPORT_QUOTE


def test_merge_replaces_by_claim_id(draft, tmp_path):
    p = tmp_path / "e.jsonl"
    verify.merge_into_evidence([draft], p)
    verify.merge_into_evidence([draft], p)
    assert len(p.read_text().splitlines()) == 1
