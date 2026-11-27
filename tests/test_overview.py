import json
from datetime import date

import pytest

from pipeline import overview

PMID = "34666752"  # Decaris 2021, cached in data/raw
Q = "did not significantly reduce COL1A1 mRNA expression in PCLSs from the same individuals"


def doc(**over):
    d = {"topic": "t", "title": "T", "sources": [PMID],
         "intro": [{"text": "x", "evidence": [{"pmid": PMID, "quote": Q}]}],
         "sections": [{"id": "s", "title": "S", "items": [
             {"id": "i", "name": "I", "species": "human", "summary": "y", "markers": ["COL1A1"],
              "atlas_labels": [{"pmid": PMID, "label": "PCLSs"}],
              "evidence": [{"pmid": PMID, "quote": Q}]}]}]}
    d.update(over)
    return d


def item(d):
    return d["sections"][0]["items"][0]


def test_grounded_doc_passes():
    assert overview.check(doc()) == []


@pytest.mark.parametrize("mutate,expect", [
    (lambda d: item(d)["evidence"][0].update(quote="PLN-74809 cured fibrosis"), "not verbatim"),
    (lambda d: item(d)["evidence"][0].update(quote=Q.replace("did not", "did not ... ")), "not verbatim"),
    (lambda d: item(d).update(markers=["COL1A1", "ACTA2"]), "marker ACTA2 not in any of its quotes"),
    (lambda d: item(d).update(markers=["COL1"]), "marker COL1 not in any"),  # whole word only
    (lambda d: item(d).update(evidence=[]), "no evidence"),
    (lambda d: item(d)["atlas_labels"][0].update(label="Invented label"), "not verbatim"),
    (lambda d: item(d)["evidence"][0].update(pmid="33208946"), "not in page sources"),
    (lambda d: item(d)["evidence"][0].update(quote=" ".join(["COL1A1"] * 61)), "61 words"),
    (lambda d: d["intro"][0].update(evidence=[]), "intro[0]: no evidence"),
])
def test_ungrounded_content_is_caught(mutate, expect):
    d = doc()
    mutate(d)
    errs = overview.check(d)
    assert any(expect in e for e in errs), errs


def test_export_merges_pages_uses_api_metadata_and_skips_bad(tmp_path, monkeypatch):
    content = tmp_path / "content"
    content.mkdir()
    (content / "a.json").write_text(json.dumps(doc(topic="a", title="A")))
    sub = doc(topic="b", title="B")
    sub["sections"][0]["id"] = "s2"
    (content / "b.json").write_text(json.dumps(sub))
    bad = doc(topic="c")
    item(bad)["markers"] = ["NOTAGENE"]
    (content / "c.json").write_text(json.dumps(bad))
    monkeypatch.setattr(overview, "PAGES", {"ab": ["a", "b"], "c": ["c"], "d": ["missing"]})
    idx = overview.export(content, tmp_path / "out", today=date(2026, 11, 27))
    assert [p["id"] for p in idx["pages"]] == ["ab"]
    assert set(idx["skipped"]) == {"c", "d"}
    page = json.loads((tmp_path / "out" / "ab.json").read_text())
    assert [s["id"] for s in page["sections"]] == ["s", "s2"]
    assert page["sections"][1]["intro"][0]["text"] == "x"  # sub-page intro moved into its section
    src = page["sources"][0]
    assert src["pmid"] == PMID and src["first_author"] == "Decaris ML" and src["doi"]
    assert page["generated_on"] == "2026-11-27"
    assert not (tmp_path / "out" / "c.json").exists()


@pytest.mark.parametrize("over,expect", [
    ({"key_genes": ["SMAD3"]}, "key gene SMAD3 not in any"),
    ({"drugs": ["nintedanib"]}, "drug nintedanib not in any"),
    ({"species_basis": "rat"}, "species_basis 'rat' not one of"),
])
def test_pathway_fields_are_checked(over, expect):
    d = doc()
    item(d).update(over)
    assert any(expect in e for e in overview.check(d))


def test_species_basis_required_when_page_demands_it():
    d = doc(require_species_basis=True)
    assert any("species_basis missing" in e for e in overview.check(d))
    item(d)["species_basis"] = "human"
    assert overview.check(d) == []


def test_export_attaches_registry_from_cache_only(tmp_path, monkeypatch):
    from pipeline import trials
    monkeypatch.setattr(trials, "RAW", tmp_path / "raw")  # empty cache: nothing to attach
    content = tmp_path / "content"
    content.mkdir()
    d = doc(topic="dr")
    item(d)["registry_search"] = ["Drug never fetched"]
    (content / "dr.json").write_text(json.dumps(d))
    monkeypatch.setattr(overview, "PAGES", {"dr": ["dr"]})
    overview.export(content, tmp_path / "out")
    reg = json.loads((tmp_path / "out" / "dr.json").read_text())["sections"][0]["items"][0]["registry"]
    assert reg["not_fetched"] == ["Drug never fetched"] and reg["trials"] == []


@pytest.mark.parametrize("over,expect", [
    ({"ligand": "SPP1", "receptor": "COL1A1", "lr_basis": "assayed"}, "ligand SPP1 not in any"),
    ({"ligand": "COL1A1", "receptor": "CD44", "lr_basis": "assayed"}, "receptor CD44 not in any"),
    ({"ligand": "COL1A1", "lr_basis": "guessed"}, "lr_basis 'guessed' not one of"),
])
def test_communication_fields_are_checked(over, expect):
    d = doc()
    item(d).update(over)
    assert any(expect in e for e in overview.check(d))


def test_lr_basis_required_on_communication_pages():
    d = doc(require_lr_basis=True)
    item(d)["ligand"] = "COL1A1"
    assert any("lr_basis missing" in e for e in overview.check(d))
    item(d)["lr_basis"] = "inferred"
    assert overview.check(d) == []
