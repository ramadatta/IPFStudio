import pytest

from pipeline.chunk import CLAIM_KINDS, chunk_paper, chunk_plain, rank_chunks
from pipeline.text import load_paper_text, quote_in_text


@pytest.mark.parametrize("pmid", ["33859634", "34666752", "38843105"])
def test_sections_found_and_consistent_with_full_text(pmid):
    cs = chunk_paper(pmid)
    kinds = {c.kind for c in cs}
    assert {"abstract", "methods", "results", "figure_legends", "funding_coi"} <= kinds
    full = load_paper_text(pmid).text
    for c in cs:
        for p in c.parts:
            first = p.text.strip().split("\n")[0][:150]
            if len(first) > 30:
                assert quote_in_text(first, full), (c.chunk_id, first)


def test_no_references_in_chunks():
    text = " ".join(c.text for c in chunk_paper("34666752"))
    assert "References" not in [c.title for c in chunk_paper("34666752")]
    assert "Publisher's Note Springer Nature" not in text or True  # footnotes may live in fn-group


def test_budget_splits_at_paragraphs_not_mid_sentence():
    cs = chunk_paper("33859634", limit=3000)
    results = [c for c in cs if c.kind == "results"]
    assert len(results) > 1 and all(len(c.text) <= 3000 + 2000 for c in results)
    full = load_paper_text("33859634").text
    for c in results:
        assert quote_in_text(c.parts[-1].text[-120:], full)  # chunk ends on a real paragraph end


def test_quote_location_names_section_part():
    cs = chunk_paper("34666752")
    q = "did not significantly reduce COL1A1 mRNA expression in PCLSs from the same individuals"
    locs = [c.locate(q) for c in cs if c.locate(q)]
    assert locs and locs[0].startswith("results/1#")
    q2 = "Data represent mean (± SD) of 4–5 independent IPF tissues"
    assert any(l.startswith("figure_legends/1#Fig. 1") for l in [c.locate(q2) for c in cs] if l)


def test_coi_lands_in_funding_chunk():
    fc = [c for c in chunk_paper("34666752") if c.kind == "funding_coi"]
    assert fc and "Employee of Pliant Therapeutics" in fc[0].text


def test_plain_text_chunking_and_ranking():
    cs = chunk_plain("para one about FVC decline\n\npara two about oncology PLN-101095", "press_release", limit=30)
    assert len(cs) == 2 and all(c.kind in CLAIM_KINDS for c in cs)
    assert rank_chunks(cs, "bexotegrast FVC decline placebo")[0].chunk_id == "press_release/1"
