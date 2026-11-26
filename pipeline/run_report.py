"""Summarise one extract + verify cycle: drafts vs verified, with every non-verified
outcome and every extraction reject bucketed by reason (refusals broken out by category).

    uv run python -m pipeline.run_report <ext-run-id> [--verify-run <ver-run-id>]

Writes data/runs/<ext-run-id>.report.md and prints it.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict

from pipeline.retrieve import ROOT
from schema.migrations import migrate

RUNS = ROOT / "data" / "runs"
DRAFTS = ROOT / "data" / "drafts"

# (bucket, regex over the reason text); first match wins
REASON_BUCKETS = [
    ("refusal", r"model refused \(category=([^)]*)\)"),
    ("verifier served by extraction model", r"served by .* the extraction model"),
    ("source bytes changed (sha256)", r"sha256 mismatch"),
    ("source not available", r"source not available"),
    ("rate limited / API / connection error", r"rate limited|API error|connection error|max_tokens|invalid JSON|no text block"),
    ("verifier quote not located in source", r"not found verbatim|no verifier quote contains both"),
    ("source retracted", r"source is retracted"),
    ("cited from other work", r"cited from other work"),
    ("species mismatch", r"species: claim="),
    ("direction mismatch", r"direction: claim="),
    ("source does not say this", r"verdict=not_found|verdict=not_stated"),
    ("contradicted by source", r"verdict=contradicted"),
    ("partially supported", r"verdict=partially_supported"),
]


def bucket(reason: str | None) -> str:
    if not reason:
        return "(no reason)"
    for name, pat in REASON_BUCKETS:
        m = re.search(pat, reason)
        if m:
            return f"refusal: {m.group(1) or 'uncategorised'}" if name == "refusal" else name
    return "other"


def load_jsonl(path):
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else []


def build(ext_run: str, ver_run: str | None) -> str:
    ext_m = json.loads((RUNS / f"{ext_run}.json").read_text())
    drafts = [migrate(d) for d in load_jsonl(DRAFTS / f"{ext_run}.jsonl")]
    aliases = load_jsonl(DRAFTS / f"{ext_run}.aliases.jsonl")
    rejects = load_jsonl(DRAFTS / f"{ext_run}.rejects.jsonl")
    evidence = {r["claim_id"]: r for r in load_jsonl(ROOT / "data" / "evidence.jsonl")}
    alias_ev = {r["alias_id"]: r for r in load_jsonl(ROOT / "data" / "aliases.jsonl")}

    L = [f"# Run report: {ext_run}", ""]
    L += [f"- extraction model: `{ext_m.get('model')}` (served: {', '.join(ext_m.get('served_models', [])) or 'n/a'})"]
    if ver_run and (RUNS / f"{ver_run}.json").exists():
        vm = json.loads((RUNS / f"{ver_run}.json").read_text())
        L += [f"- verification model: `{vm.get('model')}` (served: {', '.join(vm.get('served_models', [])) or 'n/a'})"]
    L += ["", "## Extraction", "", "| source | drafts | aliases | error |", "|---|---|---|---|"]
    for c in ext_m.get("calls", []):
        L.append(f"| {c.get('source_key') or c.get('source')} | {c.get('n_claims', 0)} | {c.get('n_aliases', 0)} | "
                 f"{bucket(c['error']) + ': ' + c['error'] if c.get('error') else ''} |")
    kinds = Counter(r.get("kind") for r in rejects)
    guard_notes = Counter()
    for r in rejects:
        for n in r.get("notes", []):
            guard_notes[re.sub(r"[:=].*", "", n)] += 1
    L += ["", f"Rejects by kind: {dict(kinds) or 'none'}", ""]
    if guard_notes:
        L += ["Fields emptied by guards (count):", ""] + [f"- {k}: {v}" for k, v in guard_notes.most_common()] + [""]

    def status_section(title, items, ev, key):
        rows = [ev.get(x[key]) for x in items]
        done = [r for r in rows if r and (ver_run is None or r.get("verification_run_id") == ver_run)]
        st = Counter(r["verification_status"] for r in done)
        out = ["", f"## {title}", "",
               f"Drafts: **{len(items)}**, checked in this verify run: **{len(done)}**, "
               f"verified: **{st.get('verified', 0)}**", "",
               "| status | n |", "|---|---|"] + [f"| {k} | {v} |" for k, v in sorted(st.items())]
        reasons: dict[str, Counter] = defaultdict(Counter)
        for r in done:
            if r["verification_status"] != "verified":
                reasons[r["verification_status"]][bucket(r.get("verification_reason"))] += 1
        if reasons:
            out += ["", "Non-verified outcomes by reason:", "", "| status | reason | n |", "|---|---|---|"]
            for s in sorted(reasons):
                out += [f"| {s} | {b} | {n} |" for b, n in reasons[s].most_common()]
        return out

    L += status_section("Claims: verification", [d.model_dump() for d in drafts], evidence, "claim_id")
    L += status_section("Alias assertions: verification", aliases, alias_ev, "alias_id")
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline.run_report")
    ap.add_argument("ext_run")
    ap.add_argument("--verify-run")
    a = ap.parse_args(argv)
    md = build(a.ext_run, a.verify_run)
    (RUNS / f"{a.ext_run}.report.md").write_text(md)
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
