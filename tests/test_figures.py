"""Figures from source papers: provenance, licence, species and curation checks."""

import copy
import json
from types import SimpleNamespace

import pytest

from pipeline import figures
from pipeline.overview import EXPORT, PAGES

PAGES_BUILT = {p: json.loads((EXPORT / f"{p}.json").read_text()) for p in PAGES if (EXPORT / f"{p}.json").exists()}
CURATION = figures.load_curation()
pytestmark = pytest.mark.skipif(not CURATION or not PAGES_BUILT, reason="no curation or export")


def _entry(**kw):
    e = copy.deepcopy(next(x for x in CURATION if x["card"] == "aberrant-basaloid" and x["page"] == "ipf-cell-states"))
    e.update(kw)
    return e


def test_real_curation_passes():
    assert figures.check_figures(CURATION, PAGES_BUILT) == []


def test_captions_are_verbatim_from_the_xml():
    import re
    for e in CURATION:
        f = figures.find_figure(e["pmid"], e["fig"])
        xml = (figures.RAW / "papers" / e["pmid"] / "fulltext.xml").read_text()
        flat = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", xml))
        assert f["caption"][:80] in flat


def test_figure_must_come_from_the_cards_own_sources():
    bad = _entry(pmid="18478089", fig="pone-0002142-g001")
    assert any("not one of the card's evidence sources" in x for x in figures.check_figures([bad], PAGES_BUILT))


def test_unknown_figure_and_card_are_errors():
    assert any("not in the cached XML" in x for x in figures.check_figures([_entry(fig="nope")], PAGES_BUILT))
    assert any("no such card" in x for x in figures.check_figures([_entry(card="nope")], PAGES_BUILT))


def test_animal_legend_cannot_be_labelled_human():
    mouse = next(x for x in CURATION if x["species"] == "mouse")
    bad = dict(mouse, species="human")
    assert any("animal work" in x for x in figures.check_figures([bad], PAGES_BUILT))
    assert any("species" in x for x in figures.check_figures([_entry(species="martian")], PAGES_BUILT))


def test_legend_must_name_something_on_the_card(monkeypatch):
    monkeypatch.setattr(figures, "legend_terms", lambda it, cap: [])
    assert any("names nothing the card names" in x for x in figures.check_figures([_entry()], PAGES_BUILT))


def test_licence_must_be_creative_commons(monkeypatch):
    monkeypatch.setattr(figures, "licence", lambda pmid: None)
    assert any("licence" in x for x in figures.check_figures([_entry()], PAGES_BUILT))


def test_image_sha_must_match_sidecar(monkeypatch):
    monkeypatch.setattr(figures, "read_cache", lambda p: SimpleNamespace(sha256="0" * 64))
    assert any("sha does not match" in x for x in figures.check_figures([_entry()], PAGES_BUILT))


def test_duplicates_are_errors():
    assert any("duplicate" in x for x in figures.check_figures([_entry(), _entry()], PAGES_BUILT))


def test_licence_disagreement_is_not_guessed(monkeypatch):
    monkeypatch.setattr(figures, "cached_oa_metadata", lambda pmid: {"license_code": "CC BY"})
    monkeypatch.setattr(figures, "load_paper", lambda pmid: SimpleNamespace(license="cc by-nc"))
    assert figures.licence("1") is None


def test_media_matching_prefers_jpg_and_handles_missing_extension():
    meta = {"media_urls": ["s3://pmc-oa-opendata/PMC1.1/a-F1.gif?md5=" + "1" * 32,
                           "s3://pmc-oa-opendata/PMC1.1/a-F1.jpg?md5=" + "2" * 32,
                           "s3://pmc-oa-opendata/PMC1.1/b.webp?md5=" + "3" * 32]}
    assert figures._media_for(meta, "a-F1") == ("PMC1.1/a-F1.jpg", "2" * 32)
    assert figures._media_for(meta, "a-F1.gif") == ("PMC1.1/a-F1.jpg", "2" * 32)
    assert figures._media_for(meta, "b.webp") == ("PMC1.1/b.webp", "3" * 32)
    assert figures._media_for(meta, "c") is None


def test_export_writes_resized_copies_and_attaches(tmp_path):
    pages = copy.deepcopy(PAGES_BUILT)
    n = figures.export_figures(pages, [_entry()], tmp_path)
    assert n == 1
    it = next(i for s in pages["ipf-cell-states"]["sections"] for i in s["items"] if i["id"] == "aberrant-basaloid")
    (f,) = it["figures"]
    assert (tmp_path / f["src"].split("/")[1]).exists() and (tmp_path / f["thumb"].split("/")[1]).exists()
    assert f["width"] <= figures.WEB_WIDTH and f["thumb_width"] <= figures.THUMB_WIDTH
    assert f["licence"] and f["credit"].startswith(f["label"].rstrip(".")) and f["caption"]
    other = next(i for s in pages["drugs"]["sections"] for i in s["items"] if i["id"] == "pirfenidone")
    assert other["figures"] == []  # only curated entries attach
