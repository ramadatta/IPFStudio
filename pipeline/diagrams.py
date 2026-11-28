"""Pathway diagrams: grounding check and export for interactive overview diagrams.

A diagram is drawn on an overview page, so it follows the overview rules (CLAUDE.md,
"Overview pages"): nothing from memory. Every arrow carries at least one verbatim quote from
a cached source, and both of its endpoints must be named in one of those quotes, so an arrow
can never be drawn between two things no source connects. Each arrow records its species and
its evidence basis separately (never merge species; never style an inferred link like an
assayed one).

Spec file (data/overview/diagrams/<id>.json):
    {"id", "title", "page", "section", "sources": [pmid],
     "lanes": [{"id", "label"}],
     "nodes": [{"id", "kind": NODE_KINDS, "label", "terms"?: [str], "lane", "x", "y",
                "card"?: {"page", "id"}, "gene"?: "SYMBOL"}],
     "edges": [{"id", "from", "to", "relation": RELATIONS, "basis": BASES,
                "species": SPECIES, "step"?: int, "evidence": [{"pmid", "quote"}]}]}
    terms: synonyms as the sources write them; label or a term must appear (whole word) in a
    quote of every edge touching the node. x/y are layout only.

    uv run python -m pipeline.diagrams check     # check every spec
    uv run python -m pipeline.diagrams export    # check, then write data/exports/overview/diagrams/

Export adds each drug node's status (the section id of its drug card: approved / pipeline /
failed) and source metadata from the cached API records. A failing spec is not exported.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from pipeline.overview import EXPORT as OVERVIEW_EXPORT
from pipeline.overview import MAX_SNIPPET_WORDS, OVERVIEW, _text, _word_in, source_meta
from pipeline.text import normalise

DIAGRAMS = OVERVIEW / "diagrams"
EXPORT = OVERVIEW_EXPORT / "diagrams"

NODE_KINDS = ("gene", "protein", "cell", "drug", "process", "factor")  # factor: e.g. ageing, an exposure
RELATIONS = ("activates", "inhibits", "binds", "secretes", "differentiates_into", "produces",
             "leads_to", "reduces", "recruits")  # leads_to: one process causes the next (mechanism maps)
BASES = ("inferred", "assayed", "review_statement")
SPECIES = ("human", "mouse", "rat", "human_cells_in_vitro", "mouse_cells_in_vitro", "human_and_mouse", "not_stated")


def _page(page_id: str, pages_dir: Path) -> dict | None:
    p = pages_dir / f"{page_id}.json"
    return json.loads(p.read_text()) if p.exists() else None


def _card_section(card: dict, pages_dir: Path) -> str | None:
    """Section id holding the card, or None if the page or card does not exist."""
    page = _page(str(card.get("page", "")), pages_dir)
    for sec in (page or {}).get("sections", []):
        if any(it.get("id") == card.get("id") for it in sec.get("items", [])):
            return sec["id"]
    return None


FUNDING_LABEL = re.compile(r"^(funding|financial support|competing interests?|conflicts? of interests?|"
                           r"declaration of (competing )?interests?|disclosures?)\b", re.I)


def funding_statements(pmid: str) -> list[dict]:
    """Funding and competing-interest statements, verbatim from the cached full text, so a
    reader can see who paid for the work behind an arrow. Empty if none is found."""
    from pipeline.chunk import chunk_paper
    try:
        chunks = chunk_paper(pmid)
    except Exception:
        return []
    out = []
    for c in chunks:
        if c.kind != "funding_coi":
            continue
        for part in c.parts:
            if FUNDING_LABEL.match(part.label.strip()) and part.text.strip():
                out.append({"label": part.label.strip(), "text": re.sub(r"\s+", " ", part.text).strip()})
    return out


def _names(node: dict) -> list[str]:
    return [node.get("label", "")] + list(node.get("terms", []))


def check(spec: dict, pages_dir: Path | None = None) -> list[str]:
    pages_dir = pages_dir or OVERVIEW_EXPORT
    errs: list[str] = []
    sources = {str(s) for s in spec.get("sources", [])}
    for s in sorted(sources):
        try:
            _text(s)
        except Exception as ex:
            errs.append(f"source {s} not cached: {ex}")

    page = _page(str(spec.get("page", "")), pages_dir)
    if page is None:
        errs.append(f"page {spec.get('page')!r} does not exist")
    elif spec.get("section") not in {sec["id"] for sec in page.get("sections", [])}:
        errs.append(f"section {spec.get('section')!r} not on page {spec.get('page')!r}")

    lanes = [ln.get("id") for ln in spec.get("lanes", [])]
    if len(set(lanes)) != len(lanes):
        errs.append("duplicate lane ids")

    nodes: dict[str, dict] = {}
    for n in spec.get("nodes", []):
        nid = n.get("id", "")
        where = f"node {nid}"
        if nid in nodes:
            errs.append(f"{where}: duplicate node id")
        nodes[nid] = n
        if n.get("kind") not in NODE_KINDS:
            errs.append(f"{where}: kind {n.get('kind')!r} not in {NODE_KINDS}")
        if n.get("lane") not in lanes:
            errs.append(f"{where}: lane {n.get('lane')!r} does not exist")
        if not isinstance(n.get("x"), (int, float)) or not isinstance(n.get("y"), (int, float)):
            errs.append(f"{where}: x/y missing")
        card = n.get("card")
        if card is not None and _card_section(card, pages_dir) is None:
            errs.append(f"{where}: card {card.get('page')}/{card.get('id')} does not exist")
        if n.get("kind") == "drug" and not card:
            errs.append(f"{where}: drug node has no card")

    edge_ids: set[str] = set()
    for e in spec.get("edges", []):
        eid = e.get("id", "")
        where = f"edge {eid}"
        if eid in edge_ids:
            errs.append(f"{where}: duplicate edge id")
        edge_ids.add(eid)
        if e.get("relation") not in RELATIONS:
            errs.append(f"{where}: relation {e.get('relation')!r} not in {RELATIONS}")
        if e.get("basis") not in BASES:
            errs.append(f"{where}: basis {e.get('basis')!r} not in {BASES}")
        if e.get("species") not in SPECIES:
            errs.append(f"{where}: species {e.get('species')!r} not in {SPECIES}")
        if "step" in e and not isinstance(e["step"], int):
            errs.append(f"{where}: step must be an integer")
        ends = []
        for k in ("from", "to"):
            if e.get(k) not in nodes:
                errs.append(f"{where}: {k} node {e.get(k)!r} does not exist")
            else:
                ends.append(nodes[e[k]])
        ev = e.get("evidence", [])
        if not ev:
            errs.append(f"{where}: no evidence")
        good: list[str] = []
        for i, x in enumerate(ev):
            pmid, q = str(x.get("pmid", "")), x.get("quote", "")
            if pmid not in sources:
                errs.append(f"{where}: evidence {i} pmid {pmid} not in spec sources")
                continue
            if len(q.split()) > MAX_SNIPPET_WORDS:
                errs.append(f"{where}: evidence {i} is {len(q.split())} words (max {MAX_SNIPPET_WORDS})")
            try:
                ok = bool(q.strip()) and normalise(q) in _text(pmid)
            except Exception as ex:
                errs.append(f"{where}: pmid {pmid} not loadable: {ex}")
                continue
            if not ok:
                errs.append(f"{where}: evidence {i} not verbatim in {pmid}: {q[:90]!r}")
            else:
                good.append(q)
        for n in ends:
            if good and not any(_word_in(t, q) for q in good for t in _names(n) if t):
                errs.append(f"{where}: endpoint {n['id']} ({n.get('label')}) not named in any of its quotes")
    return errs


def export(content_dir: Path | None = None, out: Path | None = None,
           pages_dir: Path | None = None) -> dict:
    content_dir, out, pages_dir = content_dir or DIAGRAMS, out or EXPORT, pages_dir or OVERVIEW_EXPORT
    out.mkdir(parents=True, exist_ok=True)
    result: dict = {"exported": [], "skipped": {}}
    for path in sorted(content_dir.glob("*.json")):
        spec = json.loads(path.read_text())
        errs = check(spec, pages_dir)
        if errs:
            result["skipped"][spec.get("id", path.stem)] = errs
            continue
        for n in spec["nodes"]:
            if n["kind"] == "drug":
                n["status"] = _card_section(n["card"], pages_dir)
        spec["source_meta"] = [dict(source_meta(s), funding=funding_statements(s)) for s in spec["sources"]]
        (out / f"{spec['id']}.json").write_text(json.dumps(spec, indent=1, ensure_ascii=False) + "\n")
        result["exported"].append({"id": spec["id"], "page": spec["page"], "section": spec["section"],
                                   "title": spec.get("title", spec["id"])})
    return result


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "check"
    if cmd == "export":
        res = export()
        for i in res["exported"]:
            print(f"exported diagram {i['id']} ({i['page']}/{i['section']})")
        for i, errs in res["skipped"].items():
            print(f"SKIPPED {i}: {len(errs)} problem(s)")
            for e in errs:
                print("  -", e)
        return 1 if res["skipped"] else 0
    if cmd != "check":
        print("usage: python -m pipeline.diagrams check|export [spec.json ...]")
        return 2
    paths = [Path(a) for a in argv[1:]] or sorted(DIAGRAMS.glob("*.json"))
    bad = 0
    for p in paths:
        errs = check(json.loads(p.read_text()))
        print(f"{p}: {'OK' if not errs else f'{len(errs)} problem(s)'}")
        for e in errs:
            print("  -", e)
        bad += bool(errs)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
