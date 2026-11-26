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

from eval.gold_schema import GoldAlias, GoldEntry, GoldSource
from pipeline.retrieve import ROOT, RetrievalError, load_paper
from pipeline.text import load_paper_text, load_url_text, normalise, quote_in_text
from schema.migrations import migrate
from schema.models import AliasAssertion, ClaimRecord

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


def load_gold_aliases(gold_dir: Path = GOLD_DIR) -> list[GoldAlias]:
    return [GoldAlias.model_validate_json(l)
            for p in sorted(gold_dir.glob("aliases*.jsonl")) for l in p.read_text().splitlines() if l.strip()]


def load_aliases(path: Path) -> list[AliasAssertion]:
    if not path.exists():
        return []
    return [AliasAssertion.model_validate_json(l) for l in path.read_text().splitlines() if l.strip()]


def alias_source_key(x) -> str:
    return f"pmid:{x.source.pmid}" if x.source.pmid else f"url:{x.source.url}"


def score_aliases(preds: list[AliasAssertion], gold: list[GoldAlias], sources: dict[str, GoldSource],
                  processed: set[str] | None = None) -> dict:
    """A predicted pair is correct when both names fall in one gold group from the same source.
    A gold group is recalled when the correct predicted pairs connect all of its names."""
    processed = set(processed or ()) | {alias_source_key(p) for p in preds}
    scope = [g for g in gold if alias_source_key(g) in processed]
    tp_preds, recalled = set(), 0
    for g in scope:
        names = {normalise(n) for n in g.names}
        parent = {n: n for n in names}

        def find(x):
            while parent[x] != x:
                x = parent[x]
            return x

        for i, p in enumerate(preds):
            a, b = normalise(p.name), normalise(p.alias)
            if alias_source_key(p) == alias_source_key(g) and a in names and b in names and a != b:
                tp_preds.add(i)
                parent[find(a)] = find(b)
        if len({find(n) for n in names}) == 1:
            recalled += 1
    exh = [i for i, p in enumerate(preds)
           if sources.get(alias_source_key(p)) and sources[alias_source_key(p)].aliases_exhaustive]
    ratio = lambda a, b: round(a / b, 4) if b else None
    return {
        "n_predicted_pairs": len(preds),
        "n_gold_groups_in_scope": len(scope),
        "recall_groups": ratio(recalled, len(scope)),
        "precision_exhaustive_sources": ratio(sum(i in tp_preds for i in exh), len(exh)),
        "false_pairs_on_exhaustive_sources": [f"{preds[i].name} = {preds[i].alias}" for i in exh if i not in tp_preds],
    }


def evaluate(drafts: list[ClaimRecord], evidence: list[ClaimRecord] | None,
             gold: list[GoldEntry], sources: dict[str, GoldSource],
             processed: set[str] | None = None,
             pred_aliases: list[AliasAssertion] | None = None,
             alias_evidence: list[AliasAssertion] | None = None,
             gold_aliases: list[GoldAlias] | None = None,
             parse_metrics: dict | None = None) -> dict:
    """Scores ONLY human-reviewed gold. Gold a model derived from the same cached text the
    pipeline reads is circular, so unreviewed entries are reported as counts but never scored."""
    reviewed = [g for g in gold if g.human_reviewed]
    reviewed_aliases = [g for g in (gold_aliases or []) if g.human_reviewed]
    status = {r.claim_id: r for r in (evidence or [])}
    after = [status[d.claim_id] for d in drafts if d.claim_id in status and status[d.claim_id].verification_status == "verified"]
    astatus = {a.alias_id: a for a in (alias_evidence or [])}
    a_after = [astatus[a.alias_id] for a in (pred_aliases or [])
               if a.alias_id in astatus and astatus[a.alias_id].verification_status == "verified"]
    withheld = None if reviewed else "no human-reviewed gold claims; scoring would be circular"
    return {
        "date": date.today().isoformat(),
        "gold_size": len(gold),
        "gold_human_reviewed": len(reviewed),
        "gold_alias_groups": len(gold_aliases or []),
        "gold_alias_groups_human_reviewed": len(reviewed_aliases),
        "metrics_reportable": len(reviewed) >= MIN_GOLD_FOR_METRICS,
        # First-class, gold-independent: a model that cannot produce valid JSON is a different
        # failure from a model that extracts wrongly.
        "parse_metrics": parse_metrics or {},
        "withheld_reason": withheld,
        "processed_sources": sorted(set(processed or ()) | {source_key(d) for d in drafts}),
        "n_drafts": len(drafts),
        "verification_status_counts": dict(Counter(status[d.claim_id].verification_status
                                                   for d in drafts if d.claim_id in status)),
        "before_verification": score(drafts, reviewed, sources, processed) if reviewed else None,
        "after_verification": score(after, reviewed, sources, processed) if reviewed and evidence is not None else None,
        "aliases_before_verification": score_aliases(pred_aliases or [], reviewed_aliases, sources, processed)
        if reviewed_aliases else None,
        "aliases_after_verification": score_aliases(a_after, reviewed_aliases, sources, processed)
        if reviewed_aliases and alias_evidence is not None else None,
    }


def collect_parse_metrics(draft_paths: list[Path], evidence: list[ClaimRecord] | None) -> dict:
    runs = ROOT / "data" / "runs"
    out: dict = {}
    for p in draft_paths:
        mf = runs / f"{p.stem}.json"
        if mf.exists():
            m = json.loads(mf.read_text())
            out.setdefault("extraction", {})[p.stem] = {"model": m.get("model"), **(m.get("parse_metrics") or {})}
    ids = {d.stem for d in draft_paths}
    ver_runs = {r.verification_run_id for r in (evidence or []) if r.extraction_run_id in ids and r.verification_run_id}
    for rid in sorted(ver_runs):
        mf = runs / f"{rid}.json"
        if mf.exists():
            m = json.loads(mf.read_text())
            out.setdefault("verification", {})[rid] = {"model": m.get("model"), **(m.get("parse_metrics") or {})}
            if m.get("audit"):
                out.setdefault("audit", {})[rid] = {"model": m["audit"].get("audit_model"),
                                                    "disagreement_rate": m["audit"].get("disagreement_rate"),
                                                    **(m["audit"].get("parse_metrics") or {})}
    return out


def _parse_rows(pm: dict) -> list[str]:
    rows = []
    for stage in ("extraction", "verification", "audit"):
        for run_id, v in (pm.get(stage) or {}).items():
            model = v.get("model") or {}
            mid = model.get("id") if isinstance(model, dict) else model
            rows.append(f"| {stage} | `{mid}` | {v.get('calls')} | {v.get('parse_failure_rate')} | "
                        f"{v.get('final_parse_failure_rate')} | {v.get('refusals')} |")
    if not rows:
        return []
    return ["", "**Parse reliability** (independent of gold; a model that can't produce valid JSON is a "
                "different failure from one that extracts wrongly):", "",
            "| stage | model | calls | calls with any parse/schema failure | failed after retries | refusals |",
            "|---|---|---|---|---|---|"] + rows


def readme_block(report: dict | None, gold: list[GoldEntry]) -> str:
    reviewed = sum(g.human_reviewed for g in gold)
    n = reviewed  # only reviewed entries count toward the threshold
    hard = Counter(h for g in gold for h in g.hard_cases)
    lines = [README_START, "", f"_Last updated: {date.today().isoformat()}_", "",
             f"**Gold set:** {len(gold)} claims ({reviewed} human-reviewed). Hard cases: "
             + ", ".join(f"{k} × {v}" for k, v in sorted(hard.items())) + "."]
    if n < MIN_GOLD_FOR_METRICS or report is None or not report.get("before_verification"):
        lines += ["", f"**Precision, recall and citation error rate are withheld** until "
                      f"{MIN_GOLD_FOR_METRICS} gold claims are human-reviewed ({n}/{MIN_GOLD_FOR_METRICS}). "
                      "Unreviewed gold was derived from the same cached text the pipeline reads, so "
                      "scoring against it would be circular; and a number over a handful of claims is noise."]
    else:
        b, a = report["before_verification"], report["after_verification"] or {}
        lines += ["", "| | before verification | after verification |", "|---|---|---|"]
        for k, label in [("precision_exhaustive_sources", "precision (exhaustive sources)"),
                         ("recall", "recall"), ("citation_error_rate", "citation error rate"),
                         ("n_predictions", "claims")]:
            lines.append(f"| {label} | {b.get(k)} | {a.get(k)} |")
    lines += _parse_rows((report or {}).get("parse_metrics") or {})
    lines += ["", README_END]
    return "\n".join(lines)


def write_readme(block: str, path: Path | None = None) -> None:
    path = path or README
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
        pred_aliases = [x for p in a.drafts for x in load_aliases(p.with_name(p.stem + ".aliases.jsonl"))]
        alias_ev_path = ROOT / "data" / "aliases.jsonl"
        report = evaluate(drafts, evidence, gold, sources, processed, pred_aliases,
                          load_aliases(alias_ev_path) if alias_ev_path.exists() else None,
                          load_gold_aliases(), collect_parse_metrics(a.drafts, evidence))
        REPORTS.mkdir(parents=True, exist_ok=True)
        out = REPORTS / f"{date.today().isoformat()}-{a.drafts[0].stem}.json"
        out.write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps({k: v for k, v in report.items()}, indent=2))
        print(f"\nreport written to {out.relative_to(ROOT)}")
    if not (report or {}).get("metrics_reportable", False):
        n_rev = sum(g.human_reviewed for g in gold)
        print(f"\n{n_rev}/{len(gold)} gold claims human-reviewed (< {MIN_GOLD_FOR_METRICS}): metrics are NOT "
              "reportable" + ("; precision/recall not computed at all (circular)" if not n_rev else ""),
              file=sys.stderr)
    if a.write_readme:
        write_readme(readme_block(report, gold))
        print("README measurement section updated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
