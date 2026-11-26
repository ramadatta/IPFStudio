"""Score pipeline output against the gold set.

    uv run python -m eval.metrics --drafts data/drafts/<ext_run>.jsonl [--evidence data/evidence.jsonl]
                                  [--write-readme]

BEFORE verification = every draft from the extraction run.
AFTER verification  = those same claims whose status in evidence.jsonl is `verified`.

Matching (one-to-one, maximum bipartite): a prediction matches a gold claim when it
has the same source, species and direction, its entity ids include all of the gold
entry's `match_entities`, and its statement + result contain every `match_terms` entry.

precision  = matched predictions / predictions, computed only on sources whose gold
             is marked exhaustive (elsewhere an unmatched prediction may simply be uncurated)
recall     = matched gold / gold claims, for sources the run processed
citation error rate = predictions with a defective citation / predictions on gold sources.
             A citation is defective if any of these hold:
               (a) supporting_quote is missing or not verbatim in the cached source
               (b) pmid/doi disagree with the cached API record
               (c) matched, but the figure label differs from gold's (when both are set)
               (d) unmatched on an exhaustive source (the source does not contain the claim)

No precision or recall is written to the README until the gold set has >= 50 claims.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

from eval.gold_schema import GoldEntry, GoldSource
from pipeline.retrieve import ROOT, RetrievalError, load_paper
from pipeline.text import load_paper_text, load_url_text, normalise, quote_in_text
from schema.migrations import migrate
from schema.models import ClaimRecord

GOLD_DIR = Path(__file__).parent / "gold"
REPORTS = Path(__file__).parent / "reports"
README = ROOT / "README.md"
MIN_GOLD_FOR_METRICS = 50
README_START, README_END = "<!-- metrics:start -->", "<!-- metrics:end -->"


def source_key(r: ClaimRecord) -> str:
    return f"pmid:{r.source.pmid}" if r.source.pmid else f"url:{r.source.url}"


def norm_fig(f: str | None) -> str | None:
    if not f:
        return None
    return re.sub(r"^(fig(ure)?s?\.?)", "", f.strip().lower().replace(" ", ""))


def load_gold(gold_dir: Path = GOLD_DIR) -> tuple[list[GoldEntry], dict[str, GoldSource]]:
    entries = []
    for p in sorted(gold_dir.glob("claims*.jsonl")):
        for line in p.read_text().splitlines():
            if line.strip():
                raw = json.loads(line)
                raw["record"] = migrate(raw["record"]).model_dump(mode="json")
                entries.append(GoldEntry.model_validate(raw))
    srcs_path = gold_dir / "sources.json"
    srcs = [GoldSource.model_validate(s) for s in json.loads(srcs_path.read_text())] if srcs_path.exists() else []
    return entries, {s.source_key: s for s in srcs}


def load_jsonl(path: Path) -> list[ClaimRecord]:
    return [migrate(json.loads(l)) for l in path.read_text().splitlines() if l.strip()]


def is_match(pred: ClaimRecord, g: GoldEntry) -> bool:
    gr = g.record
    if source_key(pred) != source_key(gr) or pred.species != gr.species or pred.direction != gr.direction:
        return False
    if not set(g.match_entities) <= {e.id for e in pred.entities}:
        return False
    hay = normalise(f"{pred.statement} {pred.result or ''}")
    return all(normalise(t) in hay for t in g.match_terms)


def max_matching(preds: list[ClaimRecord], gold: list[GoldEntry]) -> dict[int, int]:
    """pred index -> gold index; maximum bipartite matching via augmenting paths."""
    adj = {i: [j for j, g in enumerate(gold) if is_match(p, g)] for i, p in enumerate(preds)}
    gold_to_pred: dict[int, int] = {}

    def augment(i: int, seen: set[int]) -> bool:
        for j in adj[i]:
            if j in seen:
                continue
            seen.add(j)
            if j not in gold_to_pred or augment(gold_to_pred[j], seen):
                gold_to_pred[j] = i
                return True
        return False

    for i in adj:
        augment(i, set())
    return {i: j for j, i in gold_to_pred.items()}


_text_cache: dict[str, str] = {}


def cached_text(r: ClaimRecord) -> str | None:
    k = source_key(r)
    if k not in _text_cache:
        try:
            _text_cache[k] = load_paper_text(r.source.pmid).text if r.source.pmid else load_url_text(str(r.source.url)).text
        except (FileNotFoundError, RetrievalError):
            _text_cache[k] = None
    return _text_cache[k]


def citation_defects(pred: ClaimRecord, gold: GoldEntry | None, exhaustive: bool) -> list[str]:
    d = []
    text = cached_text(pred)
    if not pred.supporting_quote:
        d.append("no_quote")
    elif text is None or not quote_in_text(pred.supporting_quote, text):
        d.append("quote_not_verbatim")
    if pred.source.pmid:
        try:
            api = load_paper(pred.source.pmid)
            if pred.source.doi and api.doi and pred.source.doi.lower() != api.doi.lower():
                d.append("doi_mismatch")
        except RetrievalError:
            d.append("source_not_cached")
    if gold is not None:
        gf, pf = norm_fig(gold.record.source.figure), norm_fig(pred.source.figure)
        if gf and pf and gf != pf:
            d.append("figure_mismatch")
    elif exhaustive:
        d.append("not_in_source_per_gold")
    return d


def score(preds: list[ClaimRecord], gold: list[GoldEntry], sources: dict[str, GoldSource],
          processed: set[str] | None = None) -> dict:
    """`processed` = source keys the extraction run attempted (from its manifest). A source that
    yielded zero claims must still count against recall, so never infer it from preds alone."""
    processed = set(processed or ()) | {source_key(p) for p in preds}
    gold_scope = [g for g in gold if source_key(g.record) in processed]
    match = max_matching(preds, gold_scope)
    gold_keys = {source_key(g.record) for g in gold}

    exh = [i for i, p in enumerate(preds) if sources.get(source_key(p)) and sources[source_key(p)].exhaustive]
    tp_exh = sum(1 for i in exh if i in match)
    on_gold_sources = [i for i, p in enumerate(preds) if source_key(p) in gold_keys]

    defects: dict[str, list[str]] = {}
    for i in on_gold_sources:
        p = preds[i]
        g = gold_scope[match[i]] if i in match else None
        ex = bool(sources.get(source_key(p)) and sources[source_key(p)].exhaustive)
        dd = citation_defects(p, g, ex)
        if dd:
            defects[p.claim_id] = dd

    matched_pairs = [(preds[i], gold_scope[j]) for i, j in match.items()]
    hard = Counter(h for g in gold_scope for h in g.hard_cases)
    hard_hit = Counter(h for _, g in matched_pairs for h in g.hard_cases)

    def ratio(a, b):
        return round(a / b, 4) if b else None

    return {
        "n_predictions": len(preds),
        "n_gold_in_scope": len(gold_scope),
        "n_matched": len(match),
        "precision_exhaustive_sources": ratio(tp_exh, len(exh)),
        "n_predictions_on_exhaustive_sources": len(exh),
        "recall": ratio(len(match), len(gold_scope)),
        "citation_error_rate": ratio(len(defects), len(on_gold_sources)),
        "n_predictions_on_gold_sources": len(on_gold_sources),
        "citation_defects": defects,
        "attribute_agreement_on_matched": {
            "relation": ratio(sum(p.relation == g.record.relation for p, g in matched_pairs), len(matched_pairs)),
            "evidence_class": ratio(sum(p.evidence_class == g.record.evidence_class for p, g in matched_pairs), len(matched_pairs)),
        },
        "recall_by_hard_case": {h: ratio(hard_hit[h], n) for h, n in sorted(hard.items())},
        "matches": {preds[i].claim_id: gold_scope[j].gold_id for i, j in match.items()},
        "missed_gold": [g.gold_id for j, g in enumerate(gold_scope) if j not in match.values()],
    }


def evaluate(drafts: list[ClaimRecord], evidence: list[ClaimRecord] | None,
             gold: list[GoldEntry], sources: dict[str, GoldSource],
             processed: set[str] | None = None) -> dict:
    status = {r.claim_id: r for r in (evidence or [])}
    after = [status[d.claim_id] for d in drafts if d.claim_id in status and status[d.claim_id].verification_status == "verified"]
    return {
        "date": date.today().isoformat(),
        "gold_size": len(gold),
        "gold_human_reviewed": sum(g.human_reviewed for g in gold),
        "metrics_reportable": len(gold) >= MIN_GOLD_FOR_METRICS,
        "processed_sources": sorted(set(processed or ()) | {source_key(d) for d in drafts}),
        "before_verification": score(drafts, gold, sources, processed),
        "after_verification": score(after, gold, sources, processed) if evidence is not None else None,
        "verification_status_counts": dict(Counter(status[d.claim_id].verification_status
                                                   for d in drafts if d.claim_id in status)),
    }


def readme_block(report: dict | None, gold: list[GoldEntry]) -> str:
    n = len(gold)
    reviewed = sum(g.human_reviewed for g in gold)
    hard = Counter(h for g in gold for h in g.hard_cases)
    lines = [README_START, "", f"_Last updated: {date.today().isoformat()}_", "",
             f"**Gold set:** {n} claims ({reviewed} human-reviewed). Hard cases: "
             + ", ".join(f"{k} × {v}" for k, v in sorted(hard.items())) + "."]
    if n < MIN_GOLD_FOR_METRICS or report is None:
        lines += ["", f"**Precision, recall and citation error rate are withheld** until the gold set "
                      f"reaches {MIN_GOLD_FOR_METRICS} claims ({n}/{MIN_GOLD_FOR_METRICS}). A number "
                      f"computed over {n} claims is noise."]
    else:
        b, a = report["before_verification"], report["after_verification"] or {}
        lines += ["", "| | before verification | after verification |", "|---|---|---|"]
        for k, label in [("precision_exhaustive_sources", "precision (exhaustive sources)"),
                         ("recall", "recall"), ("citation_error_rate", "citation error rate"),
                         ("n_predictions", "claims")]:
            lines.append(f"| {label} | {b.get(k)} | {a.get(k)} |")
    lines += ["", README_END]
    return "\n".join(lines)


def write_readme(block: str, path: Path = README) -> None:
    text = path.read_text() if path.exists() else ""
    if README_START in text and README_END in text:
        pre, rest = text.split(README_START, 1)
        _, post = rest.split(README_END, 1)
        text = pre + block + post
    else:
        text = text.rstrip() + "\n\n## Measurement\n\n" + block + "\n"
    path.write_text(text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eval.metrics")
    ap.add_argument("--drafts", type=Path, nargs="*", default=[])
    ap.add_argument("--evidence", type=Path, default=ROOT / "data" / "evidence.jsonl")
    ap.add_argument("--write-readme", action="store_true")
    a = ap.parse_args(argv)
    gold, sources = load_gold()
    report = None
    if a.drafts:
        drafts = [r for p in a.drafts for r in load_jsonl(p)]
        evidence = load_jsonl(a.evidence) if a.evidence.exists() else None
        processed: set[str] = set()
        for p in a.drafts:
            manifest = ROOT / "data" / "runs" / f"{p.stem}.json"
            if manifest.exists():
                processed |= set(json.loads(manifest.read_text()).get("source_keys", []))
            else:
                print(f"warning: no run manifest for {p.name}; recall scope inferred from claims",
                      file=sys.stderr)
        report = evaluate(drafts, evidence, gold, sources, processed)
        REPORTS.mkdir(parents=True, exist_ok=True)
        out = REPORTS / f"{date.today().isoformat()}-{a.drafts[0].stem}.json"
        out.write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps({k: v for k, v in report.items()}, indent=2))
        print(f"\nreport written to {out.relative_to(ROOT)}")
    if not (report or {}).get("metrics_reportable", False):
        print(f"\ngold set has {len(gold)} claims (< {MIN_GOLD_FOR_METRICS}): metrics are NOT reportable",
              file=sys.stderr)
    if a.write_readme:
        write_readme(readme_block(report, gold))
        print("README measurement section updated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
