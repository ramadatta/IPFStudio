import json

import pytest

from pipeline import extract, verify
from pipeline.llm import CallStats, LLMError, LLMRefusal, ModelSpec, ParseFailure
from pipeline.registry import Registry
from tests.fakes import EXT, VER, FakeLLM, RoutedFakeLLM
from tests.test_extract import PMID, PROV, claim, output

GOOD_QUOTE = "did not significantly reduce COL1A1 mRNA expression in PCLSs from the same individuals"
SUPPORT_QUOTE = "significantly reduced collagen type I alpha I (COL1A1) mRNA expression by 54% and 39%, respectively"


@pytest.fixture(scope="module")
def draft():
    ctx = extract.paper_context(PMID)
    out = extract.run([ctx], RoutedFakeLLM({"results/1": output(claim()), "funding_coi": PROV}), EXT,
                      registry=Registry.load(), run_id="ext-test", write=False)
    return out["records"][0]


def verdict(**over):
    v = {"verdict": "supported", "quotes": [SUPPORT_QUOTE], "location": "Results, Fig. 1A",
         "species_in_source": "human", "direction_in_source": "down", "is_own_data": True,
         "reason": "results text reports 54% reduction"}
    v.update(over)
    return v


def run(draft, *responses, served=None, model=VER):
    fake = FakeLLM(responses, served_model=served)
    res = verify.run([draft], fake, model, run_id="ver-test", write=False)
    return res["records"][0], fake, res["manifest"]


# ---- the separation ------------------------------------------------------------
def test_verifier_never_sees_extraction_fields(draft):
    _, fake, _ = run(draft, verdict())
    p = fake.prompts[0]
    shown = p["user"] + p["system"] + (p["cached_context"] or "")
    # the document legitimately contains the quote text; what must not leak is the extraction
    for leaked in [draft.result, draft.limitation, draft.comparator, draft.system, draft.supporting_quote_chunk,
                   "ext-test", EXT.id]:
        assert leaked and leaked not in shown, f"leaked into verifier prompt: {leaked!r}"
    card = json.loads(p["user"].split("Claim to check:\n", 1)[1])
    assert set(card) == set(verify.CARD_FIELDS) | {"entities"}
    assert "supporting_quote" not in p["user"]


def test_chunks_chosen_from_card_not_from_extraction_chunk(draft):
    moved = draft.model_copy(update={"supporting_quote_chunk": "discussion/1#bogus"})
    _, f1, _ = run(draft, verdict())
    _, f2, _ = run(moved, verdict())
    assert f1.prompts[0]["cached_context"] == f2.prompts[0]["cached_context"]
    assert 'id="funding_coi' not in f1.prompts[0]["cached_context"]


def test_not_found_widens_to_next_window(draft, monkeypatch):
    monkeypatch.setenv("IPF_VERIFY_CONTEXT_CHARS", "9000")
    rec, fake, _ = run(draft, verdict(verdict="not_found"), verdict(verdict="not_found"), verdict())
    assert len(fake.prompts) == 3 and rec.verification_status == "verified"
    assert len(rec.verification_chunks) >= 3


def test_records_verification_model(draft):
    rec, _, _ = run(draft, verdict())
    assert rec.verification_model.id == VER.id and rec.verification_model.family == "fam-b"


@pytest.mark.parametrize("bad,match", [
    (ModelSpec("verify", "fake", EXT.id, "fam-z"), "is the extraction model"),
    (ModelSpec("verify", "fake", "fam-a-small", "FAM-A"), "same family"),
])
def test_same_model_or_family_refused(draft, bad, match):
    with pytest.raises(LLMError, match=match):
        verify.run([draft], FakeLLM([verdict()]), bad, write=False)


def test_served_model_equal_to_extractor_is_unverified(draft):
    rec, _, _ = run(draft, verdict(), served=EXT.id)
    assert rec.verification_status == "unverified" and "extraction model" in rec.verification_reason


# ---- status mapping ------------------------------------------------------------
def test_supported_with_located_quote_is_verified(draft):
    rec, _, _ = run(draft, verdict())
    assert rec.verification_status == "verified" and rec.verified_on and rec.verification_run_id == "ver-test"
    assert rec.supporting_quote == draft.supporting_quote


def test_invented_verifier_quote_is_unverified(draft):
    rec, _, _ = run(draft, verdict(quotes=["PLN-74809 cured fibrosis"]))
    assert rec.verification_status == "unverified"
    assert "quote check failed (not_in_source)" in rec.verification_reason


@pytest.mark.parametrize("over,status", [
    ({"verdict": "not_found"}, "failed"),
    ({"is_own_data": False}, "failed"),
    ({"verdict": "contradicted", "quotes": [GOOD_QUOTE]}, "conflicting"),
    ({"verdict": "partially_supported"}, "conflicting"),
    ({"species_in_source": "mouse"}, "conflicting"),
    ({"direction_in_source": "unchanged"}, "conflicting"),
])
def test_status_mapping(draft, over, status):
    rec, _, _ = run(draft, verdict(**over))
    assert rec.verification_status == status and rec.verification_reason


def test_refusal_and_parse_failure_are_unverified_and_counted(draft):
    rec, _, m = run(draft, LLMRefusal("content filter"))
    assert rec.verification_status == "unverified" and "refusal" in rec.verification_reason
    assert m["parse_metrics"]["refusals"] == 1
    pf = ParseFailure("x", CallStats(attempts=3, parse_failures=3), ["junk"] * 3)
    rec, _, m = run(draft, pf)
    assert rec.verification_status == "unverified" and "unparseable after 3 attempts" in rec.verification_reason
    assert m["parse_metrics"]["calls_failed_after_retries"] == 1 and m["parse_metrics"]["parse_failures"] == 3


def test_retracted_source_never_verified(draft):
    d = draft.model_copy(update={"source": draft.source.model_copy(update={"retracted": True})})
    rec, _, _ = run(d, verdict())
    assert rec.verification_status == "conflicting" and "retracted" in rec.verification_reason


def test_changed_source_bytes_are_unverified(draft):
    d = draft.model_copy(update={"source": draft.source.model_copy(update={"content_sha256": "0" * 64})})
    rec, fake, _ = run(d, verdict())
    assert rec.verification_status == "unverified" and "sha256" in rec.verification_reason
    assert fake.prompts == []


def test_missing_extractor_quote_filled_from_verifier(draft):
    d = draft.model_copy(update={"supporting_quote": None, "supporting_quote_chunk": None})
    rec, _, _ = run(d, verdict())
    assert rec.verification_status == "verified" and rec.supporting_quote == SUPPORT_QUOTE
    assert rec.supporting_quote_chunk.startswith("results/1#")


def test_merge_replaces_by_claim_id(draft, tmp_path):
    p = tmp_path / "e.jsonl"
    verify.merge_into_evidence([draft], p)
    verify.merge_into_evidence([draft], p)
    assert len(p.read_text().splitlines()) == 1


# ---- quote check and correction retry --------------------------------------------
LONG_QUOTE = ("Following a 7-day incubation, dual αvβ6/αvβ1 inhibitor, PLN-74809, or a combination of "
              "αvβ6-inhibiting antibody, 3G9, and αvβ1-small-molecule inhibitor, Compound A, significantly reduced "
              "collagen type I alpha I (COL1A1) mRNA expression by 54% and 39%, respectively")
STITCHED = "dual αvβ6/αvβ1 inhibitor, PLN-74809 ... significantly reduced collagen type I alpha I (COL1A1)"
ALTERED = "PLN-74809 significantly reduced COL1A1 mRNA expression by 54% (P < 0.001)"


@pytest.fixture(scope="module")
def text(draft):
    return verify.load_source_text(draft).text


def test_quote_problem_causes(text):
    from pipeline.text import quote_in_text
    assert quote_in_text(LONG_QUOTE, text) and len(LONG_QUOTE.split()) > verify.MAX_QUOTE_WORDS
    assert verify.quote_problem(SUPPORT_QUOTE, text) is None
    assert verify.quote_problem(LONG_QUOTE, text) == "over_length"
    assert verify.quote_problem(STITCHED, text) == "ellipsis_stitched"
    assert verify.quote_problem(STITCHED.replace("...", "\u2026"), text) == "ellipsis_stitched"
    assert verify.quote_problem(ALTERED, text) == "not_in_source"
    assert verify.quote_check([], text) == ([], [{"index": 0, "kind": "no_quotes", "words": 0, "quote": ""}])


def test_matching_is_not_relaxed(text):
    """Every fragment of STITCHED is verbatim, yet the stitched quote is never usable."""
    assert verify.quote_check([STITCHED, LONG_QUOTE], text)[0] == []


@pytest.mark.parametrize("bad,kind", [([LONG_QUOTE], "over_length"), ([STITCHED], "ellipsis_stitched"),
                                      ([ALTERED], "not_in_source"), ([], "no_quotes")])
def test_honest_reason_per_cause_after_one_retry(draft, bad, kind):
    rec, fake, m = run(draft, verdict(quotes=bad))  # the fake repeats: the retry fails the same way
    assert len(fake.prompts) == 2, "exactly one correction retry"
    assert rec.verification_status == "unverified"
    assert f"verifier quote check failed ({kind})" in rec.verification_reason
    assert "after one quote-correction retry" in rec.verification_reason
    qm = m["quote_metrics"]
    assert qm["correction_retries"] == 1 and qm["resolved_by_retry"] == 0
    assert qm["still_without_usable_quote_by_kind"] == {kind: 1}


def test_worst_cause_names_the_reason(draft):
    rec, _, m = run(draft, verdict(quotes=[LONG_QUOTE, ALTERED, STITCHED]))
    assert "quote check failed (not_in_source)" in rec.verification_reason
    assert m["quote_metrics"]["quotes_failed_first_pass_by_kind"] == {
        "over_length": 1, "not_in_source": 1, "ellipsis_stitched": 1}


def test_retry_that_fixes_the_quote_is_decided_normally(draft):
    rec, fake, m = run(draft, verdict(quotes=[LONG_QUOTE]), verdict())
    assert len(fake.prompts) == 2 and rec.verification_status == "verified"
    assert rec.verification_reason.endswith("(after one quote-correction retry)")
    assert m["quote_metrics"]["resolved_by_retry"] == 1
    assert m["calls"][0]["quote_retry"]["problems_before"] == ["over_length"]


def test_retry_verdict_change_is_used_and_recorded(draft):
    rec, _, m = run(draft, verdict(quotes=[STITCHED]), verdict(verdict="contradicted", quotes=[GOOD_QUOTE]))
    assert rec.verification_status == "conflicting"
    r = m["calls"][0]["quote_retry"]
    assert (r["verdict_before"], r["verdict_after"], r["resolved"]) == ("supported", "contradicted", True)


def test_no_retry_when_any_quote_is_usable(draft):
    rec, fake, m = run(draft, verdict(quotes=[LONG_QUOTE, SUPPORT_QUOTE]))
    assert len(fake.prompts) == 1 and rec.verification_status == "verified"
    assert m["quote_metrics"]["correction_retries"] == 0
    assert m["quote_metrics"]["quotes_failed_first_pass_by_kind"] == {"over_length": 1}


def test_retry_is_blind_and_uses_the_same_excerpts(draft, monkeypatch):
    monkeypatch.setenv("IPF_VERIFY_CONTEXT_CHARS", "9000")
    _, fake, _ = run(draft, verdict(verdict="not_found"), verdict(quotes=[LONG_QUOTE]), verdict())
    first, second, retry = fake.prompts
    assert retry["cached_context"] == second["cached_context"] != first["cached_context"]
    assert retry["user"].startswith(second["user"]) and LONG_QUOTE in retry["user"]
    assert retry["system"] == second["system"]
    added = retry["user"][len(second["user"]):].replace(LONG_QUOTE, "")  # minus the verifier's own echoed quote
    for leaked in [draft.supporting_quote, draft.result, draft.limitation, draft.comparator,
                   draft.supporting_quote_chunk, "supporting_quote", "ext-test", EXT.id]:
        assert leaked not in added, f"leaked into retry prompt: {leaked!r}"


def test_retry_error_keeps_first_reason_and_is_counted(draft):
    rec, _, m = run(draft, verdict(quotes=[LONG_QUOTE]), LLMRefusal("content filter"))
    assert rec.verification_status == "unverified"
    assert "quote check failed (over_length)" in rec.verification_reason
    assert "quote-correction retry failed (LLMRefusal)" in rec.verification_reason
    assert m["quote_metrics"]["retry_errors"] == 1


def test_retry_served_by_extractor_is_not_used(draft):
    class Swap(FakeLLM):
        def complete_json(self, **kw):
            res = super().complete_json(**kw)
            if len(self.prompts) == 2:
                res.served_model = EXT.id
            return res
    fake = Swap([verdict(quotes=[LONG_QUOTE]), verdict()])
    rec = verify.run([draft], fake, VER, run_id="ver-test", write=False)["records"][0]
    assert rec.verification_status == "unverified" and "extraction model" in rec.verification_reason


def test_prompt_forbids_ellipsis_and_states_cap():
    for p in (verify.SYSTEM, verify.ALIAS_SYSTEM):
        assert "ONE contiguous span" in p and f"at most {verify.MAX_QUOTE_WORDS} words" in p and '"..."' in p
