import pytest

from pipeline import extract
from pipeline.llm import LLMRefusal
from pipeline.registry import Registry
from tests.fakes import FakeLLM

PMID = "34666752"  # Decaris 2021, cached in data/raw


def claim(**over):
    c = {
        "statement": "Dual avb6/avb1 inhibition with PLN-74809 reduces COL1A1 mRNA in IPF lung slices.",
        "entities": [{"type": "drug", "source_label": "PLN-74809"},
                     {"type": "gene", "source_label": "COL1A1"}],
        "relation": "reduces", "direction": "down", "evidence_class": "perturbation_ex_vivo",
        "species": "human", "system": "precision-cut lung slices from IPF explants",
        "cohort_arms": [], "n_cells": None, "dataset_accession": [], "assay": "qPCR",
        "comparator": "DMSO vehicle",
        "result": "54% reduction (P < 0.01)",
        "limitation": "ex vivo; RNA only",
        "figure": "Fig. 1A",
        "supporting_quote": "significantly reduced collagen type I alpha I (COL1A1) mRNA expression by 54% and 39%, respectively",
    }
    c.update(over)
    return c


def output(*claims, funding="The study design, and collection, analysis, and interpretation of data was funded by Pliant Therapeutics, Inc.", coi=None):
    return {"funding_statement": funding, "author_coi": coi, "claims": list(claims)}


@pytest.fixture(scope="module")
def ctx():
    return extract.paper_context(PMID)


def run(ctx, *responses, **kw):
    return extract.run([ctx], FakeLLM(responses), model="test-extractor", registry=Registry.load(),
                       run_id="ext-test", write=False, **kw)


def test_good_claim_passes_and_metadata_comes_from_cache(ctx):
    out = run(ctx, output(claim()))
    [r] = out["records"]
    assert r.source.pmid == PMID and r.source.doi == "10.1186/s12931-021-01863-0"
    assert r.source.figure == "Fig. 1A"
    assert r.supporting_quote and r.result == "54% reduction (P < 0.01)"
    assert r.verification_status == "unverified" and r.extraction_run_id == "ext-test"
    assert r.provenance.funding_statement.startswith("The study design")


def test_code_name_normalises_to_inn(ctx):
    [r] = run(ctx, output(claim()))["records"]
    drug = next(e for e in r.entities if e.type == "drug")
    assert drug.id == "drug:bexotegrast" and drug.source_label == "PLN-74809"


def test_fabricated_fields_are_emptied_not_kept(ctx):
    out = run(ctx, output(claim(
        supporting_quote="PLN-74809 abolished fibrosis in every patient",
        result="61% reduction (P = 0.003)",
        figure="Figure 9Z",
        cohort_arms=[{"label": "IPF", "role": "disease", "n_subjects": 1234, "n_samples": None}],
        dataset_accession=["GSE999999"],
    ), funding="Funded by a made-up foundation."))
    [r] = out["records"]
    assert r.supporting_quote is None
    assert r.result is None
    assert r.source.figure is None
    assert r.cohort_n.arms[0].n_subjects is None
    assert r.dataset_accession == []
    assert r.provenance.funding_statement is None
    notes = out["rejects"][0]["notes"]
    assert any("supporting_quote" in n for n in notes) and any("figure" in n for n in notes)


def test_multiple_claims_per_paper_including_null_result(ctx):
    null = claim(
        statement="Selective avb6 inhibition with 3G9 alone does not reduce COL1A1 mRNA in IPF lung slices.",
        entities=[{"type": "drug", "source_label": "3G9"}, {"type": "gene", "source_label": "COL1A1"}],
        direction="unchanged", relation="reduces", result=None,
        supporting_quote="Inhibition of αvβ6 alone with 3G9, or αvβ1 alone with Compound A, did not significantly reduce COL1A1 mRNA expression",
    )
    recs = run(ctx, output(claim(), null))["records"]
    assert len(recs) == 2 and {r.direction for r in recs} == {"down", "unchanged"}
    assert len({r.claim_id for r in recs}) == 2


def test_schema_invalid_claim_is_rejected_visibly(ctx):
    bad = claim(entities=[{"type": "gene", "source_label": "Col1a1"}])  # mouse case in a human claim
    out = run(ctx, output(bad))
    assert out["records"] == []
    assert out["rejects"][0]["kind"] == "schema_invalid"


def test_llm_refusal_recorded_not_dropped(ctx):
    out = run(ctx, LLMRefusal("model refused"))
    assert out["records"] == [] and out["rejects"][0]["kind"] == "llm_error"
