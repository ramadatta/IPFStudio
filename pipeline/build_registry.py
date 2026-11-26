"""Build data/entities.jsonl from hand-specified seeds, checking every quote against
cached bytes. Identifiers, hashes and paths are read from the cache, never typed in.

    uv run python -m pipeline.build_registry
"""

from __future__ import annotations

import json
import sys

from pipeline.registry import REGISTRY_PATH
from pipeline.retrieve import ROOT, load_paper, read_cache, url_cache_path
from pipeline.text import load_paper_text, load_url_text, quote_in_text
from schema.models import RegistryEntity

BEACON_URL = "https://www.biospace.com/press-releases/pliant-therapeutics-provides-update-on-beacon-ipf"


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


def url_status(url: str, quote: str, **fields) -> dict:
    entry = read_cache(url_cache_path(url))
    txt = load_url_text(url)
    if not quote_in_text(quote, txt.text):
        raise SystemExit(f"status quote not found in {url}: {quote!r}")
    publisher = fields.pop("publisher")
    published_on = fields.pop("published_on")
    return {
        **fields,
        "source": {
            "url": url,
            "publisher": publisher,
            "published_on": published_on,
            "raw_cache_path": entry.path,
            "content_sha256": entry.sha256,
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
                    BEACON_URL,
                    "the Company has discontinued development of bexotegrast in idiopathic pulmonary fibrosis (IPF)",
                    indication="idiopathic pulmonary fibrosis",
                    status="discontinued",
                    as_of="2025-06-27",
                    publisher="Pliant Therapeutics, Inc. (GLOBE NEWSWIRE; copy hosted by BioSpace)",
                    published_on="2025-06-27",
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
         "aliases": [{"alias": "BEACON-IPF Phase 2b/3", "provisional": True}]},
        {"id": "organ:lung", "type": "organ", "label": "lung",
         "aliases": [{"alias": "lungs", "provisional": True}, {"alias": "pulmonary", "provisional": True}]},
    ]


def main() -> int:
    rows = [RegistryEntity.model_validate(s) for s in seeds()]
    REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
    REGISTRY_PATH.write_text("".join(r.model_dump_json(exclude_none=True) + "\n" for r in rows))
    print(f"wrote {len(rows)} entities to {REGISTRY_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
