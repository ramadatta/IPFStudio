"""Verification: a SEPARATE pass that re-reads the cached source and checks each
draft claim without seeing how it was extracted.

What the verifier sees, per claim (the "claim card"):
    statement, entity labels and types, relation, direction, species, evidence_class
What it never sees:
    supporting_quote, result, figure, limitation, comparator, system, cohort,
    extraction notes, or the extraction model's identity.

The verifier must return its OWN verbatim quote(s). Those are matched
deterministically against the cached text. Only after the blind pass are the
verdict and the claim's other fields combined into a status:

    verified     source supports the claim; a verifier quote was located verbatim;
                 the verifier's species and direction match the claim; the finding
                 is this document's own data; the source is not retracted
    failed       the source does not say this, or says it only by citing other work
    conflicting  the source contradicts the claim, supports it only partly, or the
                 verifier read a different species or direction; or the source is retracted
    unverified   the check could not be run: source not cached, model error or
                 refusal, verifier quote not locatable, or the serving model was the
                 extractor's

    uv run python -m pipeline.verify data/drafts/<run_id>.jsonl
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from pipeline import llm as L
from pipeline.retrieve import ROOT, RetrievalError
from pipeline.text import SourceText, load_paper_text, load_url_text, quote_in_text
from schema.migrations import migrate
from schema.models import AliasAssertion, ClaimRecord, MAX_QUOTE_WORDS

EVIDENCE = ROOT / "data" / "evidence.jsonl"
ALIASES = ROOT / "data" / "aliases.jsonl"
RUNS = ROOT / "data" / "runs"

SYSTEM = f"""You are an independent fact-checker for a biomedical evidence database. You will be \
given ONE source document and ONE claim. Decide whether THIS document, from its own data, \
supports the claim exactly as stated.

- "supported": the document reports this finding from its own data, with the same direction and \
species.
- "partially_supported": the document reports something related but narrower, broader, or \
different in an important detail (e.g. a different drug, dose, cell type, or tissue level vs \
cell level).
- "contradicted": the document reports the opposite, or a null result where the claim states an \
effect (or vice versa).
- "not_found": the document does not report this, or mentions it only by citing other work.

Copy 1-3 VERBATIM spans (each at most {MAX_QUOTE_WORDS} words) from the document that best bear \
on your verdict, character-for-character. Report the species and direction the DOCUMENT gives \
for this finding, independently of what the claim says. Be strict: when in doubt, do not say \
"supported"."""

OUTPUT_SCHEMA = L.obj({
    "verdict": L.enum(["supported", "partially_supported", "contradicted", "not_found"]),
    "quotes": L.arr(L.STR),
    "location": L.nullable(L.STR),
    "species_in_source": L.nullable(L.enum(["human", "mouse", "rat", "in_vitro_human", "other"])),
    "direction_in_source": L.nullable(L.enum(["up", "down", "unchanged", "n/a"])),
    "is_own_data": L.BOOL,
    "reason": L.STR,
})

# The only claim fields the verifier may see. Adding a field here weakens the blind check.
CARD_FIELDS = ("statement", "relation", "direction", "species", "evidence_class")


def claim_card(rec: ClaimRecord) -> dict:
    card = {k: getattr(rec, k) for k in CARD_FIELDS}
    card["entities"] = [{"type": e.type, "label": e.source_label or e.label} for e in rec.entities]
    return card


def load_source_text(rec: ClaimRecord) -> SourceText:
    if rec.source.pmid:
        return load_paper_text(rec.source.pmid)
    if rec.source.url:
        return load_url_text(str(rec.source.url))
    raise FileNotFoundError("no pmid or url to load")


def _extraction_models(run_ids: set[str]) -> set[str]:
    models: set[str] = set()
    for rid in run_ids:
        p = RUNS / f"{rid}.json"
        if p.exists():
            m = json.loads(p.read_text())
            models.add(m.get("model"))
            models.update(m.get("served_models", []))
    return {m for m in models if m}


def decide(rec: ClaimRecord, v: dict, src: SourceText) -> tuple[str, str, str | None]:
    """Combine the blind verdict with the record. Returns (status, reason, located_quote)."""
    located = [q for q in v.get("quotes", []) if len(q.split()) <= MAX_QUOTE_WORDS and quote_in_text(q, src.text)]
    base = f"verifier verdict={v['verdict']}; {v.get('reason', '').strip()}"
    if v.get("location"):
        base += f" [location: {v['location']}]"
    if not located:
        return "unverified", f"verifier quote(s) not found verbatim in cached source; {base}", None
    q = located[0]
    if rec.source.retracted:
        return "conflicting", f"source is retracted; {base}", q
    if v["verdict"] == "not_found":
        return "failed", base, q
    if not v.get("is_own_data", False):
        return "failed", f"finding is cited from other work, not this document's data; {base}", q
    if v["verdict"] in ("contradicted", "partially_supported"):
        return "conflicting", base, q
    mism = []
    if v.get("species_in_source") and v["species_in_source"] != rec.species:
        mism.append(f"species: claim={rec.species} source={v['species_in_source']}")
    if v.get("direction_in_source") and v["direction_in_source"] != rec.direction:
        mism.append(f"direction: claim={rec.direction} source={v['direction_in_source']}")
    if mism:
        return "conflicting", f"{'; '.join(mism)}; {base}", q
    return "verified", base, q


def verify_one(rec: ClaimRecord, client: L.LLM, model: str, run_id: str,
               forbidden_models: set[str]) -> tuple[ClaimRecord, dict]:
    upd = {"verification_run_id": run_id, "verified_on": None}
    call: dict = {"claim_id": rec.claim_id}
    try:
        src = load_source_text(rec)
    except (FileNotFoundError, RetrievalError) as e:  # retrieval failures stay visible
        upd.update(verification_status="unverified", verification_reason=f"source not available: {e}")
        return ClaimRecord.model_validate({**rec.model_dump(), **upd}), {**call, "error": str(e)}
    if rec.source.content_sha256 and src.sha256 != rec.source.content_sha256:
        upd.update(verification_status="unverified",
                   verification_reason="cached source bytes changed since extraction (sha256 mismatch)")
        return ClaimRecord.model_validate({**rec.model_dump(), **upd}), {**call, "error": "sha mismatch"}

    user = "Claim to check:\n" + json.dumps(claim_card(rec), ensure_ascii=False, indent=2)
    try:
        res = client.complete_json(model=model, system=SYSTEM, user=user, schema=OUTPUT_SCHEMA,
                                   max_tokens=16000,
                                   cached_context=f"<document>\n{src.text}\n</document>")
    except L.LLMError as e:
        upd.update(verification_status="unverified", verification_reason=f"verifier error: {e}")
        return ClaimRecord.model_validate({**rec.model_dump(), **upd}), {**call, "error": str(e)}
    call.update(served_model=res.served_model, request_id=res.request_id, verdict=res.data.get("verdict"))
    if res.served_model in forbidden_models:
        upd.update(verification_status="unverified",
                   verification_reason=f"verifier was served by {res.served_model}, the extraction model")
        return ClaimRecord.model_validate({**rec.model_dump(), **upd}), call

    status, reason, located = decide(rec, res.data, src)
    upd.update(verification_status=status, verification_reason=reason)
    if status == "verified":
        upd["verified_on"] = date.today()
        # Re-check the extractor's quote against this fresh read; never trust it blindly.
        if not rec.supporting_quote or not quote_in_text(rec.supporting_quote, src.text):
            if rec.supporting_quote:
                upd["verification_reason"] = reason + "; extractor quote not verbatim, replaced"
            upd["supporting_quote"] = located   # independently found and verbatim
    call["status"] = status
    return ClaimRecord.model_validate({**rec.model_dump(), **upd}), call


def merge_into_evidence(records: list[ClaimRecord], path: Path | None = None) -> None:
    path = path or EVIDENCE  # resolved at call time, not import time
    existing: dict[str, str] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                existing[json.loads(line)["claim_id"]] = line
    for r in records:
        existing[r.claim_id] = r.model_dump_json()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(existing[k] + "\n" for k in sorted(existing)))


def run(drafts: list[ClaimRecord], client: L.LLM, model: str | None = None,
        run_id: str | None = None, write: bool = True) -> dict:
    model = model or L.verify_model()
    ext_models = _extraction_models({d.extraction_run_id for d in drafts if d.extraction_run_id})
    for m in ext_models:
        L.assert_models_differ(m, model)
    run_id = run_id or f"ver-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
    out, calls = [], []
    for d in drafts:
        r, c = verify_one(d, client, model, run_id, ext_models)
        out.append(r)
        calls.append(c)
    counts: dict[str, int] = {}
    for r in out:
        counts[r.verification_status] = counts.get(r.verification_status, 0) + 1
    manifest = {
        "run_id": run_id, "stage": "verify", "model": model,
        "extraction_models": sorted(ext_models),
        "served_models": sorted({c["served_model"] for c in calls if c.get("served_model")}),
        "prompt_sha256": hashlib.sha256((SYSTEM + json.dumps(OUTPUT_SCHEMA, sort_keys=True)).encode()).hexdigest(),
        "card_fields": list(CARD_FIELDS) + ["entities"],
        "counts": counts, "calls": calls,
    }
    if write:
        RUNS.mkdir(parents=True, exist_ok=True)
        (RUNS / f"{run_id}.json").write_text(json.dumps(manifest, indent=2, default=str) + "\n")
        merge_into_evidence(out)
    return {"manifest": manifest, "records": out}


# --------------------------------------------------------------------------- #
# Alias assertions
# --------------------------------------------------------------------------- #
ALIAS_SYSTEM = f"""You are an independent fact-checker. You will be given ONE document and TWO names. \
Decide whether the document EXPLICITLY states that the two names refer to the same entity \
(e.g. "Name (CODE)", "also known as", "formerly"). Context-based inference does not count. A study or \
protocol code that merely contains a drug code is NOT the same entity as the drug.

- "stated": the document explicitly equates them.
- "not_stated": it does not (including when both appear but are never equated).
- "contradicted": the document indicates they are different entities.

Copy 1-3 VERBATIM spans (each at most {MAX_QUOTE_WORDS} words) that bear on your verdict."""

ALIAS_SCHEMA = L.obj({
    "verdict": L.enum(["stated", "not_stated", "contradicted"]),
    "quotes": L.arr(L.STR),
    "reason": L.STR,
})


def decide_alias(a: AliasAssertion, v: dict, text: str) -> tuple[str, str, str | None]:
    from pipeline.text import normalise

    located = [q for q in v.get("quotes", []) if len(q.split()) <= MAX_QUOTE_WORDS and quote_in_text(q, text)]
    base = f"verifier verdict={v['verdict']}; {v.get('reason', '').strip()}"
    if not located:
        return "unverified", f"verifier quote(s) not found verbatim in cached source; {base}", None
    if v["verdict"] == "not_stated":
        return "failed", base, located[0]
    if v["verdict"] == "contradicted":
        return "conflicting", base, located[0]
    both = [q for q in located if normalise(a.name) in normalise(q) and normalise(a.alias) in normalise(q)]
    if not both:
        return "unverified", f"no verifier quote contains both names; {base}", located[0]
    return "verified", base, both[0]


def verify_alias(a: AliasAssertion, client: L.LLM, model: str, run_id: str,
                 forbidden_models: set[str]) -> tuple[AliasAssertion, dict]:
    upd: dict = {"verification_run_id": run_id, "verified_on": None}
    call: dict = {"alias_id": a.alias_id}
    try:
        src = load_source_text(a)  # same loader: uses source.pmid / source.url
    except (FileNotFoundError, RetrievalError) as e:
        upd.update(verification_status="unverified", verification_reason=f"source not available: {e}")
        return AliasAssertion.model_validate({**a.model_dump(), **upd}), {**call, "error": str(e)}
    if a.source.content_sha256 and src.sha256 != a.source.content_sha256:
        upd.update(verification_status="unverified",
                   verification_reason="cached source bytes changed since extraction (sha256 mismatch)")
        return AliasAssertion.model_validate({**a.model_dump(), **upd}), {**call, "error": "sha mismatch"}
    user = "Names to check:\n" + json.dumps({"entity_type": a.entity_type, "name_1": a.name, "name_2": a.alias},
                                             ensure_ascii=False)
    try:
        res = client.complete_json(model=model, system=ALIAS_SYSTEM, user=user, schema=ALIAS_SCHEMA,
                                   max_tokens=8000, cached_context=f"<document>\n{src.text}\n</document>")
    except L.LLMError as e:
        upd.update(verification_status="unverified", verification_reason=f"verifier error: {e}")
        return AliasAssertion.model_validate({**a.model_dump(), **upd}), {**call, "error": str(e)}
    call.update(served_model=res.served_model, verdict=res.data.get("verdict"))
    if res.served_model in forbidden_models:
        upd.update(verification_status="unverified",
                   verification_reason=f"verifier was served by {res.served_model}, the extraction model")
        return AliasAssertion.model_validate({**a.model_dump(), **upd}), call
    status, reason, located = decide_alias(a, res.data, src.text)
    upd.update(verification_status=status, verification_reason=reason)
    if status == "verified":
        upd["verified_on"] = date.today()
        upd["supporting_quote"] = located  # contains both names, independently located
    call["status"] = status
    return AliasAssertion.model_validate({**a.model_dump(), **upd}), call


def run_aliases(aliases: list[AliasAssertion], client: L.LLM, model: str | None = None,
                run_id: str | None = None, write: bool = True) -> dict:
    model = model or L.verify_model()
    ext_models = _extraction_models({x.extraction_run_id for x in aliases if x.extraction_run_id})
    for m in ext_models:
        L.assert_models_differ(m, model)
    run_id = run_id or f"ver-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
    out, calls = [], []
    for a in aliases:
        r, c = verify_alias(a, client, model, run_id, ext_models)
        out.append(r)
        calls.append(c)
    if write:
        existing: dict[str, str] = {}
        if ALIASES.exists():
            for line in ALIASES.read_text().splitlines():
                if line.strip():
                    existing[json.loads(line)["alias_id"]] = line
        for r in out:
            existing[r.alias_id] = r.model_dump_json()
        ALIASES.write_text("".join(existing[k] + "\n" for k in sorted(existing)))
    counts: dict[str, int] = {}
    for r in out:
        counts[r.verification_status] = counts.get(r.verification_status, 0) + 1
    return {"records": out, "calls": calls, "counts": counts, "run_id": run_id}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline.verify")
    ap.add_argument("drafts", type=Path)
    a = ap.parse_args(argv)
    drafts = [migrate(json.loads(l)) for l in a.drafts.read_text().splitlines() if l.strip()]
    client = L.AnthropicLLM()
    res = run(drafts, client)
    m = res["manifest"]
    print(f"{m['run_id']}: {m['counts']} -> data/evidence.jsonl")
    alias_path = a.drafts.with_name(a.drafts.stem + ".aliases.jsonl")
    if alias_path.exists():
        aliases = [AliasAssertion.model_validate_json(l) for l in alias_path.read_text().splitlines() if l.strip()]
        ar = run_aliases(aliases, client, run_id=m["run_id"])
        m["alias_counts"], m["alias_calls"] = ar["counts"], ar["calls"]
        (RUNS / f"{m['run_id']}.json").write_text(json.dumps(m, indent=2, default=str) + "\n")
        print(f"aliases: {ar['counts']} -> data/aliases.jsonl")
    return 0


if __name__ == "__main__":
    sys.exit(main())
