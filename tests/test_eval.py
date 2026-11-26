from datetime import date

import pytest

from eval import metrics
from schema.models import Source


@pytest.fixture(scope="module")
def gold():
    return metrics.load_gold()


def preds_from_gold(entries):
    return [g.record for g in entries]


def test_gold_set_is_valid_and_flags_review_state(gold):
    entries, sources = gold
    assert len(entries) == 11
    assert not any(g.human_reviewed for g in entries)  # nothing auto-marked as human-reviewed
    hard = {h for g in entries for h in g.hard_cases}
    assert {"null_result", "mouse_only", "tissue_level_not_cell_type"} <= hard
    assert all(metrics.source_key(g.record) in sources for g in entries)


def test_gold_as_predictions_scores_perfectly(gold):
    entries, sources = gold
    s = metrics.score(preds_from_gold(entries), entries, sources)
    assert s["recall"] == 1.0
    assert s["precision_exhaustive_sources"] == 1.0
    assert s["citation_error_rate"] == 0.0


def test_missing_claim_lowers_recall(gold):
    entries, sources = gold
    preds = [g.record for g in entries if g.gold_id != "gold-decaris-3g9-alone-null"]
    s = metrics.score(preds, entries, sources)
    assert s["recall"] < 1.0 and s["missed_gold"] == ["gold-decaris-3g9-alone-null"]


def test_source_with_zero_claims_still_counts_against_recall(gold):
    entries, sources = gold
    preds = [g.record for g in entries if "valenzi" not in g.gold_id]
    blind = metrics.score(preds, entries, sources)
    scoped = metrics.score(preds, entries, sources, processed={"pmid:33859634"})
    assert blind["n_gold_in_scope"] == 10
    assert scoped["n_gold_in_scope"] == 11 and scoped["recall"] < 1.0


def test_wrong_direction_does_not_match(gold):
    entries, sources = gold
    preds = preds_from_gold(entries)
    i = next(k for k, g in enumerate(entries) if g.gold_id == "gold-beacon-160mg-wk12-fvc")
    preds[i] = preds[i].model_copy(update={"direction": "up"})
    s = metrics.score(preds, entries, sources)
    assert "gold-beacon-160mg-wk12-fvc" in s["missed_gold"]
    assert s["precision_exhaustive_sources"] < 1.0
    assert "not_in_source_per_gold" in s["citation_defects"][preds[i].claim_id]


def test_dose_terms_disambiguate_null_results(gold):
    entries, sources = gold
    beacon = [g for g in entries if "beacon" in g.gold_id]
    s = metrics.score([g.record for g in beacon], entries, sources)
    assert s["matches"] == {g.record.claim_id: g.gold_id for g in beacon}


def test_fabricated_quote_and_wrong_figure_are_citation_errors(gold):
    entries, sources = gold
    preds = preds_from_gold(entries)
    i = next(k for k, g in enumerate(entries) if g.gold_id == "gold-decaris-pln74809-col1a1-pcls")
    p = preds[i]
    preds[i] = p.model_copy(update={"supporting_quote": "PLN-74809 abolished fibrosis",
                                    "source": p.source.model_copy(update={"figure": "Fig. 2B"})})
    s = metrics.score(preds, entries, sources)
    assert set(s["citation_defects"][p.claim_id]) == {"quote_not_verbatim", "figure_mismatch"}
    assert s["citation_error_rate"] == pytest.approx(1 / len(preds), abs=1e-4)


def test_before_after_split_uses_verification_status(gold):
    entries, sources = gold
    drafts = preds_from_gold(entries)
    evidence = [d.model_copy(update={"verification_status": "verified" if k % 2 == 0 else "failed",
                                     "verification_reason": "r", "verified_on": date.today(),
                                     "verification_run_id": "ver-x"})
                for k, d in enumerate(drafts)]
    r = metrics.evaluate(drafts, evidence, entries, sources)
    assert r["before_verification"]["n_predictions"] == 11
    assert r["after_verification"]["n_predictions"] == 6
    assert r["metrics_reportable"] is False


def test_readme_withholds_metrics_below_50(gold, tmp_path):
    entries, sources = gold
    report = metrics.evaluate(preds_from_gold(entries), None, entries, sources)
    block = metrics.readme_block(report, entries)
    assert "withheld" in block and "| precision" not in block
    big = entries * 5  # 55 entries: table allowed
    report["after_verification"] = report["before_verification"]
    assert "| precision" in metrics.readme_block(report, big)
    readme = tmp_path / "README.md"
    readme.write_text("# X\n")
    metrics.write_readme(block, readme)
    metrics.write_readme(block, readme)
    assert readme.read_text().count(metrics.README_START) == 1
