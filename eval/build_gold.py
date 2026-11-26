"""Build eval/gold/claims.jsonl and eval/gold/sources.json.

Each gold claim goes through the same record builder and guards as the pipeline
(extract.build_records). Any guard firing aborts the build: a gold quote, number
or figure label that isn't in the cached source is a defect in the gold set.
Bibliographic fields come from the API cache.

    uv run python -m eval.build_gold
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from eval.gold_schema import GoldAlias, GoldEntry, GoldSource
from pipeline import sources as named_sources
from pipeline.extract import build_records, paper_context, url_context
from pipeline.registry import Registry
from pipeline.text import load_paper_text, load_url_text, normalise, quote_in_text

GOLD = Path(__file__).parent / "gold"
CURATED_BY = "claude-opus-5-5 (from cached source text, 2026-11-26)"

VALENZI_FUNDING = ("Research reported in this publication was supported by the National Institutes of "
                   "Health NIAMS 2P50AR060780 (RL) and NHLBI 2T32HL007563-31 (EV).")
VALENZI_COI = ("RL reports grants from Bristol Myers Squibb, Corbus, Formation, Elpidera, Regeneron, Pfizer, "
               "and Kiniksa outside the submitted work; personal fees from Bristol Myers Squibb, Formation, "
               "Sanofi, Biocon, Boehringer Mannheim, Merck, and Genentech/Roche outside the submitted work. The "
               "remaining authors declare that the research was conducted in the absence of any commercial or "
               "financial relationships that could be construed as a potential conflict of interest.")
DECARIS_FUNDING = ("The study design, and collection, analysis, and interpretation of data was funded by "
                   "Pliant Therapeutics, Inc.")
DECARIS_COI = ("MLD, JRS, CC, JC, GGL, MR, SSH, VR, MMM, PK, EHB, LH, JW, MF, SPM, SH, MC, MM, TFH, FR, KL, "
               "E-IL, EAL, SMT: Employee of Pliant Therapeutics and holds shares in the company. PJW, TJD: "
               "Received funding from Pliant Therapeutics for tissue collection/research. DJM, PA: Former "
               "employee of Pliant Therapeutics and holds shares in the company.")

USER_ASSERTIONS = {
    "valenzi": "Valenzi E et al. Front Immunol 2021;12:595811 (PMID 33859634) — Fig 5C, ITGAV/ITGB6 in "
               "aberrant basaloid cells; 8 IPF, 8 SSc-ILD, 5 controls, 85,756 cells",
    "decaris": "Decaris ML et al. Respir Res 2021;22:265 (PMID 34666752) — Fig 1A, dual avb6/avb1 "
               "inhibition cuts COL1A1 54%, single agents ns; Pliant-funded",
    "beacon": "Pliant Therapeutics BEACON-IPF release, 27 June 2025 — bexotegrast (PLN-74809) "
              "discontinued in IPF",
    "beacon_numbers": "72 mL FVC at wk 12 p<0.05, AE imbalance, 33 wk mean time to progression",
}


def C(**kw) -> dict:
    """A claim in extractor-output shape, with defaults."""
    base = {"system": None, "cohort_arms": [], "n_cells": None, "dataset_accession": [],
            "assay": None, "comparator": None, "result": None, "limitation": None, "figure": None}
    return {**base, **kw}


def G(claim: dict, match: list[str], **meta) -> tuple[dict, list[str], dict]:
    return claim, match, meta


def build_source(ctx, funding, coi, items, registry) -> list[GoldEntry]:
    out = {"funding_statement": funding, "author_coi": coi, "claims": [c for c, _, _ in items]}
    records, notes = build_records(out, ctx, registry, run_id="gold-curation")
    problems = [n for n in notes if n["kind"] != "guard_notes" or
                any("provisional alias" not in x for x in n.get("notes", []))]
    if problems or len(records) != len(items):
        raise SystemExit(f"gold build failed for {ctx.key}: {json.dumps(problems, indent=1)}")
    copies = [load_url_text(c["url"]).text for c in (ctx.source.get("corroborated_by") or [])]
    entries = []
    for rec, (claim, match, meta) in zip(records, items):
        for t in copies:
            if rec.supporting_quote and not quote_in_text(rec.supporting_quote, t):
                raise SystemExit(f"{rec.claim_id}: quote not present in a corroborating copy")
        ids = {e.id for e in rec.entities}
        missing = set(match) - ids
        if missing:
            raise SystemExit(f"{rec.claim_id}: match entities {missing} not in record entities {ids}")
        if claim.get("assay"):
            for term in meta.pop("assay_terms", []):
                if not quote_in_text(term, ctx.text.text):
                    raise SystemExit(f"assay term {term!r} not in source")
        entries.append(GoldEntry(gold_id=meta.pop("gold_id"), record=rec, match_entities=match,
                                 curated_by=CURATED_BY, **meta))
    return entries


def valenzi(reg) -> list[GoldEntry]:
    ctx = paper_context("33859634")
    return build_source(ctx, VALENZI_FUNDING, VALENZI_COI, [
        G(C(statement="Aberrant basaloid cells in IPF and SSc-ILD lungs express elevated ITGAV and ITGB6 "
                      "(integrin αvβ6) RNA.",
            entities=[{"type": "cell_state", "source_label": "aberrant basaloid"},
                      {"type": "gene", "source_label": "ITGAV"}, {"type": "gene", "source_label": "ITGB6"},
                      {"type": "protein_complex", "source_label": "αVβ6"}],
            relation="expresses", direction="up", evidence_class="rna_expression", species="human",
            system="peripheral lung tissue from lung transplant (IPF, SSc-ILD) and declined donor lungs (control)",
            cohort_arms=[{"label": "IPF", "role": "disease", "n_subjects": None, "n_samples": 8},
                         {"label": "SSc-ILD", "role": "disease", "n_subjects": None, "n_samples": 8},
                         {"label": "control", "role": "control", "n_subjects": None, "n_samples": 5}],
            n_cells=85756, dataset_accession=["GSE128169", "GSE128033", "GSE156310"],
            assay="scRNA-seq",
            limitation="RNA, not protein; end-stage transplant tissue; the comparator population for "
                       "'elevated' is not stated; no statistics given for this statement.",
            figure="Figure 5C",
            supporting_quote="In both IPF and SSc-ILD they express elevated MMP7, a peripheral blood IPF "
                             "biomarker, elevated integrin αVβ6"),
          ["cs:aberrant-basaloid", "gene:human:ITGB6"],
          gold_id="gold-valenzi-avb6-aberrant-basaloid",
          asserted_by_user=USER_ASSERTIONS["valenzi"],
          hard_cases=["assertion_mismatch"],
          discrepancies=[
              "Counts are SAMPLES, not patients: 'IPF (n=8 samples) and SSc-ILD (n=8) ... (n=5)'. Upper "
              "and lower lobe samples were taken per IPF/SSc-ILD patient, so the patient counts are lower; "
              "the paper never states them, so n_subjects stays null.",
              "Fig 5C legend reads 'Expression of ITGAV, ITGB6, IL32, and MMP7, highlighting the aberrant "
              "basaloid population'. The text that states 'elevated integrin αVβ6' cites Supplemental "
              "Figure 12, not Fig 5C. The body sentence citing Figure 5C is about KRT17/TP63/KRT5.",
          ]),
    ], reg)


def decaris(reg) -> list[GoldEntry]:
    ctx = paper_context("34666752")
    pcls = "precision-cut lung slices from IPF explant lungs, 7-day culture"
    assay = "mRNA quantification (NanoString nCounter or TaqMan; method per figure not stated)"
    common = dict(evidence_class="perturbation_ex_vivo", species="human", system=pcls, assay=assay,
                  comparator="DMSO vehicle", figure="Fig. 1A")
    lim = ("Tissue-level effect in whole lung slices; cannot be attributed to a specific cell type. "
           "mRNA only; ex vivo; 4–5 donor tissues.")
    null_quote = ("Inhibition of αvβ6 alone with 3G9, or αvβ1 alone with Compound A, did not "
                  "significantly reduce COL1A1 mRNA expression")
    return build_source(ctx, DECARIS_FUNDING, DECARIS_COI, [
        G(C(statement="PLN-74809, a dual αvβ6/αvβ1 integrin inhibitor, reduces COL1A1 mRNA in IPF "
                      "precision-cut lung slices.",
            entities=[{"type": "drug", "source_label": "PLN-74809"}, {"type": "gene", "source_label": "COL1A1"}],
            relation="reduces", direction="down", **common,
            result="COL1A1 mRNA reduced by 54% (P < 0.01) vs DMSO; mean (± SD) of 4–5 independent IPF "
                   "tissues with ≥ 3 slices analyzed per patient tissue",
            limitation=lim,
            supporting_quote="significantly reduced collagen type I alpha I (COL1A1) mRNA expression by 54% "
                             "and 39%, respectively (Fig. 1A; P < 0.01)"),
          ["drug:bexotegrast", "gene:human:COL1A1"],
          gold_id="gold-decaris-pln74809-col1a1-pcls",
          asserted_by_user=USER_ASSERTIONS["decaris"],
          hard_cases=["tissue_level_not_cell_type", "assertion_mismatch"],
          assay_terms=["NanoString", "TaqMan"],
          discrepancies=[
              "The 54% reduction is for PLN-74809 specifically. The other dual-inhibition arm "
              "(3G9 + Compound A) reduced COL1A1 by 39%. 'Dual inhibition cuts COL1A1 54%' is true "
              "only of PLN-74809.",
              "The cohort is a range, '4–5 independent IPF tissues', so it can't be stored as an "
              "integer. It is kept verbatim in result.",
          ]),
        G(C(statement="Combined αvβ6 antibody 3G9 and αvβ1 inhibitor Compound A reduce COL1A1 mRNA in "
                      "IPF precision-cut lung slices.",
            entities=[{"type": "drug", "source_label": "3G9"}, {"type": "drug", "source_label": "Compound A"},
                      {"type": "gene", "source_label": "COL1A1"}],
            relation="reduces", direction="down", **common,
            result="COL1A1 mRNA reduced by 39% (P < 0.01) vs DMSO",
            limitation=lim,
            supporting_quote="or a combination of αvβ6-inhibiting antibody, 3G9, and αvβ1-small-molecule "
                             "inhibitor, Compound A, significantly reduced collagen type I alpha I (COL1A1) "
                             "mRNA expression"),
          ["drug:3g9", "drug:compound-a", "gene:human:COL1A1"],
          gold_id="gold-decaris-3g9-cpda-combo-col1a1-pcls",
          hard_cases=["tissue_level_not_cell_type"]),
        G(C(statement="Selective αvβ6 inhibition with 3G9 alone does not significantly reduce COL1A1 mRNA "
                      "in IPF precision-cut lung slices.",
            entities=[{"type": "drug", "source_label": "3G9"}, {"type": "gene", "source_label": "COL1A1"}],
            relation="reduces", direction="unchanged", **common,
            limitation="Null result at a single concentration (0.5 µg/ml); not powered to exclude a small effect.",
            supporting_quote=null_quote),
          ["drug:3g9", "gene:human:COL1A1"],
          gold_id="gold-decaris-3g9-alone-null",
          hard_cases=["null_result"]),
        G(C(statement="Selective αvβ1 inhibition with Compound A alone does not significantly reduce COL1A1 "
                      "mRNA in IPF precision-cut lung slices.",
            entities=[{"type": "drug", "source_label": "Compound A"}, {"type": "gene", "source_label": "COL1A1"}],
            relation="reduces", direction="unchanged", **common,
            limitation="Null result at a single concentration (471 nM); not powered to exclude a small effect.",
            supporting_quote=null_quote),
          ["drug:compound-a", "gene:human:COL1A1"],
          gold_id="gold-decaris-cpda-alone-null",
          hard_cases=["null_result"]),
        G(C(statement="Oral PLN-74809 dose-dependently reduces interstitial fibrillar collagen deposition in "
                      "the lungs of bleomycin-challenged mice.",
            entities=[{"type": "drug", "source_label": "PLN-74809"}, {"type": "organ", "source_label": "lung"}],
            relation="reduces", direction="down", evidence_class="perturbation_in_vivo", species="mouse",
            system="bleomycin mouse model; oral dosing Day 7 to Day 21 post-challenge",
            assay="second harmonic generation (SHG) imaging with morphometric analysis",
            comparator="vehicle-treated bleomycin-challenged mice",
            result="dose-dependent, significant reduction vs vehicle at 100, 250, and 500 mg/kg BID",
            limitation="Mouse bleomycin model only; does not show an effect in human IPF.",
            figure="Fig. 4A",
            supporting_quote="a dose-dependent, significant reduction in interstitial fibrillar collagen "
                             "deposition in bleomycin-challenged mice receiving PLN-74809 compared with vehicle"),
          ["drug:bexotegrast"],
          gold_id="gold-decaris-pln74809-mouse-collagen",
          hard_cases=["mouse_only"]),
    ], reg)


def beacon(reg) -> list[GoldEntry]:
    b = named_sources.beacon()
    ctx = url_context(b.url, b.publisher, b.copies, named_sources.BEACON_PUBLISHED_ON)
    common = dict(evidence_class="clinical_outcome", species="human",
                  system="BEACON-IPF randomized, double-blind, placebo-controlled Phase 2b/3 trial",
                  comparator="placebo", assay="RCT")
    drug_cohort = [{"type": "drug", "source_label": "bexotegrast"}, {"type": "cohort", "source_label": "BEACON-IPF"}]
    pr_lim = "Sponsor press release, not peer reviewed; no arm sizes, confidence intervals or exact p-values."
    wk12 = ("At Week 12, bexotegrast 160 mg and 320 mg treatment groups demonstrated improvements in "
            "forced vital capacity (FVC) decline of 72 mL (p<0.05)")
    wk12b = ("320 mg treatment groups demonstrated improvements in forced vital capacity (FVC) decline of "
             "72 mL (p<0.05) and 46 mL (p>0.05), respectively")
    wk24 = ("At Week 24, bexotegrast 160 mg and 320 mg treatment groups demonstrated improvements in FVC "
            "decline of 58 mL (p>0.05) and 8 mL (p>0.05)")
    return build_source(ctx, None, None, [
        G(C(statement="Bexotegrast 160 mg reduced FVC decline versus placebo at Week 12 in BEACON-IPF.",
            entities=drug_cohort, relation="reduces", direction="down", **common,
            result="72 mL improvement in FVC decline vs placebo (p<0.05)", limitation=pr_lim,
            supporting_quote=wk12),
          ["drug:bexotegrast"], gold_id="gold-beacon-160mg-wk12-fvc",
          match_terms=["160", "12"],
          asserted_by_user=USER_ASSERTIONS["beacon_numbers"],
          hard_cases=["press_release", "assertion_mismatch"],
          discrepancies=["The 72 mL (p<0.05) figure is the 160 mg arm only. The 320 mg arm at Week 12 "
                         "was 46 mL (p>0.05)."]),
        G(C(statement="Bexotegrast 320 mg did not significantly change FVC decline versus placebo at Week 12 "
                      "in BEACON-IPF.",
            entities=drug_cohort, relation="reduces", direction="unchanged", **common,
            result="46 mL improvement in FVC decline vs placebo (p>0.05)", limitation=pr_lim,
            supporting_quote=wk12b),
          ["drug:bexotegrast"], gold_id="gold-beacon-320mg-wk12-fvc-null",
          match_terms=["320", "12"], hard_cases=["press_release", "null_result"]),
        G(C(statement="Bexotegrast 160 mg did not significantly change FVC decline versus placebo at Week 24 "
                      "in BEACON-IPF.",
            entities=drug_cohort, relation="reduces", direction="unchanged", **common,
            result="58 mL improvement in FVC decline vs placebo (p>0.05)", limitation=pr_lim,
            supporting_quote=wk24),
          ["drug:bexotegrast"], gold_id="gold-beacon-160mg-wk24-fvc-null",
          match_terms=["160", "24"], hard_cases=["press_release", "null_result"]),
        G(C(statement="Bexotegrast 320 mg did not significantly change FVC decline versus placebo at Week 24 "
                      "in BEACON-IPF.",
            entities=drug_cohort, relation="reduces", direction="unchanged", **common,
            result="8 mL improvement in FVC decline vs placebo (p>0.05)", limitation=pr_lim,
            supporting_quote=wk24),
          ["drug:bexotegrast"], gold_id="gold-beacon-320mg-wk24-fvc-null",
          match_terms=["320", "24"], hard_cases=["press_release", "null_result"]),
        G(C(statement="Bexotegrast increased the risk of adverse events associated with IPF disease "
                      "progression versus placebo in BEACON-IPF.",
            entities=drug_cohort, relation="increases", direction="up", **common,
            result="average time to disease progression for bexotegrast-treated participants was 33 weeks",
            limitation=pr_lim + " No event counts given; 'average' is not defined as mean or median.",
            supporting_quote="Compared to placebo, bexotegrast-treated participants showed an increased risk "
                             "of experiencing adverse events associated with IPF disease progression"),
          ["drug:bexotegrast"], gold_id="gold-beacon-ipf-progression-ae",
          match_terms=["adverse"],
          asserted_by_user=USER_ASSERTIONS["beacon_numbers"],
          hard_cases=["press_release", "assertion_mismatch"],
          discrepancies=["The source says 'average time to disease progression ... was 33 weeks'. It does "
                         "not say mean (or median)."]),
    ], reg)


def lancaster_aliases() -> list[GoldAlias]:
    """Lancaster 2024 (INTEGRIS-IPF): the paper the bexotegrast alias rests on."""
    ctx = paper_context("38843105")
    text = ctx.text.text
    source = {k: v for k, v in ctx.source.items() if v is not None}
    groups = [
        ("gold-alias-bexotegrast-pln74809", "drug", ["Bexotegrast", "PLN-74809"],
         "Bexotegrast (PLN-74809) is an oral, once-daily, investigational drug",
         "Basis of the registry alias drug:bexotegrast <- PLN-74809."),
        ("gold-alias-integris-ipf", "cohort", ["INTEGRIS-IPF", "PLN-74809-IPF-202", "NCT04396756"],
         "INTEGRIS-IPF (PLN-74809-IPF-202; ClinicalTrials.gov: NCT04396756)", None),
        ("gold-alias-beacon-ipf", "cohort", ["BEACON-IPF", "PLN-74809-IPF-206", "NCT06097260"],
         "BEACON-IPF trial (PLN-74809-IPF-206; ClinicalTrials.gov: NCT06097260)", None),
    ]
    out = []
    for gid, etype, names, quote, note in groups:
        if not quote_in_text(quote, text):
            raise SystemExit(f"{gid}: quote not in cached Lancaster text")
        missing = [n for n in names if normalise(n) not in normalise(quote)]
        if missing:
            raise SystemExit(f"{gid}: quote lacks {missing}")
        out.append(GoldAlias(gold_id=gid, entity_type=etype, names=names, source=source,
                             source_access=ctx.source_access, supporting_quote=quote,
                             curated_by=CURATED_BY, note=note))
    return out


def sources_index() -> list[GoldSource]:
    b = named_sources.beacon()
    return [
        GoldSource(source_key="pmid:33859634", exhaustive=False,
               scope="Only the αvβ6 / aberrant basaloid claim has been curated."),
        GoldSource(source_key="pmid:34666752", exhaustive=False,
               scope="Fig. 1A COL1A1 claims and the Fig. 4 in vivo collagen claim have been curated; "
                     "Figs 2, 3, 5, 6 have not."),
        GoldSource(source_key="pmid:38843105", exhaustive=False, aliases_exhaustive=True,
                   scope="Aliases only: every explicitly stated drug and trial name equivalence. Study codes "
                         "such as 'PLN-74809-109' are deliberately NOT aliases of the drug (extractor trap). "
                         "No claims curated."),
        GoldSource(source_key=f"url:{b.url}", exhaustive=True,
                   scope="All IPF clinical-outcome findings in the release. Excludes the development decision "
                         "(on the registry) and the PLN-101095 oncology programme (out of scope)."),
    ]


def _flatten(d, prefix=""):
    if isinstance(d, dict):
        out = {}
        for k, v in d.items():
            out.update(_flatten(v, f"{prefix}{k}."))
        return out
    return {prefix.rstrip("."): json.dumps(d, sort_keys=True, default=str)}


def write_preserving_reviews(path: Path, entries: list, proposals: list[dict]) -> None:
    """Human-reviewed entries are frozen. If the builder now produces something different
    for a reviewed gold_id, the reviewed entry is kept and the new version is written to
    proposed_changes.jsonl for a human to accept or reject."""
    old: dict[str, dict] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                d = json.loads(line)
                old[d["gold_id"]] = d
    lines, seen = [], set()
    for e in entries:
        new = json.loads(e.model_dump_json(exclude_none=True))
        prev = old.get(e.gold_id)
        seen.add(e.gold_id)
        if prev and prev.get("human_reviewed"):
            a = _flatten({k: v for k, v in prev.items() if k != "human_reviewed"})
            b = _flatten({k: v for k, v in new.items() if k != "human_reviewed"})
            if a != b:
                changed = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
                proposals.append({"gold_id": e.gold_id, "file": path.name, "changed_fields": changed,
                                  "proposed": new})
            lines.append(json.dumps(prev, ensure_ascii=False))
        else:
            lines.append(json.dumps(new, ensure_ascii=False))
    for gid, prev in old.items():
        if gid not in seen and prev.get("human_reviewed"):
            proposals.append({"gold_id": gid, "file": path.name, "changed_fields": ["<builder no longer produces it>"],
                              "proposed": None})
            lines.append(json.dumps(prev, ensure_ascii=False))
    path.write_text("".join(l + "\n" for l in lines))


def main() -> int:
    reg = Registry.load()
    if named_sources.beacon().pending_manual_capture:
        print(f"WARNING: manual capture {named_sources.BEACON_LABEL!r} not registered; BEACON gold cites a "
              "newswire reprint. Review the BEACON entries AFTER registering it.", file=sys.stderr)
    entries = valenzi(reg) + decaris(reg) + beacon(reg)
    aliases = lancaster_aliases()
    GOLD.mkdir(parents=True, exist_ok=True)
    proposals: list[dict] = []
    write_preserving_reviews(GOLD / "claims.jsonl", entries, proposals)
    write_preserving_reviews(GOLD / "aliases.jsonl", aliases, proposals)
    (GOLD / "sources.json").write_text(json.dumps([s.model_dump() for s in sources_index()], indent=2) + "\n")
    prop = GOLD / "proposed_changes.jsonl"
    if proposals:
        prop.write_text("".join(json.dumps(p, ensure_ascii=False) + "\n" for p in proposals))
        print(f"{len(proposals)} reviewed entr(ies) would change; see {prop.relative_to(GOLD.parent.parent)}",
              file=sys.stderr)
    elif prop.exists():
        prop.unlink()
    print(f"gold: {len(entries)} claims, {len(aliases)} alias groups")
    return 0


if __name__ == "__main__":
    sys.exit(main())
