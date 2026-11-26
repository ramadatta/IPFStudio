"""Verifier audit: re-verify a stratified sample of claims with a third model and report
how often it disagrees with the primary verifier. It runs routinely at the end of every
`pipeline.verify` (disable with --no-audit). Results go to eval/audits/; evidence.jsonl is
never touched.

The audit model must differ in id AND family from both the extraction model and the
primary verifier (config/models.json role "audit").

Reading the result:
- primary `verified`, audit not  -> the primary verifier may be letting errors through
- primary not `verified`, audit `verified` -> the primary may be over-producing failures
A high disagreement rate means the verifier, not the extractor, is the bottleneck.

    uv run python -m eval.verifier_audit --drafts data/drafts/<ext>.jsonl [--n 20]
"""

from __future__ import annotations

import argparse
import json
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
    n = len(pairs)
    disagree = sum(p != a for p, a in pairs)
    return {
        "n": n,
        "disagreement_rate": round(disagree / n, 4) if n else None,
        "matrix_primary_to_audit": dict(sorted(Counter(f"{p}->{a}" for p, a in pairs).items())),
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


def primary_refs(checked: list[ClaimRecord]) -> set[tuple[str, str]]:
    refs = {(r.verification_model.id, r.verification_model.family.lower()) for r in checked if r.verification_model}
    for rid in {r.verification_run_id for r in checked if r.verification_run_id}:
        p = verify.RUNS / f"{rid}.json"
        if p.exists():
            m = json.loads(p.read_text()).get("model")
            if isinstance(m, dict) and m.get("id"):
                refs.add((m["id"], m.get("family", "").lower()))
    return refs


def run(drafts: list[ClaimRecord], evidence: list[ClaimRecord], client: L.LLM, audit: L.ModelSpec,
        n: int = 20, seed: int = 0, primary: L.ModelSpec | None = None, run_id: str | None = None) -> dict:
    status = {r.claim_id: r for r in evidence}
    checked = [status[d.claim_id] for d in drafts if d.claim_id in status and status[d.claim_id].verification_run_id]
    if not checked:
        raise SystemExit("no verification results for these drafts; run pipeline.verify first")
    ext = verify.extraction_refs(drafts)
    prim = primary_refs(checked) | ({(primary.id, primary.family.lower())} if primary else set())
    verify.assert_independent(audit, ext, what="audit model")
    verify.assert_independent(audit, prim, what="audit model (vs primary verifier)")
    sample = stratified_sample(checked, n, seed)
    run_id = run_id or f"audit-{date.today().isoformat()}-{audit.id}"
    forbidden = {i for i, _ in ext | prim}
    results = [verify.verify_one(r, client, audit, run_id, forbidden) for r in sample]
    audited = [r for r, _ in results]
    calls = [c for _, c in results]
    return {"run_id": run_id, "audit_model": audit.ref(), "extraction_models": sorted(f"{i} [{f}]" for i, f in ext),
            "primary_verifier_models": sorted(f"{i} [{f}]" for i, f in prim), "seed": seed,
            **compare(sample, audited), "parse_metrics": L.summarise_calls(calls),
            "audited": [a.model_dump(mode="json") for a in audited]}


def write(res: dict) -> Path:
    AUDITS.mkdir(parents=True, exist_ok=True)
    out = AUDITS / f"{res['run_id']}.json"
    out.write_text(json.dumps(res, indent=2, default=str) + "\n")
    return out


def main(argv: list[str] | None = None) -> int:
    from pipeline import model_config

    ap = argparse.ArgumentParser(prog="eval.verifier_audit")
    ap.add_argument("--drafts", type=Path, required=True)
    ap.add_argument("--evidence", type=Path, default=ROOT / "data" / "evidence.jsonl")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args(argv)
    provider, specs, _ = model_config.startup(model_config.ROLES)
    load = lambda p: [migrate(json.loads(l)) for l in p.read_text().splitlines() if l.strip()]
    res = run(load(a.drafts), load(a.evidence), L.JsonLLM(provider), specs["audit"], a.n, a.seed, specs["verify"])
    out = write(res)
    print(json.dumps({k: v for k, v in res.items() if k not in ("audited", "disagreements")}, indent=2))
    print(f"\nfull audit -> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
