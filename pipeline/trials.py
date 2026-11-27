"""ClinicalTrials.gov registry lookups for drug cards on overview pages.

Reviews go out of date; the registry is the authoritative record of a trial's phase and
status. For every drug card with `registry_search` names, this searches ClinicalTrials.gov
(API v2) for interventional studies of that drug in idiopathic pulmonary fibrosis, caches the
raw response under data/raw/search/ like every other source, and summarises it. Every value
shown comes from the cached API response; nothing is typed in or inferred. `whyStopped` is
kept verbatim.

    uv run python -m pipeline.trials fetch data/overview/drugs-*.json   # network, cached
    (pipeline.overview export then attaches the cached registry summary to each card)
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

from pipeline.retrieve import CTGOV, RAW, ROOT, Fetcher, read_cache

CONDITION = "idiopathic pulmonary fibrosis"
FIELDS = ("NCTId,BriefTitle,OverallStatus,WhyStopped,Phase,StudyType,EnrollmentCount,StartDate,"
          "PrimaryCompletionDate,LeadSponsorName,HasResults,Condition,InterventionName,LastUpdatePostDate")
PHASE_ORDER = {"PHASE4": 4, "PHASE3": 3, "PHASE2": 2, "PHASE1": 1, "EARLY_PHASE1": 0}


def _cache_path(term: str) -> Path:
    key = hashlib.sha256(f"ctgov|{CONDITION}|{term.lower()}".encode()).hexdigest()[:16]
    return RAW / "search" / f"ctgov-{key}.json"


def search(term: str, fetcher: Fetcher | None = None):
    f = fetcher or Fetcher()
    return f.get(CTGOV, _cache_path(term), params={
        "query.cond": CONDITION, "query.intr": term, "pageSize": 100, "format": "json", "fields": FIELDS})


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def summarise_study(st: dict) -> dict:
    ps = st.get("protocolSection", {})
    ident, status = ps.get("identificationModule", {}), ps.get("statusModule", {})
    design, spons = ps.get("designModule", {}), ps.get("sponsorCollaboratorsModule", {})
    arms, cond = ps.get("armsInterventionsModule", {}), ps.get("conditionsModule", {})
    return {
        "nct": ident.get("nctId"),
        "title": ident.get("briefTitle"),
        "status": status.get("overallStatus"),
        "why_stopped": status.get("whyStopped"),
        "phases": design.get("phases", []),
        "study_type": design.get("studyType"),
        "enrollment": (design.get("enrollmentInfo") or {}).get("count"),
        "start": (status.get("startDateStruct") or {}).get("date"),
        "primary_completion": (status.get("primaryCompletionDateStruct") or {}).get("date"),
        "last_update": (status.get("lastUpdatePostDateStruct") or {}).get("date"),
        "sponsor": (spons.get("leadSponsor") or {}).get("name"),
        "has_results": st.get("hasResults"),
        "conditions": cond.get("conditions", []),
        "interventions": [i.get("name") for i in arms.get("interventions", []) if i.get("name")],
    }


def relevant(s: dict, terms: list[str]) -> bool:
    """Interventional, about IPF, and the drug is actually one of the named interventions
    (the registry's search is fuzzy, so this is checked here)."""
    if s["study_type"] != "INTERVENTIONAL":
        return False
    conds = [c.lower() for c in s["conditions"]]
    title = (s.get("title") or "").lower()
    ipf = any(CONDITION in c or re.search(r"\bipf\b", c) for c in conds) or (
        any(c.strip() == "pulmonary fibrosis" for c in conds) and re.search(r"idiopathic|\bipf\b", title))
    if not ipf:
        return False
    return any(names_match(t, n) for t in terms for n in s["interventions"])


def names_match(term: str, name: str) -> bool:
    """Whole-word match, so 'pirfenidone' does not match 'deupirfenidone'; spacing and
    hyphens in code names are ignored ('BI 1015550' = 'BI-1015550' = 'BI1015550')."""
    sep = r"(?:[\s\-+/&,]|\band\b|\bplus\b)+"  # 'Dasatinib + Quercetin' = 'dasatinib quercetin'
    t = re.sub(sep, " ", term.lower()).strip()
    n = re.sub(sep, " ", name.lower()).strip()
    if not t:
        return False
    def hit(a: str, b: str) -> bool:
        return re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", b) is not None
    # 'BI 1015550' vs 'BI1015550', in either direction
    return hit(t, n) or hit(t.replace(" ", ""), n) or hit(t, re.sub(r"(?<=[a-z]) (?=\d)", "", n)) \
        or hit(t.replace(" ", ""), re.sub(r"(?<=[a-z]) (?=\d)", "", n))


def registry_summary(terms: list[str]) -> dict:
    """From cache only. Missing caches are reported, never filled in."""
    studies, retrieved, missing = {}, [], []
    for t in terms:
        p = _cache_path(t)
        entry = read_cache(p)
        if not entry:
            missing.append(t)
            continue
        retrieved.append(entry.fetched_at[:10])
        for st in json.loads(p.read_text()).get("studies", []):
            s = summarise_study(st)
            if s["nct"] and relevant(s, terms):
                studies[s["nct"]] = s
    # highest phase first, then most recent start
    trials = sorted(studies.values(), key=lambda s: (max([PHASE_ORDER.get(p, -1) for p in s["phases"]] or [-1]),
                                                     s["start"] or ""), reverse=True)
    return {"terms": terms, "retrieved_on": max(retrieved) if retrieved else None, "not_fetched": missing,
            "n_trials": len(trials), "trials": trials}


ACTIVE = {"RECRUITING", "NOT_YET_RECRUITING", "ACTIVE_NOT_RECRUITING", "ENROLLING_BY_INVITATION"}
STOPPED = {"TERMINATED", "WITHDRAWN", "SUSPENDED"}


def registry_flags(reg: dict, section_id: str, status_in_sources: str = "") -> list[str]:
    """Deterministic warnings where the registry and the card's section or the reviews'
    wording disagree. Shown on the card; the card is never moved automatically."""
    flags: list[str] = []
    trials = reg.get("trials", [])
    if reg.get("not_fetched"):
        flags.append(f"Registry not checked for: {', '.join(reg['not_fetched'])}.")
    active = [t for t in trials if t["status"] in ACTIVE]
    if section_id == "pipeline":
        if not trials:
            flags.append("No interventional IPF trial of this drug was found on ClinicalTrials.gov under the names "
                         "searched, although the reviews describe it as in development.")
        elif not active:
            top = trials[0]  # highest phase, most recent
            if top["status"] in STOPPED:
                why = f" (reason given: “{top['why_stopped']}”)" if top.get("why_stopped") else ""
                flags.append(f"The registry lists this drug's most advanced IPF trial, {top['nct']}, as "
                             f"{top['status'].lower().replace('_', ' ')}{why}, and no IPF trial as active. "
                             "The reviews' description may be out of date.")
            else:
                flags.append("The registry lists no active IPF trial of this drug.")
    if section_id == "failed" and active:
        flags.append(f"The registry lists {len(active)} active IPF trial(s) involving this drug: "
                     f"{', '.join(t['nct'] for t in active)}.")
    sis = status_in_sources.lower()
    if "terminat" in sis and trials and not any(t["status"] in STOPPED for t in trials):
        flags.append("The reviews describe a terminated trial, but the registry lists no terminated IPF trial "
                     "for this drug under the names searched.")
    return flags


def _terms(paths: list[str]) -> list[str]:
    out = []
    for p in paths:
        doc = json.loads(Path(p).read_text())
        for sec in doc.get("sections", []):
            for it in sec.get("items", []):
                out += it.get("registry_search", [])
    return list(dict.fromkeys(out))


def main(argv: list[str]) -> int:
    if not argv or argv[0] != "fetch":
        print(__doc__)
        return 2
    f, bad = Fetcher(), 0
    for t in _terms(argv[1:]):
        try:
            e = search(t, f)
            n = len(json.loads((ROOT / e.path).read_text()).get("studies", []))
            print(f"{t}: {n} registry hits (cached {e.path})")
        except Exception as ex:  # visible, never silently dropped
            print(f"{t}: FAILED {ex}")
            bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
