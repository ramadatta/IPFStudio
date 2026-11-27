"""Verification: a SEPARATE pass that re-reads the cached source and checks each draft
claim without seeing how it was extracted.

What the verifier sees, per claim (the "claim card"):
    statement, entity labels and types, relation, direction, species, evidence_class
plus excerpts of the source. The excerpts are section chunks ranked by lexical overlap with
the CLAIM CARD. The chunk the extractor quoted from is never used to choose them. If
the first window of excerpts doesn't contain the finding, the next-ranked window is tried
(up to IPF_VERIFY_WINDOWS, default 3) before concluding "not_found".

What it never sees: supporting_quote, supporting_quote_chunk, result, figure, limitation,
comparator, system, cohort, extraction notes, or the extraction model.

The verifier must be a different model from a DIFFERENT FAMILY than the extractor. It
must return its own verbatim quote(s); these are matched in code against the cached text.
Status:
    verified     supported; verifier quote located verbatim; species and direction agree;
                 the document's own data; source not retracted
    failed       the source does not say this, or only cites it from other work
    conflicting  contradicted, partially supported, species/direction mismatch, or retracted
    unverified   check could not be run: source missing, refusal, unparseable verifier output
                 after bounded retries, no usable verifier quote, served by the extractor

Quote check. Each verifier quote must be one contiguous span of the cached text, at most
MAX_QUOTE_WORDS words. A failing quote gets one cause: over_length (verbatim, but over the
cap), ellipsis_stitched (fragments joined with "..."), not_in_source, or no_quotes. Matching
is never relaxed. If no quote passes, the verifier gets ONE correction retry on the same
excerpts, told only what was wrong with its own quotes (never anything from the extraction).
The causes are counted per run (`quote_metrics`) next to the parse metrics.

    uv run python -m pipeline.verify data/drafts/<run_id>.jsonl [--run-id ver-...] [--no-audit]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from pipeline import llm as L
from pipeline.chunk import Chunk, chunk_paper, chunk_text_source, rank_chunks
from pipeline.retrieve import ROOT, RetrievalError
from pipeline.text import SourceText, load_paper_text, load_url_text, normalise, quote_in_text
from schema.migrations import migrate
from schema.models import AliasAssertion, ClaimRecord, MAX_QUOTE_WORDS

EVIDENCE = ROOT / "data" / "evidence.jsonl"
ALIASES = ROOT / "data" / "aliases.jsonl"
RUNS = ROOT / "data" / "runs"

QUOTE_RULE = f"""quotes: 1-3 quotes that best bear on your verdict. Each quote is ONE contiguous span \
copied character-for-character from the excerpts: at most {MAX_QUOTE_WORDS} words, never joined with \
"..." or "\u2026", with nothing added, dropped, reordered or reformatted. If the relevant sentence is \
longer than {MAX_QUOTE_WORDS} words, copy only the contiguous clause that carries the finding (leave \
out figure references if that is what it takes). For a table, quote only cells that appear next to \
each other in the excerpt text; never rebuild a row."""

SYSTEM = f"""You are an independent fact-checker for a biomedical evidence database. You will be \
given ONE claim and EXCERPTS (whole sections) of ONE source document. Decide whether THIS \
document, from its own data, supports the claim exactly as stated.

- "supported": the excerpts report this finding from the document's own data, with the same \
direction and species.
- "partially_supported": related but narrower, broader, or different in an important detail \
(e.g. a different drug, dose, cell type, or tissue level vs cell level).
- "contradicted": the excerpts report the opposite, or a null result where the claim states an \
effect (or vice versa).
- "not_found": the excerpts do not report this, or mention it only by citing other work.

{QUOTE_RULE}

Report the species and direction the DOCUMENT \
gives for this finding, independently of the claim. Be strict: when in doubt, do not say "supported"."""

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


def load_source_text(rec) -> SourceText:
    if rec.source.pmid:
        return load_paper_text(rec.source.pmid)
    if rec.source.url:
        return load_url_text(str(rec.source.url))
    raise FileNotFoundError("no pmid or url to load")


def source_chunks(rec, src: SourceText) -> list[Chunk]:
    chunks = chunk_paper(rec.source.pmid) if rec.source.pmid else chunk_text_source(src.text)
    return [c for c in chunks if c.kind != "funding_coi"]


def windows(chunks: list[Chunk], query: str, budget: int, max_windows: int) -> list[list[Chunk]]:
    ranked, out, cur, size = rank_chunks(chunks, query), [], [], 0
    for c in ranked:
        if cur and size + len(c.text) > budget:
            out.append(cur)
            cur, size = [], 0
            if len(out) == max_windows:
                break
        cur.append(c)
        size += len(c.text)
    if cur and len(out) < max_windows:
        out.append(cur)
    return out


def render(window: list[Chunk]) -> str:
    return "\n\n".join(f'<section id="{c.chunk_id}" kind="{c.kind}">\n{c.text}\n</section>' for c in window)


def extraction_refs(items, run_ids: set[str] | None = None) -> set[tuple[str, str]]:
    """(id, family) of every model that extracted these items: from records, then manifests."""
    refs = {(x.extraction_model.id, x.extraction_model.family.lower()) for x in items if x.extraction_model}
    for rid in run_ids or {x.extraction_run_id for x in items if x.extraction_run_id}:
        p = RUNS / f"{rid}.json"
        if p.exists():
            m = json.loads(p.read_text()).get("model")
            if isinstance(m, dict) and m.get("id"):
                refs.add((m["id"], m.get("family", "").lower()))
    return refs


def assert_independent(model: L.ModelSpec, refs: set[tuple[str, str]], what: str = "verifier") -> None:
    for mid, fam in refs:
        if mid == model.id:
            raise L.LLMError(f"{what} {model.id!r} is the extraction model")
        if fam and fam == model.family.lower():
            raise L.LLMError(f"{what} {model.id!r} is the same family ({fam!r}) as extraction model {mid!r}")


def _add_stats(acc: dict, s: dict) -> dict:
    for k, v in s.items():
        acc[k] = acc.get(k, 0) + v
    return acc


# --------------------------------------------------------------------------- #
# Quote check
# --------------------------------------------------------------------------- #
ELLIPSIS = re.compile(r"\.\.\.|\u2026")
QUOTE_KINDS = ("no_quotes", "not_in_source", "ellipsis_stitched", "over_length")  # worst first


def quote_problem(q: str, text: str) -> str | None:
    """None if the quote is usable; otherwise its one cause."""
    if not q or not q.strip():
        return "not_in_source"
    if quote_in_text(q, text):
        return "over_length" if len(q.split()) > MAX_QUOTE_WORDS else None
    return "ellipsis_stitched" if ELLIPSIS.search(q) else "not_in_source"


def quote_check(quotes: list[str], text: str) -> tuple[list[str], list[dict]]:
    """(usable quotes, one problem per failing quote)."""
    if not quotes:
        return [], [{"index": 0, "kind": "no_quotes", "words": 0, "quote": ""}]
    located, problems = [], []
    for i, q in enumerate(quotes, 1):
        k = quote_problem(q, text)
        if k is None:
            located.append(q)
        else:
            problems.append({"index": i, "kind": k, "words": len(q.split()), "quote": q})
    return located, problems


def primary_kind(problems: list[dict]) -> str:
    return min((p["kind"] for p in problems), key=QUOTE_KINDS.index)


def _describe(p: dict) -> str:
    if p["kind"] == "no_quotes":
        return "no quotes returned"
    if p["kind"] == "over_length":
        return f"quote {p['index']} is verbatim but {p['words']} words (cap {MAX_QUOTE_WORDS})"
    if p["kind"] == "ellipsis_stitched":
        return f"quote {p['index']} stitches fragments with '...' (not one span of the source)"
    return f"quote {p['index']} not found verbatim in cached source"


def quote_failure_reason(problems: list[dict]) -> str:
    return f"verifier quote check failed ({primary_kind(problems)}): " + "; ".join(_describe(p) for p in problems)


CORRECTION = """Your previous answer is below. None of its quotes passed the automatic verbatim check:
{problems}

Every quote must be ONE contiguous span copied character-for-character from the excerpts, at most \
{n} words, with no "..." or "\u2026" and no words added, dropped, changed or reformatted. If a sentence is \
too long, copy a shorter contiguous part of it. Re-read the excerpts, re-assess, and return the \
complete JSON object again.

Previous answer:
{prev}"""


def correction_prompt(user: str, data: dict, problems: list[dict]) -> str:
    """The retry is told only about its OWN quotes; nothing from the extraction is added."""
    lines = []
    for p in problems:
        q = f': "{p["quote"]}"' if p["quote"] else ""
        lines.append(f"- {_describe(p)}{q}")
    return user + "\n\n" + CORRECTION.format(problems="\n".join(lines), n=MAX_QUOTE_WORDS,
                                              prev=json.dumps(data, ensure_ascii=False, indent=2))


def summarise_quotes(calls: list[dict]) -> dict:
    """Quote-check failures as a first-class metric, by cause."""
    first, after, retry_err = Counter(), Counter(), 0
    retried = [c for c in calls if "quote_retry" in c]
    for c in calls:
        first.update(c.get("quote_problems", []))
    for c in retried:
        r = c["quote_retry"]
        if r.get("error"):
            retry_err += 1
        elif not r.get("resolved"):
            after[r.get("primary_after")] += 1
    return {
        "calls": len(calls),
        "quotes_failed_first_pass_by_kind": dict(first),
        "claims_without_usable_quote_first_pass": len(retried),
        "correction_retries": len(retried),
        "resolved_by_retry": sum(1 for c in retried if c["quote_retry"].get("resolved")),
        "retry_errors": retry_err,
        "still_without_usable_quote_by_kind": dict(after),
    }


def decide(rec: ClaimRecord, v: dict, src: SourceText) -> tuple[str, str, str | None]:
    located, problems = quote_check(v.get("quotes", []), src.text)
    base = f"verifier verdict={v['verdict']}; {v.get('reason', '').strip()}"
    if v.get("location"):
        base += f" [location: {v['location']}]"
    if not located:
        return "unverified", f"{quote_failure_reason(problems)}; {base}", None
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


def _windowed_check(client: L.LLM, model: L.ModelSpec, system: str, schema: dict, user: str,
                    wins: list[list[Chunk]], call: dict, not_found: str
                    ) -> tuple[dict | None, list[str], str | None, list[Chunk] | None]:
    """Try windows in rank order until the verdict is not `not_found`. Returns
    (verdict data or None, chunk ids shown, error reason or None, window that gave the verdict)."""
    shown: list[str] = []
    stats: dict = {}
    data, last = None, None
    for w in wins:
        last = w
        shown += [c.chunk_id for c in w]
        try:
            res = client.complete_json(model=model, system=system, user=user, schema=schema, max_tokens=4000,
                                       cached_context="Document excerpts:\n" + render(w))
        except L.ParseFailure as e:
            call.update(stats=_add_stats(stats, e.stats.to_dict()), error_kind="parse_failure", windows=len(shown))
            return None, shown, f"verifier output unparseable after {e.stats.attempts} attempts", last
        except L.LLMRefusal as e:
            call.update(stats=stats, error_kind="refusal")
            return None, shown, f"verifier refusal: {e}", last
        except L.LLMError as e:
            call.update(stats=stats, error_kind="llm_error")
            return None, shown, f"verifier error: {e}", last
        _add_stats(stats, res.stats.to_dict())
        call["served_model"] = res.served_model
        data = res.data
        if data.get("verdict") != not_found:
            break
    call.update(stats=stats, windows=len(wins), verdict=(data or {}).get("verdict"))
    return data, shown, None, last


def _quote_pass(client: L.LLM, model: L.ModelSpec, system: str, schema: dict, user: str,
                window: list[Chunk] | None, data: dict, text: str, call: dict,
                forbidden_ids: set[str]) -> tuple[dict, str | None]:
    """Record first-pass quote problems; if no quote is usable, run ONE correction retry on
    the same excerpts. Returns (data to decide on, note for the reason or None)."""
    located, problems = quote_check(data.get("quotes", []), text)
    call["quote_problems"] = [p["kind"] for p in problems]
    if located or window is None:
        return data, None
    retry = {"problems_before": call["quote_problems"], "verdict_before": data.get("verdict")}
    call["quote_retry"] = retry
    try:
        res = client.complete_json(model=model, system=system, user=correction_prompt(user, data, problems),
                                   schema=schema, max_tokens=4000, cached_context="Document excerpts:\n" + render(window))
    except (L.ParseFailure, L.LLMRefusal, L.LLMError) as e:
        if isinstance(e, L.ParseFailure):
            _add_stats(call.setdefault("stats", {}), e.stats.to_dict())
        retry["error"] = f"{type(e).__name__}: {e}"[:300]
        return data, f"quote-correction retry failed ({type(e).__name__})"
    _add_stats(call.setdefault("stats", {}), res.stats.to_dict())
    retry["served_model"] = res.served_model
    if res.served_model in forbidden_ids:
        retry["error"] = f"served by {res.served_model}, the extraction model"
        return data, f"quote-correction retry was served by {res.served_model}, the extraction model"
    new = res.data
    located2, problems2 = quote_check(new.get("quotes", []), text)
    retry.update(verdict_after=new.get("verdict"), problems_after=[p["kind"] for p in problems2],
                 resolved=bool(located2))
    if not located2:
        retry["primary_after"] = primary_kind(problems2)
    return new, "after one quote-correction retry"


def verify_one(rec: ClaimRecord, client: L.LLM, model: L.ModelSpec, run_id: str,
               forbidden_ids: set[str]) -> tuple[ClaimRecord, dict]:
    upd = {"verification_run_id": run_id, "verified_on": None, "verification_model": model.ref(),
           "verification_chunks": []}
    call: dict = {"claim_id": rec.claim_id}

    def done(**kw):
        return ClaimRecord.model_validate({**rec.model_dump(), **upd, **kw}), call

    try:
        src = load_source_text(rec)
    except (FileNotFoundError, RetrievalError) as e:  # retrieval failures stay visible
        call["error_kind"] = "source"
        return done(verification_status="unverified", verification_reason=f"source not available: {e}")
    if rec.source.content_sha256 and src.sha256 != rec.source.content_sha256:
        call["error_kind"] = "source"
        return done(verification_status="unverified",
                    verification_reason="cached source bytes changed since extraction (sha256 mismatch)")
    card = claim_card(rec)
    query = card["statement"] + " " + " ".join(e["label"] for e in card["entities"])
    wins = windows(source_chunks(rec, src), query, int(os.environ.get("IPF_VERIFY_CONTEXT_CHARS", 24000)),
                   int(os.environ.get("IPF_VERIFY_WINDOWS", 3)))
    user = "Claim to check:\n" + json.dumps(card, ensure_ascii=False, indent=2)
    data, shown, err, last = _windowed_check(client, model, SYSTEM, OUTPUT_SCHEMA, user, wins, call, "not_found")
    upd["verification_chunks"] = shown
    if err:
        return done(verification_status="unverified", verification_reason=err)
    if call.get("served_model") in forbidden_ids:
        return done(verification_status="unverified",
                    verification_reason=f"verifier was served by {call['served_model']}, the extraction model")
    data, note = _quote_pass(client, model, SYSTEM, OUTPUT_SCHEMA, user, last, data, src.text, call, forbidden_ids)
    status, reason, located = decide(rec, data, src)
    if note:
        reason = f"{reason} ({note})"
    upd.update(verification_status=status, verification_reason=reason)
    if status == "verified":
        upd["verified_on"] = date.today()
        if not rec.supporting_quote or not quote_in_text(rec.supporting_quote, src.text):
            if rec.supporting_quote:
                upd["verification_reason"] = reason + "; extractor quote not verbatim, replaced"
            upd["supporting_quote"] = located
            upd["supporting_quote_chunk"] = next((c.locate(located) for c in source_chunks(rec, src)
                                                  if c.locate(located)), None)
    call["status"] = status
    return done()


def merge_into(path: Path, records: list, key: str) -> None:
    existing: dict[str, str] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                existing[json.loads(line)[key]] = line
    for r in records:
        existing[getattr(r, key)] = r.model_dump_json()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(existing[k] + "\n" for k in sorted(existing)))


def merge_into_evidence(records: list[ClaimRecord], path: Path | None = None) -> None:
    merge_into(path or EVIDENCE, records, "claim_id")  # path resolved at call time


def _status_counts(items) -> dict:
    out: dict[str, int] = {}
    for r in items:
        out[r.verification_status] = out.get(r.verification_status, 0) + 1
    return out


def run(drafts: list[ClaimRecord], client: L.LLM, model: L.ModelSpec, run_id: str | None = None,
        write: bool = True, startup_info: dict | None = None) -> dict:
    """Resumable: with the same run_id, finished calls replay from the LLM cache. Evidence is
    merged after every claim, so a throttle-killed run keeps what it finished."""
    refs = extraction_refs(drafts)
    assert_independent(model, refs)
    forbidden = {mid for mid, _ in refs}
    run_id = run_id or f"ver-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
    out, calls = [], []
    for d in drafts:
        r, c = verify_one(d, client, model, run_id, forbidden)
        out.append(r)
        calls.append(c)
        if write:
            merge_into_evidence([r])
    manifest = {
        "run_id": run_id, "stage": "verify", "model": model.ref(), "model_options": model.extra_body,
        "startup": startup_info,
        "extraction_models": sorted(f"{i} [{f}]" for i, f in refs),
        "served_models": sorted({c["served_model"] for c in calls if c.get("served_model")}),
        "prompt_sha256": hashlib.sha256((SYSTEM + json.dumps(OUTPUT_SCHEMA, sort_keys=True)).encode()).hexdigest(),
        "card_fields": list(CARD_FIELDS) + ["entities"],
        "counts": _status_counts(out), "parse_metrics": L.summarise_calls(calls),
        "quote_metrics": summarise_quotes(calls), "calls": calls,
    }
    if write:
        RUNS.mkdir(parents=True, exist_ok=True)
        (RUNS / f"{run_id}.json").write_text(json.dumps(manifest, indent=2, default=str) + "\n")
    return {"manifest": manifest, "records": out}


# --------------------------------------------------------------------------- #
# Alias assertions
# --------------------------------------------------------------------------- #
ALIAS_SYSTEM = f"""You are an independent fact-checker. You will be given TWO names and EXCERPTS of \
ONE document. Decide whether the document EXPLICITLY states that the two names refer to the same \
entity (e.g. "Name (CODE)", "also known as", "formerly"). Context-based inference does not count. A \
study or protocol code that merely contains a drug code is NOT the same entity as the drug.

- "stated": the document explicitly equates them.
- "not_stated": it does not (including when both appear but are never equated).
- "contradicted": the document indicates they are different entities.

{QUOTE_RULE}"""

ALIAS_SCHEMA = L.obj({
    "verdict": L.enum(["stated", "not_stated", "contradicted"]),
    "quotes": L.arr(L.STR),
    "reason": L.STR,
})


def decide_alias(a: AliasAssertion, v: dict, text: str) -> tuple[str, str, str | None]:
    located, problems = quote_check(v.get("quotes", []), text)
    base = f"verifier verdict={v['verdict']}; {v.get('reason', '').strip()}"
    if not located:
        return "unverified", f"{quote_failure_reason(problems)}; {base}", None
    if v["verdict"] == "not_stated":
        return "failed", base, located[0]
    if v["verdict"] == "contradicted":
        return "conflicting", base, located[0]
    both = [q for q in located if normalise(a.name) in normalise(q) and normalise(a.alias) in normalise(q)]
    if not both:
        return "unverified", f"no verifier quote contains both names; {base}", located[0]
    return "verified", base, both[0]


def verify_alias(a: AliasAssertion, client: L.LLM, model: L.ModelSpec, run_id: str,
                 forbidden_ids: set[str]) -> tuple[AliasAssertion, dict]:
    upd: dict = {"verification_run_id": run_id, "verified_on": None, "verification_model": model.ref()}
    call: dict = {"alias_id": a.alias_id}

    def done(**kw):
        return AliasAssertion.model_validate({**a.model_dump(), **upd, **kw}), call

    try:
        src = load_source_text(a)
    except (FileNotFoundError, RetrievalError) as e:
        call["error_kind"] = "source"
        return done(verification_status="unverified", verification_reason=f"source not available: {e}")
    if a.source.content_sha256 and src.sha256 != a.source.content_sha256:
        call["error_kind"] = "source"
        return done(verification_status="unverified",
                    verification_reason="cached source bytes changed since extraction (sha256 mismatch)")
    wins = windows(source_chunks(a, src), f"{a.name} {a.alias}",
                   int(os.environ.get("IPF_VERIFY_CONTEXT_CHARS", 24000)), int(os.environ.get("IPF_VERIFY_WINDOWS", 3)))
    user = "Names to check:\n" + json.dumps({"entity_type": a.entity_type, "name_1": a.name, "name_2": a.alias},
                                            ensure_ascii=False)
    data, _, err, last = _windowed_check(client, model, ALIAS_SYSTEM, ALIAS_SCHEMA, user, wins, call, "not_stated")
    if err:
        return done(verification_status="unverified", verification_reason=err)
    if call.get("served_model") in forbidden_ids:
        return done(verification_status="unverified",
                    verification_reason=f"verifier was served by {call['served_model']}, the extraction model")
    data, note = _quote_pass(client, model, ALIAS_SYSTEM, ALIAS_SCHEMA, user, last, data, src.text, call,
                             forbidden_ids)
    status, reason, located = decide_alias(a, data, src.text)
    if note:
        reason = f"{reason} ({note})"
    upd.update(verification_status=status, verification_reason=reason)
    if status == "verified":
        upd["verified_on"] = date.today()
        upd["supporting_quote"] = located
    call["status"] = status
    return done()


def run_aliases(aliases: list[AliasAssertion], client: L.LLM, model: L.ModelSpec,
                run_id: str | None = None, write: bool = True) -> dict:
    refs = extraction_refs(aliases)
    assert_independent(model, refs)
    forbidden = {mid for mid, _ in refs}
    run_id = run_id or f"ver-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
    out, calls = [], []
    for a in aliases:
        r, c = verify_alias(a, client, model, run_id, forbidden)
        out.append(r)
        calls.append(c)
        if write:
            merge_into(ALIASES, [r], "alias_id")
    return {"records": out, "calls": calls, "counts": _status_counts(out), "run_id": run_id,
            "parse_metrics": L.summarise_calls(calls), "quote_metrics": summarise_quotes(calls)}


def main(argv: list[str] | None = None) -> int:
    from pipeline import model_config

    ap = argparse.ArgumentParser(prog="pipeline.verify")
    ap.add_argument("drafts", type=Path)
    ap.add_argument("--run-id", help="resume/redo this verification run id")
    ap.add_argument("--no-audit", action="store_true", help="skip the routine third-model audit")
    ap.add_argument("--audit-n", type=int, default=int(os.environ.get("IPF_AUDIT_N", 20)))
    a = ap.parse_args(argv)
    try:
        provider, specs, info = model_config.startup(model_config.ROLES)
    except L.LLMError as e:
        print(f"FAILED at startup: {e}", file=sys.stderr)
        return 1
    client = L.JsonLLM(provider)
    drafts = [migrate(json.loads(l)) for l in a.drafts.read_text().splitlines() if l.strip()]
    res = run(drafts, client, specs["verify"], run_id=a.run_id, startup_info=info)
    m = res["manifest"]
    print(f"{m['run_id']}: claims {m['counts']} | parse: {m['parse_metrics']}")
    alias_path = a.drafts.with_name(a.drafts.stem + ".aliases.jsonl")
    if alias_path.exists():
        aliases = [AliasAssertion.model_validate_json(l) for l in alias_path.read_text().splitlines() if l.strip()]
        ar = run_aliases(aliases, client, specs["verify"], run_id=m["run_id"])
        m["alias_counts"], m["alias_parse_metrics"], m["alias_calls"] = ar["counts"], ar["parse_metrics"], ar["calls"]
        m["alias_quote_metrics"] = ar["quote_metrics"]
        print(f"aliases: {ar['counts']}")
    if not a.no_audit:
        from eval import verifier_audit
        audit = verifier_audit.run(drafts, res["records"], client, specs["audit"], n=a.audit_n,
                                   primary=specs["verify"], run_id=f"audit-{m['run_id']}")
        path = verifier_audit.write(audit)
        m["audit"] = {k: audit[k] for k in ("audit_model", "n", "disagreement_rate", "matrix_primary_to_audit",
                                            "primary_verified_audit_not", "primary_not_verified_audit_verified",
                                            "parse_metrics")}
        m["audit"]["report"] = str(path.relative_to(ROOT))
        print(f"audit ({specs['audit'].id}): disagreement {audit['disagreement_rate']} on n={audit['n']}")
    (RUNS / f"{m['run_id']}.json").write_text(json.dumps(m, indent=2, default=str) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
