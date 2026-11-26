"""Extraction: cached source -> draft ClaimRecords (all `unverified`).

The model proposes claims. Deterministic guards then empty any field that
cannot be found in the source text:
  - supporting_quote, funding_statement, author_coi must be verbatim substrings;
  - every number in result / cohort / n_cells must appear in the source;
  - a figure label must appear in the source;
  - dataset accessions must appear in the source.
Bibliographic fields (pmid, doi, journal, year, first author, retraction) come
from the cached API metadata, never from the model.

    uv run python -m pipeline.extract paper 33859634 34666752
    uv run python -m pipeline.extract url https://www.biospace.com/press-releases/...
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from pipeline import llm as L
from pipeline.registry import Registry, slug
from pipeline.retrieve import ROOT, load_paper
from pipeline.text import SourceText, load_paper_text, load_url_text, normalise, quote_in_text
from schema.models import AliasAssertion, ClaimRecord, MAX_QUOTE_WORDS

DRAFTS = ROOT / "data" / "drafts"
RUNS = ROOT / "data" / "runs"

# --------------------------------------------------------------------------- #
# Prompt and output schema
# --------------------------------------------------------------------------- #
SYSTEM = f"""You extract atomic, literature-traceable claims about idiopathic pulmonary fibrosis \
(IPF) from ONE source document for a curated evidence database.

Rules (non-negotiable):
- Extract only what THIS document reports from its own data. Statements that cite other work \
(background, discussion of prior studies) are NOT claims of this document; skip them.
- One claim = one finding: one relation between entities, in one species and one system. \
Split multi-part findings. Null results ("did not significantly change") are claims: \
direction "unchanged".
- Never merge species. A mouse result and a human result are separate claims.
- Leave a field null rather than guess. Never infer a sample size, never round, never write \
"approximately". If the document gives a range ("4-5 tissues"), put it verbatim in `result` and \
leave integer counts null. Distinguish people (n_subjects) from specimens (n_samples).
- supporting_quote: a VERBATIM span copied character-for-character from the document, at most \
{MAX_QUOTE_WORDS} words, that on its own supports the statement. Prefer the results text or \
figure legend over the abstract.
- result: numbers and p-values exactly as written in the document.
- figure: the label exactly as the document writes it (e.g. "Fig. 1A", "Figure 5C"), or null.
- limitation: what this specific finding does NOT show (e.g. RNA not protein; ex vivo; \
association not causation; tissue-level not cell-type-specific; sponsor-reported, not peer reviewed).
- evidence_class reflects the assay: scRNA-seq/qPCR -> rna_expression; IHC/IF -> protein_in_tissue; \
treatment of explanted human tissue or cells -> perturbation_ex_vivo; treated animals -> \
perturbation_in_vivo; trial endpoints -> clinical_outcome.
- species: "human" for human subjects or human explanted tissue; "in_vitro_human" for human cell \
lines or cultured primary human cells; "mouse"/"rat" for animal work.
- entities: list the genes (official symbol as written), protein complexes (e.g. integrin \
"αvβ6"), drugs (exactly as written, e.g. code names), cell states and organs involved. \
For scRNA-seq measurements, the measured entities are genes even if the paper names the protein.
- funding_statement and author_coi: copy verbatim from the document's funding and \
competing-interest sections, or null if absent. Same values for every claim.
- statement: one plain-language sentence, no hedging words.
- stated_aliases: pairs of names that the document EXPLICITLY states refer to the same drug, \
compound, trial/cohort, gene or cell state (e.g. "Drugname (CODE-123)", "TRIAL (PROTOCOL-ID; \
NCT01234567)"). One pair per row. Do not infer equivalence from context; do not treat a study or \
protocol code that merely contains a drug code (e.g. "CODE-123-109") as a drug alias. \
supporting_quote: a verbatim span containing BOTH names.
"""

ENTITY = L.obj({
    "type": L.enum(["gene", "cell_state", "pathway", "organ", "drug", "cohort", "protein_complex"]),
    "source_label": L.STR,
})
ARM = L.obj({
    "label": L.STR,
    "role": L.enum(["disease", "comparator_disease", "control"]),
    "n_subjects": L.nullable(L.INT),
    "n_samples": L.nullable(L.INT),
})
CLAIM = L.obj({
    "statement": L.STR,
    "entities": L.arr(ENTITY),
    "relation": L.enum(["expresses", "activates", "inhibits", "correlates_with", "differentiates_into",
                        "predicts", "localizes_to", "reduces", "increases"]),
    "direction": L.enum(["up", "down", "unchanged", "n/a"]),
    "evidence_class": L.enum(["rna_expression", "protein_in_tissue", "spatial", "inferred_signalling",
                              "perturbation_ex_vivo", "perturbation_in_vivo", "genetic_association",
                              "clinical_outcome"]),
    "species": L.enum(["human", "mouse", "rat", "in_vitro_human", "other"]),
    "system": L.nullable(L.STR),
    "cohort_arms": L.arr(ARM),
    "n_cells": L.nullable(L.INT),
    "dataset_accession": L.arr(L.STR),
    "assay": L.nullable(L.STR),
    "comparator": L.nullable(L.STR),
    "result": L.nullable(L.STR),
    "limitation": L.nullable(L.STR),
    "figure": L.nullable(L.STR),
    "supporting_quote": L.nullable(L.STR),
})
OUTPUT_SCHEMA = L.obj({
    "funding_statement": L.nullable(L.STR),
    "author_coi": L.nullable(L.STR),
    "claims": L.arr(CLAIM),
    "stated_aliases": L.arr(L.obj({
        "entity_type": L.enum(["drug", "cohort", "gene", "cell_state", "protein_complex", "pathway", "organ"]),
        "name": L.STR,
        "alias": L.STR,
        "supporting_quote": L.STR,
    })),
})


# --------------------------------------------------------------------------- #
# Source context: bibliographic metadata comes from the API cache only
# --------------------------------------------------------------------------- #
@dataclass
class SourceContext:
    text: SourceText
    source: dict
    source_access: str
    peer_reviewed: bool
    funders: list[str] = field(default_factory=list)
    key: str = ""
    source_key: str = ""      # "pmid:<n>" or "url:<url>", the key eval uses for scoping


def paper_context(pmid: str) -> SourceContext:
    rec = load_paper(pmid)
    txt = load_paper_text(pmid)
    first = None
    if rec.author_string:
        first = rec.author_string.split(",")[0].strip()
    peer = not any(t.lower() == "preprint" for t in rec.pub_types)
    return SourceContext(
        text=txt,
        source={
            "pmid": rec.pmid, "pmcid": rec.pmcid, "doi": rec.doi, "journal": rec.journal,
            "year": rec.year, "first_author": first, "retracted": rec.retracted,
            "url": f"https://europepmc.org/article/MED/{rec.pmid}",
            "raw_cache_path": txt.raw_path, "content_sha256": txt.sha256,
            "capture_method": "api",
        },
        source_access=rec.source_access if peer else "preprint",
        peer_reviewed=peer,
        funders=sorted({g["agency"] for g in rec.grants if g.get("agency")}),
        key=f"pmid-{pmid}",
        source_key=f"pmid:{pmid}",
    )


def url_context(url: str, publisher: str | None = None, copies: list[dict] | None = None,
                published_on: str | None = None) -> SourceContext:
    """`copies` are SourceCopy dicts (corroboration only, never cited)."""
    from pipeline.retrieve import read_cache, url_cache_path

    txt = load_url_text(url)
    meta = read_cache(url_cache_path(url))
    return SourceContext(
        text=txt,
        source={"url": url, "publisher": publisher, "published_on": published_on,
                "raw_cache_path": txt.raw_path, "content_sha256": txt.sha256,
                "capture_method": meta.capture_method if meta else None,
                "captured_on": meta.captured_on if meta else None,
                "corroborated_by": copies or None},
        source_access="press_release",
        peer_reviewed=False,
        key="url-" + hashlib.sha256(url.encode()).hexdigest()[:10],
        source_key=f"url:{url}",
    )


# --------------------------------------------------------------------------- #
# Deterministic guards
# --------------------------------------------------------------------------- #
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers_in(s: str) -> set[str]:
    return {m.group(0).replace(",", "") for m in _NUM.finditer(s or "")}


def numbers_supported(value: str, text_numbers: set[str]) -> bool:
    return numbers_in(value) <= text_numbers


def guard_claim(c: dict, src: SourceText, notes: list[str]) -> dict:
    text = src.text
    text_nums = numbers_in(text)
    c = dict(c)

    q = c.get("supporting_quote")
    if q and (len(q.split()) > MAX_QUOTE_WORDS or not quote_in_text(q, text)):
        notes.append("supporting_quote not verbatim in source (or too long); emptied")
        c["supporting_quote"] = None

    if c.get("result") and not numbers_supported(c["result"], text_nums):
        notes.append(f"result contains numbers absent from source; emptied: {c['result']!r}")
        c["result"] = None

    fig = c.get("figure")
    if fig:
        core = re.sub(r"^(fig(ure)?\.?)\s*", "", fig.strip(), flags=re.I)
        if not re.search(r"fig(?:ure)?s?\.?\s*" + re.escape(core), text, re.I):
            notes.append(f"figure label {fig!r} not found in source; emptied")
            c["figure"] = None

    arms = []
    for a in c.get("cohort_arms") or []:
        a = dict(a)
        for k in ("n_subjects", "n_samples"):
            if a.get(k) is not None and str(a[k]) not in text_nums:
                notes.append(f"cohort {a['label']} {k}={a[k]} not in source; emptied")
                a[k] = None
        arms.append(a)
    c["cohort_arms"] = arms
    if c.get("n_cells") is not None and str(c["n_cells"]) not in text_nums:
        notes.append(f"n_cells={c['n_cells']} not in source; emptied")
        c["n_cells"] = None

    acc = []
    for a in c.get("dataset_accession") or []:
        compact = a.replace(" ", "")
        if compact and compact.lower() in normalise(text).replace(" ", ""):
            acc.append(compact)
        else:
            notes.append(f"accession {a!r} not in source; dropped")
    c["dataset_accession"] = acc
    return c


def verbatim_or_none(s: str | None, text: str, label: str, notes: list[str]) -> str | None:
    if s and not quote_in_text(s, text):
        notes.append(f"{label} not verbatim in source; emptied")
        return None
    return s


# --------------------------------------------------------------------------- #
def build_records(out: dict, ctx: SourceContext, registry: Registry, run_id: str
                  ) -> tuple[list[ClaimRecord], list[dict]]:
    text = ctx.text.text
    global_notes: list[str] = []
    funding = verbatim_or_none(out.get("funding_statement"), text, "funding_statement", global_notes)
    coi = verbatim_or_none(out.get("author_coi"), text, "author_coi", global_notes)
    sponsor = None
    if coi:
        sponsor = bool(re.search(r"\b(employee|employed by|holds? shares|stock)\b", coi, re.I)) or None

    records, rejects = [], []
    for i, raw in enumerate(out.get("claims") or []):
        notes = list(global_notes)
        c = guard_claim(raw, ctx.text, notes)
        species = c["species"]
        entities = [registry.resolve(e["type"], e["source_label"], species) for e in c["entities"]]
        provisional = [a for e in entities for a in registry.provisional_aliases_used(e)]
        if provisional:
            notes.append(f"resolved via provisional alias(es): {provisional}")
        cohort = None
        if c["cohort_arms"] or c.get("n_cells") is not None:
            cohort = {"arms": c["cohort_arms"], "n_cells": c.get("n_cells")}
        source = {k: v for k, v in ctx.source.items() if v is not None}
        if c.get("figure"):
            source["figure"] = c["figure"]
        digest = hashlib.sha256(normalise(c["statement"]).encode()).hexdigest()[:8]
        rec = {
            "claim_id": f"{ctx.key}-{slug(c['statement'])[:40].strip('-')}-{digest}",
            "statement": c["statement"],
            "entities": [e.model_dump() for e in entities],
            "relation": c["relation"],
            "direction": c["direction"],
            "evidence_class": c["evidence_class"],
            "species": species,
            "system": c.get("system"),
            "cohort_n": cohort,
            "dataset_accession": c["dataset_accession"],
            "assay": c.get("assay"),
            "comparator": c.get("comparator"),
            "result": c.get("result"),
            "limitation": c.get("limitation"),
            "provenance": {
                "funding_statement": funding, "funders": ctx.funders,
                "author_coi": coi, "sponsor_affiliated": sponsor,
                "peer_reviewed": ctx.peer_reviewed,
            },
            "source": source,
            "source_access": ctx.source_access,
            "supporting_quote": c.get("supporting_quote"),
            "verification_status": "unverified",
            "extraction_run_id": run_id,
        }
        try:
            records.append(ClaimRecord.model_validate(rec))
            if notes:
                rejects.append({"claim_id": rec["claim_id"], "kind": "guard_notes", "notes": notes})
        except ValidationError as e:
            rejects.append({"index": i, "kind": "schema_invalid", "error": str(e), "raw": raw, "notes": notes})
    return records, rejects


def build_aliases(out: dict, ctx: SourceContext, registry: Registry, run_id: str
                  ) -> tuple[list[AliasAssertion], list[dict]]:
    text = ctx.text.text
    aliases, rejects = [], []
    source = {k: v for k, v in ctx.source.items() if v is not None}
    for raw in out.get("stated_aliases") or []:
        name, alias, q = raw["name"].strip(), raw["alias"].strip(), raw.get("supporting_quote")
        notes = []
        if not q or len(q.split()) > MAX_QUOTE_WORDS or not quote_in_text(q, text):
            notes.append("alias quote not verbatim in source (or too long); emptied")
            q = None
        elif normalise(name) not in normalise(q) or normalise(alias) not in normalise(q):
            notes.append("alias quote does not contain both names; emptied")
            q = None
        resolved = None
        for n in (name, alias):
            e = registry.resolve(raw["entity_type"], n, "human")
            if not e.id.startswith(("unresolved:", "gene:")):
                resolved = e.id
                break
        pair = "-".join(sorted([slug(name), slug(alias)]))
        rec = AliasAssertion(
            alias_id=f"{ctx.key}-alias-{pair}"[:120].strip("-"),
            entity_type=raw["entity_type"], name=name, alias=alias, resolved_entity_id=resolved,
            source=source, source_access=ctx.source_access, supporting_quote=q,
            extraction_run_id=run_id,
        )
        aliases.append(rec)
        if notes:
            rejects.append({"alias_id": rec.alias_id, "kind": "alias_guard_notes", "notes": notes})
    return aliases, rejects


def run(contexts: list[SourceContext], client: L.LLM, model: str | None = None,
        registry: Registry | None = None, run_id: str | None = None, write: bool = True) -> dict:
    model = model or L.extract_model()
    registry = registry or Registry.load()
    run_id = run_id or f"ext-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
    all_records, all_rejects, calls, all_aliases = [], [], [], []
    for ctx in contexts:
        user = (
            "Source metadata (from API; do not repeat in claims): "
            f"{json.dumps({k: v for k, v in ctx.source.items() if k != 'corroborated_by'}, default=str)}\n\n"
            f"<document>\n{ctx.text.text}\n</document>"
        )
        try:
            res = client.complete_json(model=model, system=SYSTEM, user=user, schema=OUTPUT_SCHEMA)
        except L.LLMError as e:
            all_rejects.append({"source": ctx.key, "kind": "llm_error", "error": str(e)})
            calls.append({"source": ctx.key, "source_key": ctx.source_key, "error": str(e)})
            continue
        recs, rej = build_records(res.data, ctx, registry, run_id)
        als, arej = build_aliases(res.data, ctx, registry, run_id)
        all_aliases += als
        rej = rej + arej
        all_records += recs
        all_rejects += [{"source": ctx.key, **r} for r in rej]
        calls.append({"source": ctx.key, "source_key": ctx.source_key, "served_model": res.served_model, "request_id": res.request_id,
                      "input_tokens": res.input_tokens, "output_tokens": res.output_tokens,
                      "n_claims": len(recs), "n_aliases": len(als)})

    manifest = {
        "run_id": run_id, "stage": "extract", "model": model,
        "served_models": sorted({c["served_model"] for c in calls if c.get("served_model")}),
        "prompt_sha256": hashlib.sha256((SYSTEM + json.dumps(OUTPUT_SCHEMA, sort_keys=True)).encode()).hexdigest(),
        "source_keys": [c.source_key for c in contexts], "calls": calls,
        "n_records": len(all_records), "n_aliases": len(all_aliases), "n_rejects": len(all_rejects),
    }
    if write:
        DRAFTS.mkdir(parents=True, exist_ok=True)
        RUNS.mkdir(parents=True, exist_ok=True)
        (DRAFTS / f"{run_id}.jsonl").write_text("".join(r.model_dump_json() + "\n" for r in all_records))
        (DRAFTS / f"{run_id}.aliases.jsonl").write_text("".join(a.model_dump_json() + "\n" for a in all_aliases))
        (DRAFTS / f"{run_id}.rejects.jsonl").write_text("".join(json.dumps(r) + "\n" for r in all_rejects))
        (RUNS / f"{run_id}.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return {"manifest": manifest, "records": all_records, "rejects": all_rejects, "aliases": all_aliases}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline.extract")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("paper"); p.add_argument("pmids", nargs="+")
    u = sub.add_parser("url"); u.add_argument("urls", nargs="+"); u.add_argument("--publisher")
    sub.add_parser("beacon", help="the BEACON-IPF release, from its chosen primary copy")
    a = ap.parse_args(argv)
    if a.cmd == "paper":
        ctxs = [paper_context(x) for x in a.pmids]
    elif a.cmd == "url":
        ctxs = [url_context(x, a.publisher) for x in a.urls]
    else:
        from pipeline import sources
        b = sources.beacon()
        if b.pending_manual_capture:
            print("WARNING: Pliant IR manual capture not registered; using newswire reprint", file=sys.stderr)
        ctxs = [url_context(b.url, b.publisher, b.copies, sources.BEACON_PUBLISHED_ON)]
    out = run(ctxs, L.AnthropicLLM())
    m = out["manifest"]
    print(f"{m['run_id']}: {m['n_records']} draft claims, {m['n_rejects']} rejects/notes "
          f"-> data/drafts/{m['run_id']}.jsonl")
    return 0


if __name__ == "__main__":
    sys.exit(main())
