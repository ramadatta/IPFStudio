import copy
import json

import pytest

from pipeline import diagrams

SPEC = json.loads((diagrams.DIAGRAMS / "tgfb.json").read_text())


def spec():
    return copy.deepcopy(SPEC)


def edge(d, eid):
    return next(e for e in d["edges"] if e["id"] == eid)


def node(d, nid):
    return next(n for n in d["nodes"] if n["id"] == nid)


def test_real_tgfb_spec_passes():
    assert diagrams.check(spec()) == []


def _one_word_edit(d):
    ev = edge(d, "fibroblast-myofibroblast")["evidence"][0]
    ev["quote"] = ev["quote"].replace("promotes", "drives")


def _quote_without_endpoint(d):
    # verbatim and from the same source, but names neither SMAD4 nor target-gene transcription
    edge(d, "smad4-transcription")["evidence"] = [
        {"pmid": "34198949", "quote": "TGF-β promotes fibroblast transformation into myofibroblasts"}]


@pytest.mark.parametrize("mutate,expect", [
    (_one_word_edit, "not verbatim"),
    (_quote_without_endpoint, "endpoint smad4 (SMAD4) not named"),
    (lambda d: edge(d, "tgfb-binds-tbr2").update(basis="proven"), "basis 'proven'"),
    (lambda d: edge(d, "tgfb-binds-tbr2").update(species="zebrafish"), "species 'zebrafish'"),
    (lambda d: edge(d, "tgfb-binds-tbr2").update(relation="cures"), "relation 'cures'"),
    (lambda d: node(d, "pirfenidone").pop("card"), "drug node has no card"),
    (lambda d: node(d, "pirfenidone").update(card={"page": "drugs", "id": "not-a-drug"}), "does not exist"),
    (lambda d: node(d, "smad7").update(lane="golgi"), "lane 'golgi' does not exist"),
    (lambda d: edge(d, "tgfb-binds-tbr2").update(evidence=[]), "no evidence"),
    (lambda d: edge(d, "tgfb-binds-tbr2").update(to="nowhere"), "to node 'nowhere' does not exist"),
    (lambda d: d["edges"].append(copy.deepcopy(d["edges"][0])), "duplicate edge id"),
    (lambda d: d["nodes"].append(copy.deepcopy(d["nodes"][0])), "duplicate node id"),
    (lambda d: edge(d, "tgfb-binds-tbr2")["evidence"][0].update(pmid="33208946"), "not in spec sources"),
    (lambda d: edge(d, "tgfb-binds-tbr2")["evidence"][0].update(quote=" ".join(["TβRII"] * 61)), "61 words"),
])
def test_ungrounded_diagram_is_caught(mutate, expect):
    d = spec()
    mutate(d)
    errs = diagrams.check(d)
    assert any(expect in e for e in errs), errs


def test_endpoint_matching_is_whole_word():
    d = spec()
    node(d, "smad4").update(label="SMAD", terms=["Smad"])  # "Smad4" must not count as "Smad"
    errs = diagrams.check(d)
    assert any("endpoint smad4" in e for e in errs), errs


def test_export_adds_drug_status_and_source_meta_and_skips_bad(tmp_path):
    content = tmp_path / "content"
    content.mkdir()
    (content / "tgfb.json").write_text(json.dumps(spec()))
    bad = spec()
    bad["id"] = "bad"
    edge(bad, "tgfb-binds-tbr2")["basis"] = "proven"
    (content / "bad.json").write_text(json.dumps(bad))
    res = diagrams.export(content, tmp_path / "out")
    assert [d["id"] for d in res["exported"]] == ["tgfb"]
    assert res["exported"][0]["page"] == "pathways" and res["exported"][0]["section"] == "tgfb"
    assert "bad" in res["skipped"] and not (tmp_path / "out" / "bad.json").exists()
    out = json.loads((tmp_path / "out" / "tgfb.json").read_text())
    status = {n["id"]: n["status"] for n in out["nodes"] if n["kind"] == "drug"}
    assert status["pirfenidone"] == "approved"
    assert status["bexotegrast"] == "failed"
    assert status["galunisertib"] == "pipeline"
    assert {m["pmid"] for m in out["source_meta"]} == set(out["sources"])
    assert all(m["first_author"] and m["year"] for m in out["source_meta"])


def test_new_relations_accepted_and_unknown_section_fails():
    d = spec()
    d["edges"][0]["relation"] = "leads_to"
    assert not [e for e in diagrams.check(d) if "relation" in e]
    d["edges"][0]["relation"] = "reduces"
    assert not [e for e in diagrams.check(d) if "relation" in e]
    d["section"] = "no-such-section"
    assert any("not on page" in e for e in diagrams.check(d))
    d["page"] = "no-such-page"
    assert any("does not exist" in e for e in diagrams.check(d))


def test_funding_statements_are_verbatim_from_the_paper():
    from pipeline.overview import _text
    from pipeline.text import normalise
    st = diagrams.funding_statements("34666752")
    assert any(s["label"] == "Funding" for s in st)
    for s in st:
        assert normalise(s["text"][:120]) in _text("34666752")
