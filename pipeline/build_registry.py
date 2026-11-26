"""Build data/entities.jsonl from hand-specified seeds, checking every quote against
cached bytes. Identifiers, hashes and paths are read from the cache, never typed in.

    uv run python -m pipeline.build_registry
"""

from __future__ import annotations

import json
import sys

from pipeline import sources
from pipeline.registry import REGISTRY_PATH
from pipeline.retrieve import ROOT, load_paper, read_cache, url_cache_path
from pipeline.text import load_paper_text, load_url_text, quote_in_text
from schema.models import RegistryEntity



def paper_alias(alias: str, pmid: str, quote: str) -> dict:
    rec = load_paper(pmid)
    txt = load_paper_text(pmid)
    if not quote_in_text(quote, txt.text):
        raise SystemExit(f"alias quote not found in PMID {pmid}: {quote!r}")
    return {
        "alias": alias,
        "evidence_url": f"https://doi.org/{rec.doi}" if rec.doi else f"https://europepmc.org/article/MED/{pmid}",
        "evidence_quote": quote,
        "raw_cache_path": txt.raw_path,
        "provisional": False,
    }


def url_status(chosen: "sources.ChosenSource", quote: str, published_on: str, **fields) -> dict:
    url = chosen.url
    entry = read_cache(url_cache_path(url))
    txt = load_url_text(url)
    if not quote_in_text(quote, txt.text):
        raise SystemExit(f"status quote not found in {url}: {quote!r}")
    for c in chosen.copies:
        if not quote_in_text(quote, load_url_text(c["url"]).text):
            raise SystemExit(f"corroborating copy {c['url']} lacks the status quote")
    return {
        **fields,
        "source": {
            "url": url,
            "publisher": chosen.publisher,
            "published_on": published_on,
            "raw_cache_path": entry.path,
            "content_sha256": entry.sha256,
            "capture_method": entry.capture_method,
            "captured_on": entry.captured_on,
            "corroborated_by": chosen.copies,
        },
        "source_access": "press_release",
        "supporting_quote": quote,
        # Read by the person building the registry: that is self-checking, not verification.
        "verification_status": "unverified",
    }


def seeds() -> list[dict]:
    return [
        {
            "id": "drug:bexotegrast",
            "type": "drug",
            "label": "bexotegrast",
            "aliases": [
                # The registry records (NCT04396756, NCT04072315) name only "PLN-74809".
                # The equivalence is stated in the trial's own publication:
                paper_alias("PLN-74809", "38843105",
                            "Bexotegrast (PLN-74809) is an oral, once-daily, investigational drug"),
            ],
            "development_status": [
                url_status(
                    sources.beacon(),
                    "the Company has discontinued development of bexotegrast in idiopathic pulmonary fibrosis (IPF)",
                    published_on=sources.BEACON_PUBLISHED_ON,
                    indication="idiopathic pulmonary fibrosis",
                    status="discontinued",
                    as_of="2025-06-27",
                )
            ],
        },
        # Complex membership is integrin nomenclature, not a sourced finding.
        {"id": "pc:integrin-avb6", "type": "protein_complex", "label": "αvβ6",
         "members": ["gene:human:ITGAV", "gene:human:ITGB6"]},
        {"id": "pc:integrin-avb1", "type": "protein_complex", "label": "αvβ1",
         "members": ["gene:human:ITGAV", "gene:human:ITGB1"]},
        {"id": "cs:aberrant-basaloid", "type": "cell_state", "label": "aberrant basaloid",
         "aliases": [{"alias": "aberrant basaloid cells", "provisional": True}]},
        {"id": "drug:compound-a", "type": "drug", "label": "Compound A (Pliant αvβ1 inhibitor)",
         "aliases": [{"alias": "Compound A", "provisional": True}, {"alias": "Cpd A", "provisional": True}]},
        {"id": "drug:3g9", "type": "drug", "label": "3G9 (anti-αvβ6 antibody)",
         "aliases": [{"alias": "3G9", "provisional": True}]},
        {"id": "cohort:beacon-ipf", "type": "cohort", "label": "BEACON-IPF",
         "aliases": [
             {"alias": "BEACON-IPF Phase 2b/3", "provisional": True},
             paper_alias("PLN-74809-IPF-206", "38843105",
                         "BEACON-IPF trial (PLN-74809-IPF-206; ClinicalTrials.gov: NCT06097260)"),
             paper_alias("NCT06097260", "38843105",
                         "BEACON-IPF trial (PLN-74809-IPF-206; ClinicalTrials.gov: NCT06097260)"),
         ]},
        {"id": "cohort:integris-ipf", "type": "cohort", "label": "INTEGRIS-IPF",
         "aliases": [
             paper_alias("PLN-74809-IPF-202", "38843105",
                         "INTEGRIS-IPF (PLN-74809-IPF-202; ClinicalTrials.gov: NCT04396756)"),
             paper_alias("NCT04396756", "38843105",
                         "INTEGRIS-IPF (PLN-74809-IPF-202; ClinicalTrials.gov: NCT04396756)"),
         ]},
        {"id": "organ:lung", "type": "organ", "label": "lung",
         "aliases": [{"alias": "lungs", "provisional": True}, {"alias": "pulmonary", "provisional": True}]},
    ]


def main() -> int:
    if sources.beacon().pending_manual_capture:
        print(f"WARNING: manual capture {sources.BEACON_LABEL!r} not registered; BEACON status cites "
              "a newswire reprint for now", file=sys.stderr)
    rows = [RegistryEntity.model_validate(s) for s in seeds()]
    REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
    REGISTRY_PATH.write_text("".join(r.model_dump_json(exclude_none=True) + "\n" for r in rows))
    print(f"wrote {len(rows)} entities to {REGISTRY_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
