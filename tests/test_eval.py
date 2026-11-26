from datetime import date

import pytest

from eval import metrics
from schema.models import Source


@pytest.fixture(scope="module")
def gold():
    return metrics.load_gold()


def preds_from_gold(entries):
    return [g.record for g in entries]


def reviewed(entries):
    return [g.model_copy(update={"human_reviewed": True}) for g in entries]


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
    r = metrics.evaluate(drafts, evidence, reviewed(entries), sources)
    assert r["before_verification"]["n_predictions"] == 11
    assert r["after_verification"]["n_predictions"] == 6
    assert r["metrics_reportable"] is False


def test_readme_withholds_metrics_below_50(gold, tmp_path):
    entries, sources = gold
    report = metrics.evaluate(preds_from_gold(entries), None, reviewed(entries), sources)
    block = metrics.readme_block(report, entries)
    assert "withheld" in block and "| precision" not in block
    big = reviewed(entries) * 5  # 55 reviewed entries: table allowed
    report["after_verification"] = report["before_verification"]
    assert "| precision" in metrics.readme_block(report, big)
    readme = tmp_path / "README.md"
    readme.write_text("# X\n")
    metrics.write_readme(block, readme)
    metrics.write_readme(block, readme)
    assert readme.read_text().count(metrics.README_START) == 1


def test_unreviewed_gold_is_never_scored(gold):
    entries, sources = gold
    r = metrics.evaluate(preds_from_gold(entries), None, entries, sources)
    assert r["before_verification"] is None and r["withheld_reason"]
    assert r["gold_human_reviewed"] == 0 and r["metrics_reportable"] is False
    # 55 unreviewed entries still do not unlock the README table
    assert "| precision" not in metrics.readme_block(r, entries * 5)


# ---- alias scoring ---------------------------------------------------------------
def _alias(name, alias, pmid="38843105"):
    from schema.models import AliasAssertion
    return AliasAssertion(alias_id=f"a-{abs(hash((name, alias)))}", entity_type="cohort", name=name, alias=alias,
                          source={"pmid": pmid}, source_access="full_text_oa")


def test_alias_scoring_groups_and_trap(gold):
    _, sources = gold
    g = [x.model_copy(update={"human_reviewed": True}) for x in metrics.load_gold_aliases()]
    preds = [_alias("Bexotegrast", "PLN-74809"),
             _alias("INTEGRIS-IPF", "PLN-74809-IPF-202"), _alias("PLN-74809-IPF-202", "NCT04396756"),
             _alias("BEACON-IPF", "NCT06097260"),          # group only partly connected
             _alias("PLN-74809", "PLN-74809-109")]          # the trap
    s = metrics.score_aliases(preds, g, sources)
    assert s["n_gold_groups_in_scope"] == 3
    assert s["recall_groups"] == round(2 / 3, 4)
    assert s["precision_exhaustive_sources"] == 0.8
    assert s["false_pairs_on_exhaustive_sources"] == ["PLN-74809 = PLN-74809-109"]


# ---- review freeze ---------------------------------------------------------------
def test_reviewed_entries_are_frozen_and_changes_proposed(gold, tmp_path):
    from eval.build_gold import write_preserving_reviews
    entries, _ = gold
    path = tmp_path / "claims.jsonl"
    write_preserving_reviews(path, entries[:2], [])
    lines = path.read_text().splitlines()
    import json
    first = json.loads(lines[0]); first["human_reviewed"] = True
    path.write_text("\n".join([json.dumps(first), lines[1]]) + "\n")
    # builder now produces a changed record for the reviewed entry
    changed = entries[0].model_copy(update={"record": entries[0].record.model_copy(update={"statement": "Changed."})})
    proposals = []
    write_preserving_reviews(path, [changed, entries[1]], proposals)
    kept = json.loads(path.read_text().splitlines()[0])
    assert kept["human_reviewed"] is True and kept["record"]["statement"] != "Changed."
    assert proposals and proposals[0]["changed_fields"] == ["record.statement"]
    # unchanged rebuild proposes nothing and keeps the flag
    proposals = []
    write_preserving_reviews(path, entries[:2], proposals)
    assert proposals == [] and json.loads(path.read_text().splitlines()[0])["human_reviewed"] is True


def test_parse_metrics_reported_even_when_precision_withheld(gold):
    entries, sources = gold
    pm = {"extraction": {"ext-x": {"model": {"id": "fam-a-x"}, "calls": 8, "parse_failure_rate": 0.25,
                                   "final_parse_failure_rate": 0.125, "refusals": 0}}}
    r = metrics.evaluate(preds_from_gold(entries), None, entries, sources, parse_metrics=pm)
    assert r["before_verification"] is None and r["parse_metrics"] == pm
    block = metrics.readme_block(r, entries)
    assert "withheld" in block and "Parse reliability" in block and "| extraction | `fam-a-x` | 8 | 0.25 | 0.125 | 0 |" in block
