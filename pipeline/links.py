"""Cross-links between overview pages, computed at export.

Links are navigation, not claims, so they are built only from what cards already record:
- drug cards: their own name and the aliases a source stated;
- pathway sections: the pathway's name;
- cell cards: their own name and the atlas labels recorded on that card (never a new
  equivalence between atlases; CLAUDE.md forbids silently unifying cell names).
A card links to a target when a target name appears as a whole phrase in the card's text or
structured fields. Every link also produces a backlink ("mentioned on") on the target.

Genes: an index of every gene a card names (marker, key gene, ligand, receptor), so a gene
chip can open everything the site says about that gene.
"""

from __future__ import annotations

import re

CELL_PAGES = ("healthy-lung", "ipf-cell-states")
PATHWAYS = {  # pathway section id -> name variants matched in text (case-sensitive)
    "tgfb": ["TGF-β", "TGFβ", "TGF-β1", "TGF-β2", "TGF-β3", "TGFβ1", "TGF-beta", "TGFB1",
             "transforming growth factor-β"],
    "wnt": ["WNT", "Wnt"],
    "notch": ["Notch", "NOTCH"],
}
PATHWAY_TITLES = {"tgfb": "TGF-β", "wnt": "WNT", "notch": "Notch"}
TEXT_FIELDS = ("name", "summary", "changes_in_ipf", "outcome", "uncertainty", "target", "location",
               "sender", "receiver", "naming_note")
LIST_FIELDS = ("drugs", "pathways", "related_healthy", "key_genes")
GENE_RE = re.compile(r"^[A-Z][A-Z0-9]{1,}(?:-[A-Z0-9]+)?$")
MAX_LINKS = 10


def _card_text(it: dict) -> str:
    parts = [str(it.get(f) or "") for f in TEXT_FIELDS]
    for f in LIST_FIELDS:
        parts += [str(x) for x in it.get(f, []) or []]
    return " \n ".join(parts)


def _phrase(term: str, flags=0) -> re.Pattern:
    return re.compile(rf"(?<![\w-]){re.escape(term)}(?![\w-])", flags)


def _strip_paren(name: str) -> str:
    return re.sub(r"\s*\([^)]*\)", "", name).strip()


def _norm_cell(n: str) -> str:
    n = n.lower().strip()
    return n[:-1] if n.endswith("s") else n


def _cell_variants(it: dict, generic: set[str] | None = None) -> list[str]:
    """The card's own name (with and without its parenthetical), plural forms, and its
    recorded atlas labels. Single plain words ('fibroblasts', 'AT2') are too generic to link
    on. For disease-state cards, names that are just a healthy cell type ('AT2 cells') are
    dropped, so a passing mention of AT2 cells links to the healthy AT2 card instead."""
    names = {it["name"], _strip_paren(it["name"])}
    abbrs = re.findall(r"\(([^)]*)\)", it["name"])
    names |= set(abbrs)
    if it["name"].lower().endswith(" cell"):  # 'Alveolar type 2 (AT2) cell' -> 'AT2 cell(s)'
        names |= {f"{a} cell" for a in abbrs if " " not in a}
    names |= {lab["label"] for lab in it.get("atlas_labels", [])}
    names |= {n + "s" for n in list(names) if n.lower().endswith("cell")}
    if generic:
        names = {n for n in names if _norm_cell(n) not in generic}
    out = []
    for n in names:
        n = n.strip()
        specific = len(n.split()) >= 2 or re.search(r"[0-9+−]", n)
        if len(n) >= 5 and specific:
            out.append(n)
    return sorted(set(out), key=len, reverse=True)


def _drug_variants(it: dict) -> list[str]:
    names = [_strip_paren(it["name"])] + list(it.get("aliases", []) or [])
    return [n for n in names if len(n) >= 5 and "," not in n and " and " not in n]


def build_targets(pages: dict[str, dict]) -> list[dict]:
    healthy = pages.get("healthy-lung", {"sections": []})
    generic = {_norm_cell(v) for sec in healthy["sections"] for it in sec.get("items", []) for v in _cell_variants(it)}
    targets = []
    for pid, page in pages.items():
        for sec in page["sections"]:
            if pid == "pathways" and sec["id"] in PATHWAYS:
                targets.append({"kind": "pathway", "page": pid, "id": sec["id"], "label": PATHWAY_TITLES[sec["id"]],
                                "patterns": [_phrase(v) for v in PATHWAYS[sec["id"]]]})
            for it in sec.get("items", []):
                if pid == "drugs" and it.get("drug_class"):
                    targets.append({"kind": "drug", "page": pid, "id": it["id"], "label": it["name"],
                                    "patterns": [_phrase(v, re.I) for v in _drug_variants(it)]})
                elif pid in CELL_PAGES:
                    variants = _cell_variants(it, generic if pid != "healthy-lung" else None)
                    targets.append({"kind": "cell", "page": pid, "id": it["id"], "label": it["name"],
                                    "patterns": [_phrase(v, re.I) for v in variants]})
    return [t for t in targets if t["patterns"]]


def add_links(pages: dict[str, dict]) -> None:
    """Adds item["links"] (outgoing) and item["mentioned_on"] (incoming) in place."""
    targets = build_targets(pages)
    where = {}  # (page, item) -> item, for backlinks
    for pid, page in pages.items():
        for sec in page["sections"]:
            for it in sec.get("items", []):
                where[(pid, it["id"])] = (it, sec)
                it["links"], it["mentioned_on"] = [], []
    for (pid, iid), (it, sec) in where.items():
        text = _card_text(it)
        seen = set()
        for t in targets:
            if t["page"] == pid:  # same-page links add little; cross-page only
                continue
            key = (t["page"], t["id"])
            if key in seen or not any(p.search(text) for p in t["patterns"]):
                continue
            seen.add(key)
            it["links"].append({"kind": t["kind"], "page": t["page"], "id": t["id"], "label": t["label"]})
        it["links"] = sorted(it["links"], key=lambda l: ("pathway", "cell", "drug").index(l["kind"]))[:MAX_LINKS]
        for l in it["links"]:
            if l["kind"] == "pathway":
                continue  # sections have no card to carry backlinks
            target, _ = where[(l["page"], l["id"])]
            target["mentioned_on"].append({"page": pid, "id": iid, "label": it["name"], "section": sec["title"]})


def gene_index(pages: dict[str, dict]) -> dict[str, list[dict]]:
    idx: dict[str, list[dict]] = {}

    def add(g: str, role: str, pid: str, it: dict) -> None:
        g = g.strip()
        if GENE_RE.match(g):
            idx.setdefault(g, []).append({"page": pid, "id": it["id"], "label": it["name"], "role": role})

    for pid, page in pages.items():
        for sec in page["sections"]:
            for it in sec.get("items", []):
                for g in it.get("markers", []):
                    add(g, "marker", pid, it)
                for g in it.get("key_genes", []) or []:
                    add(g, "key gene", pid, it)
                for f in ("ligand", "receptor"):
                    if it.get(f):
                        add(it[f], f, pid, it)
    return dict(sorted(idx.items()))
