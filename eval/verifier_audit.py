"""Verifier audit: re-verify a sample of claims with a stronger, third model and report how
often it disagrees with the primary verifier. Results go to eval/audits/; evidence.jsonl
is never touched.

The audit model must differ from BOTH the extraction model and the primary verifier. The
"stronger" of the two pipeline models (opus) is the extractor, so it cannot audit its own
claims. The default auditor is therefore claude-fable-5-2.

    uv run python -m eval.verifier_audit --drafts data/drafts/<ext>.jsonl --n 20

Reading the result:
- primary `verified`, audit not  -> the primary verifier may be letting errors through
- primary not `verified`, audit `verified` -> the primary may be over-producing failures
A high disagreement rate means the verifier, not the extractor, is the bottleneck.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from pipeline import llm as L
from pipeline import verify
from pipeline.retrieve import ROOT
from schema.migrations import migrate
from schema.models import ClaimRecord

AUDITS = Path(__file__).parent / "audits"
DEFAULT_AUDIT_MODEL = "claude-fable-5-2"


def stratified_sample(records: list[ClaimRecord], n: int, seed: int) -> list[ClaimRecord]:
    """Round-robin across primary statuses so failures and unverifieds are represented."""
    rng = random.Random(seed)
    by: dict[str, list[ClaimRecord]] = defaultdict(list)
    for r in sorted(records, key=lambda r: r.claim_id):
        by[r.verification_status].append(r)
    for v in by.values():
        rng.shuffle(v)
    out: list[ClaimRecord] = []
    while len(out) < n and any(by.values()):
        for k in sorted(by):
            if by[k] and len(out) < n:
                out.append(by[k].pop())
    return out


def compare(primary: list[ClaimRecord], audit: list[ClaimRecord]) -> dict:
    pairs = [(p.verification_status, a.verification_status) for p, a in zip(primary, audit)]
    matrix = Counter(f"{p}->{a}" for p, a in pairs)
    n = len(pairs)
    disagree = sum(p != a for p, a in pairs)
    return {
        "n": n,
        "disagreement_rate": round(disagree / n, 4) if n else None,
        "matrix_primary_to_audit": dict(sorted(matrix.items())),
        "primary_verified_audit_not": sum(p == "verified" and a != "verified" for p, a in pairs),
        "primary_not_verified_audit_verified": sum(p != "verified" and a == "verified" for p, a in pairs),
        "primary_unverified": sum(p == "unverified" for p, _ in pairs),
        "audit_unverified": sum(a == "unverified" for _, a in pairs),
        "disagreements": [
            {"claim_id": p.claim_id, "primary": p.verification_status, "audit": a.verification_status,
             "primary_reason": p.verification_reason, "audit_reason": a.verification_reason}
            for p, a in zip(primary, audit) if p.verification_status != a.verification_status
        ],
    }


def run(drafts: list[ClaimRecord], evidence: list[ClaimRecord], client: L.LLM, audit_model: str,
        n: int = 20, seed: int = 0) -> dict:
    status = {r.claim_id: r for r in evidence}
    checked = [status[d.claim_id] for d in drafts if d.claim_id in status and status[d.claim_id].verification_run_id]
    if not checked:
        raise SystemExit("no verified-pass results for these drafts; run pipeline.verify first")
    ext_models = verify._extraction_models({d.extraction_run_id for d in drafts if d.extraction_run_id})
    primary_models: set[str] = set()
    for rid in {r.verification_run_id for r in checked}:
        p = verify.RUNS / f"{rid}.json"
        if p.exists():
            m = json.loads(p.read_text())
            primary_models |= {m.get("model"), *m.get("served_models", [])} - {None}
    for m in ext_models | primary_models:
        if m == audit_model:
            raise L.LLMError(f"audit model {audit_model!r} is also the extractor or primary verifier ({m})")
    sample = stratified_sample(checked, n, seed)
    run_id = f"audit-{date.today().isoformat()}-{audit_model}"
    audited = [verify.verify_one(r, client, audit_model, run_id, ext_models | primary_models)[0] for r in sample]
    return {"run_id": run_id, "audit_model": audit_model, "extraction_models": sorted(ext_models),
            "primary_verifier_models": sorted(primary_models), "seed": seed,
            **compare(sample, audited), "audited": [a.model_dump(mode="json") for a in audited]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eval.verifier_audit")
    ap.add_argument("--drafts", type=Path, required=True)
    ap.add_argument("--evidence", type=Path, default=ROOT / "data" / "evidence.jsonl")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--model", default=os.environ.get("IPF_AUDIT_MODEL", DEFAULT_AUDIT_MODEL))
    a = ap.parse_args(argv)
    load = lambda p: [migrate(json.loads(l)) for l in p.read_text().splitlines() if l.strip()]
    res = run(load(a.drafts), load(a.evidence), L.AnthropicLLM(), a.model, a.n, a.seed)
    AUDITS.mkdir(parents=True, exist_ok=True)
    out = AUDITS / f"{res['run_id']}.json"
    out.write_text(json.dumps(res, indent=2, default=str) + "\n")
    summary = {k: v for k, v in res.items() if k not in ("audited", "disagreements")}
    print(json.dumps(summary, indent=2))
    print(f"\nfull audit (incl. per-claim disagreements) -> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
