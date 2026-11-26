import pytest

from pipeline import extract
from pipeline.llm import LLMRefusal, ParseFailure, CallStats
from pipeline.registry import Registry
from tests.fakes import EXT, RoutedFakeLLM

PMID = "34666752"  # Decaris 2021, cached in data/raw
FUNDING = "The study design, and collection, analysis, and interpretation of data was funded by Pliant Therapeutics, Inc."
COI = "Employee of Pliant Therapeutics and holds shares in the company."


def claim(**over):
    c = {
        "statement": "Dual avb6/avb1 inhibition with PLN-74809 reduces COL1A1 mRNA in IPF lung slices.",
        "entities": [{"type": "drug", "source_label": "PLN-74809"},
                     {"type": "gene", "source_label": "COL1A1"}],
        "relation": "reduces", "direction": "down", "evidence_class": "perturbation_ex_vivo",
        "species": "human", "system": "precision-cut lung slices from IPF explants",
        "cohort_arms": [], "n_cells": None, "dataset_accession": [], "assay": "mRNA quantification",
        "comparator": "DMSO vehicle",
        "result": "54% reduction (P < 0.01)",
        "limitation": "ex vivo; RNA only",
        "figure": "Fig. 1A",
        "supporting_quote": "significantly reduced collagen type I alpha I (COL1A1) mRNA expression by 54% and 39%, respectively",
    }
    c.update(over)
    return c


def output(*claims, aliases=()):
    return {"claims": list(claims), "stated_aliases": list(aliases)}


PROV = {"funding_statement": FUNDING, "author_coi": COI}


@pytest.fixture(scope="module")
def ctx():
    return extract.paper_context(PMID)


def run(ctx, routes, **kw):
    fake = RoutedFakeLLM(routes)
    out = extract.run([ctx], fake, EXT, registry=Registry.load(), run_id="ext-test", write=False, **kw)
    out["fake"] = fake
    return out


def test_one_call_per_section_with_task_by_kind(ctx):
    out = run(ctx, {"results/1": output(claim()), "funding_coi": PROV})
    keys = [p["key"] for p in out["fake"].prompts]
    assert keys[0] == "funding_coi"
    assert {"abstract/1", "results/1", "figure_legends/1", "methods/1", "discussion/1"} <= set(keys)
    tasks = {c["chunk_id"]: c["task"] for c in out["manifest"]["calls"]}
    assert tasks["results/1"] == "claims" and tasks["methods/1"] == "aliases" and tasks["funding_coi"] == "provenance"
    # each call sees only its own section, never the whole paper
    res_prompt = next(p["user"] for p in out["fake"].prompts if p["key"] == "results/1")
    assert "Competing interests" not in res_prompt and len(res_prompt) < 20000


def test_good_claim_records_model_chunk_and_provenance(ctx):
    [r] = run(ctx, {"results/1": output(claim()), "funding_coi": PROV})["records"]
    assert r.source.pmid == PMID and r.source.doi == "10.1186/s12931-021-01863-0"
    assert r.extraction_model.id == EXT.id and r.extraction_model.family == "fam-a"
    assert r.supporting_quote_chunk.startswith("results/1#")
    assert r.provenance.funding_statement == FUNDING and r.provenance.sponsor_affiliated is True


def test_code_name_normalises_to_inn(ctx):
    [r] = run(ctx, {"results/1": output(claim())})["records"]
    drug = next(e for e in r.entities if e.type == "drug")
    assert drug.id == "drug:bexotegrast" and drug.source_label == "PLN-74809"


def test_quote_from_another_section_is_emptied(ctx):
    # a real sentence from Results, but returned for the figure-legend call: not in that section
    out = run(ctx, {"figure_legends/1": output(claim())})
    [r] = out["records"]
    assert r.supporting_quote is None and r.supporting_quote_chunk is None
    assert any("not verbatim in section figure_legends/1" in n for x in out["rejects"] for n in x.get("notes", []))


def test_fabricated_fields_are_emptied_not_kept(ctx):
    out = run(ctx, {"results/1": output(claim(
        supporting_quote="PLN-74809 abolished fibrosis in every patient",
        result="61% reduction (P = 0.003)", figure="Figure 9Z",
        cohort_arms=[{"label": "IPF", "role": "disease", "n_subjects": 1234, "n_samples": None}],
        dataset_accession=["GSE999999"])),
        "funding_coi": {"funding_statement": "Funded by a made-up foundation.", "author_coi": None}})
    [r] = out["records"]
    assert r.supporting_quote is None and r.result is None and r.source.figure is None
    assert r.cohort_n.arms[0].n_subjects is None and r.dataset_accession == []
    assert r.provenance.funding_statement is None


def test_same_claim_from_two_sections_kept_once(ctx):
    out = run(ctx, {"results/1": output(claim()), "abstract/1": output(claim(supporting_quote=None))})
    assert len(out["records"]) == 1


def test_parse_failure_and_refusal_are_counted_not_dropped(ctx):
    pf = ParseFailure("no valid JSON", CallStats(attempts=3, parse_failures=2, schema_failures=1), ["garbage"])
    out = run(ctx, {"results/1": pf, "figure_legends/1": LLMRefusal("content filter"), "abstract/1": output(claim(supporting_quote=None))})
    pm = out["manifest"]["parse_metrics"]
    assert pm["calls_failed_after_retries"] == 1 and pm["parse_failures"] == 2 and pm["schema_failures"] == 1
    assert pm["refusals"] == 1
    kinds = {r["kind"] for r in out["rejects"]}
    assert {"parse_failure", "refusal"} <= kinds
    assert next(r for r in out["rejects"] if r["kind"] == "parse_failure")["raw_first"] == "garbage"


def test_schema_invalid_claim_is_rejected_visibly(ctx):
    out = run(ctx, {"results/1": output(claim(entities=[{"type": "gene", "source_label": "Col1a1"}]))})
    assert out["records"] == [] and any(r["kind"] == "schema_invalid" for r in out["rejects"])
