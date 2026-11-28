"""Overview pages: grounding check for drafted topic content.

Overview pages (see CLAUDE.md, "Overview pages") summarise fetched open-access atlases and
reviews. Statements are not cited one by one on the page, but nothing may come from memory:
every drafted item carries verbatim snippets from cached sources, and this module checks them.

Content file (data/overview/<topic>.json):
    {"topic", "title", "intro": [Para], "sections": [{"id", "title", "intro": [Para]?,
     "items": [Item]}], "sources": [pmid, ...]}
    Para  {"text", "evidence": [Evidence]}
    Item  {"id", "name", "species", "summary", "markers": [str], "atlas_labels":
           [{"pmid", "label"}], "evidence": [Evidence], ...optional text fields}
    Evidence {"pmid", "quote"}   quote: verbatim from the cached text, <= 60 words
    Optional item fields: "key_genes" (pathway pages; checked like markers but not listed in
    the markers table), "drugs" (each name must appear in a quote), "species_basis"
    (SPECIES_BASIS: what kind of evidence the item rests on; required on pathway pages so a
    mouse result is never read as a human one).
    Communication cards: "ligand", "receptor" (each must appear in a quote), "sender",
    "receiver", and "lr_basis" (LR_BASIS: predicted from expression data, shown by
    experiment, both, or stated by a review without saying how it was shown; required if the page sets "require_lr_basis": true). CLAUDE.md:
    an inferred pair must never be styled like an assayed one.

Checks (all must pass before a page is built):
    - every evidence quote is verbatim (normalised) in its pmid's cached text, <= 60 words
    - every pmid used is listed in the page's sources and is cached
    - every marker and key gene appears as a whole word in at least one of its item's quotes
    - every drug named on an item appears in one of its quotes
    - species_basis, when present, is one of SPECIES_BASIS (required if the page sets
      "require_species_basis": true)
    - every atlas label appears verbatim in the cached text of its pmid
    - every item and paragraph has at least one evidence quote

    uv run python -m pipeline.overview check data/overview/*.json
    uv run python -m pipeline.overview export     # check, then write data/exports/overview/

Export: one JSON per site page (PAGES), with source metadata taken from the cached API
records (never typed in), plus index.json with the export date. A page whose content fails
the check is not exported.
"""

from __future__ import annotations

import json
import re
import sys
from functools import lru_cache
from datetime import date
from pathlib import Path

from pipeline.retrieve import ROOT, load_paper
from pipeline.text import load_paper_text, normalise

OVERVIEW = ROOT / "data" / "overview"
EXPORT = ROOT / "data" / "exports" / "overview"

# site page -> content files merged into it, in order
PAGES = {
    "healthy-lung": ["healthy-lung"],
    "ipf-cell-states": ["ipf-cell-states", "ipf-mesenchymal"],
    "pathways": ["pathways", "pathway-tgfb", "pathway-wnt", "pathway-notch"],
    "drugs": ["drugs-established", "drugs-pipeline"],
    "mechanisms": ["mechanisms-epithelium", "mechanisms-niche"],
    "communication": ["communication-epithelial", "communication-immune"],
}
MAX_SNIPPET_WORDS = 60
LR_BASIS = ("inferred", "assayed", "inferred_and_assayed", "review_statement")
SPECIES_BASIS = ("human", "human_cells_in_vitro", "mouse", "human_and_mouse", "mixed_species", "not_stated")


@lru_cache(maxsize=None)
def _text(pmid: str) -> str:
    return normalise(load_paper_text(pmid).text)


def _word_in(term: str, text: str) -> bool:
    t = re.escape(normalise(term))
    return re.search(rf"(?<![\w-]){t}(?![\w])", normalise(text)) is not None


def _check_evidence(where: str, ev: list[dict], sources: set[str], errs: list[str]) -> None:
    if not ev:
        errs.append(f"{where}: no evidence")
    for i, e in enumerate(ev):
        pmid, q = str(e.get("pmid", "")), e.get("quote", "")
        if pmid not in sources:
            errs.append(f"{where}: evidence {i} pmid {pmid} not in page sources")
            continue
        if len(q.split()) > MAX_SNIPPET_WORDS:
            errs.append(f"{where}: evidence {i} is {len(q.split())} words (max {MAX_SNIPPET_WORDS})")
        try:
            ok = normalise(q) in _text(pmid)
        except Exception as ex:  # not cached
            errs.append(f"{where}: pmid {pmid} not loadable: {ex}")
            continue
        if not q.strip() or not ok:
            errs.append(f"{where}: evidence {i} not verbatim in {pmid}: {q[:90]!r}")


def check(doc: dict) -> list[str]:
    errs: list[str] = []
    sources = {str(s) for s in doc.get("sources", [])}
    for s in sources:
        try:
            _text(s)
        except Exception as ex:
            errs.append(f"source {s} not cached: {ex}")
    for i, p in enumerate(doc.get("intro", [])):
        _check_evidence(f"intro[{i}]", p.get("evidence", []), sources, errs)
    for sec in doc.get("sections", []):
        for i, p in enumerate(sec.get("intro", [])):
            _check_evidence(f"{sec['id']}.intro[{i}]", p.get("evidence", []), sources, errs)
        for it in sec.get("items", []):
            where = f"{sec['id']}/{it.get('id')}"
            ev = it.get("evidence", [])
            _check_evidence(where, ev, sources, errs)
            quotes = " \n ".join(e.get("quote", "") for e in ev)
            for field, what in (("markers", "marker"), ("key_genes", "key gene"), ("drugs", "drug"),
                                ("ligand", "ligand"), ("receptor", "receptor")):
                vals = it.get(field, [])
                for m in ([vals] if isinstance(vals, str) else vals):
                    if not _word_in(m, quotes):
                        errs.append(f"{where}: {what} {m} not in any of its quotes")
            lb = it.get("lr_basis")
            if lb is None and doc.get("require_lr_basis") and (it.get("ligand") or it.get("receptor")):
                errs.append(f"{where}: lr_basis missing")
            elif lb is not None and lb not in LR_BASIS:
                errs.append(f"{where}: lr_basis {lb!r} not one of {LR_BASIS}")
            sb = it.get("species_basis")
            if sb is None and doc.get("require_species_basis"):
                errs.append(f"{where}: species_basis missing")
            elif sb is not None and sb not in SPECIES_BASIS:
                errs.append(f"{where}: species_basis {sb!r} not one of {SPECIES_BASIS}")
            for lab in it.get("atlas_labels", []):
                pmid = str(lab.get("pmid", ""))
                if pmid not in sources:
                    errs.append(f"{where}: atlas label pmid {pmid} not in sources")
                elif normalise(lab.get("label", "")) not in _text(pmid):
                    errs.append(f"{where}: atlas label {lab.get('label')!r} not verbatim in {pmid}")
    return errs


def source_meta(pmid: str) -> dict:
    r = load_paper(pmid)
    return {"pmid": r.pmid, "pmcid": r.pmcid, "doi": r.doi, "title": r.title, "first_author": r.first_author,
            "journal": r.journal, "year": r.year, "pub_types": list(r.pub_types or [])}


def merge(docs: list[dict]) -> dict:
    """First doc is the page; later docs contribute sections (their page intro is prepended
    to their first section's intro) and sources."""
    page = json.loads(json.dumps(docs[0]))
    for d in docs[1:]:
        secs = json.loads(json.dumps(d["sections"]))
        if secs and d.get("intro"):
            secs[0]["intro"] = d["intro"] + secs[0].get("intro", [])
        page["sections"] += secs
        page["sources"] = list(dict.fromkeys(page["sources"] + d["sources"]))
    return page


def export(content_dir: Path | None = None, out: Path | None = None, today: date | None = None) -> dict:
    content_dir, out = content_dir or OVERVIEW, out or EXPORT
    out.mkdir(parents=True, exist_ok=True)
    index = {"generated_on": (today or date.today()).isoformat(), "pages": [], "skipped": {}}
    built: dict[str, dict] = {}
    for page_id, files in PAGES.items():
        paths = [content_dir / f"{f}.json" for f in files]
        missing = [p.name for p in paths if not p.exists()]
        if missing:
            index["skipped"][page_id] = f"missing {missing}"
            continue
        docs = [json.loads(p.read_text()) for p in paths]
        errs = [e for d in docs for e in check(d)]
        if errs:
            index["skipped"][page_id] = f"{len(errs)} grounding problem(s)"
            continue
        page = merge(docs)
        page["id"] = page_id
        for sec in page["sections"]:  # the site relies on these lists always being present
            for it in sec.get("items", []):
                for k in ("markers", "atlas_labels", "evidence"):
                    it.setdefault(k, [])
                if it.get("registry_search"):  # live registry status, from cache only
                    from pipeline.trials import registry_flags, registry_summary
                    it["registry"] = registry_summary(it["registry_search"])
                    it["registry_flags"] = registry_flags(it["registry"], sec["id"], it.get("status_in_sources", ""))
        page["sources"] = [source_meta(s) for s in page["sources"]]
        page["generated_on"] = index["generated_on"]
        built[page_id] = page
    # cross-links need every page at once
    from pipeline.links import add_links, gene_index
    add_links(built)
    # figures from source papers: curated, checked, resized (pipeline/figures.py)
    from pipeline.figures import check_figures, export_figures, load_curation
    entries = load_curation()
    problems = check_figures(entries, built)
    bad = {p.split(" ")[0] for p in problems}
    good = [e for i, e in enumerate(entries) if f"figures[{i}]" not in bad]
    index["figure_problems"] = problems  # reported, never silently dropped
    index["n_figures"] = export_figures(built, good, out.parent / "figures")
    for page_id, page in built.items():
        (out / f"{page_id}.json").write_text(json.dumps(page, indent=1, ensure_ascii=False) + "\n")
        n_items = sum(len(s.get("items", [])) for s in page["sections"])
        index["pages"].append({"id": page_id, "title": page["title"], "n_items": n_items,
                               "n_sources": len(page["sources"])})
    (out / "genes.json").write_text(json.dumps(gene_index(built), indent=1, ensure_ascii=False) + "\n")
    # interactive diagrams need the written pages (card links, drug status)
    from pipeline.diagrams import export as export_diagrams
    dres = export_diagrams(content_dir=content_dir / "diagrams", out=out / "diagrams", pages_dir=out)
    index["diagrams"] = dres["exported"]
    for k, v in dres["skipped"].items():
        index["skipped"][f"diagram {k}"] = f"{len(v)} problem(s)"
    (out / "index.json").write_text(json.dumps(index, indent=1) + "\n")
    return index


def main(argv: list[str]) -> int:
    if argv and argv[0] == "export":
        idx = export()
        for p in idx["pages"]:
            print(f"exported {p['id']}: {p['n_items']} items, {p['n_sources']} sources")
        for k, v in idx["skipped"].items():
            print(f"SKIPPED {k}: {v}")
        print(f"figures: {idx['n_figures']} attached")
        for p in idx["figure_problems"]:
            print(f"FIGURE PROBLEM {p}")
        return 1 if idx["skipped"] or idx["figure_problems"] else 0
    if argv and argv[0] == "check":
        argv = argv[1:]
    bad = 0
    for a in argv:
        errs = check(json.loads(Path(a).read_text()))
        print(f"{a}: {'OK' if not errs else f'{len(errs)} problem(s)'}")
        for e in errs:
            print("  -", e)
        bad += bool(errs)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
