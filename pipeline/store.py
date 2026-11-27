"""Load data/evidence.jsonl into DuckDB for querying, and emit static JSON for the site.

    uv run python -m pipeline.store            # builds data/evidence.duckdb
    uv run python -m pipeline.store --export   # also writes data/exports/{evidence,meta}.json

meta.json carries what every page must show: the export date ("last updated"), the
schema version, status counts, and the runs and sources the records came from.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import duckdb

from pipeline.retrieve import ROOT
from schema.migrations import migrate
from schema.models import SCHEMA_VERSION, ClaimRecord

EVIDENCE = ROOT / "data" / "evidence.jsonl"
DB = ROOT / "data" / "evidence.duckdb"
EXPORTS = ROOT / "data" / "exports"


def load_records(path: Path = EVIDENCE) -> list[ClaimRecord]:
    if not path.exists():
        return []
    return [migrate(json.loads(l)) for l in path.read_text().splitlines() if l.strip()]


def build(path: Path | None = None, db: Path | None = None) -> duckdb.DuckDBPyConnection:
    path, db = path or EVIDENCE, db or DB
    records = load_records(path)  # validates every row against the schema first
    con = duckdb.connect(str(db))
    con.execute("DROP TABLE IF EXISTS evidence")
    if records:
        con.execute(f"CREATE TABLE evidence AS SELECT * FROM read_json_auto('{path}', format='newline_delimited')")
    return con


def export_meta(records: list[ClaimRecord], today: date | None = None) -> dict:
    sources = Counter()
    for r in records:
        s = r.source
        key = f"pmid:{s.pmid}" if s.pmid else (f"doi:{s.doi}" if s.doi else str(s.url))
        sources[key] += 1
    return {
        "generated_on": (today or date.today()).isoformat(),
        "schema_version": SCHEMA_VERSION,
        "n_claims": len(records),
        "status_counts": dict(Counter(r.verification_status for r in records)),
        "n_sources": len(sources),
        "sources": dict(sorted(sources.items())),
        "extraction_runs": sorted({r.extraction_run_id for r in records if r.extraction_run_id}),
        "verification_runs": sorted({r.verification_run_id for r in records if r.verification_run_id}),
    }


def export(out: Path | None = None, path: Path | None = None) -> dict:
    out = out or EXPORTS
    records = load_records(path or EVIDENCE)
    out.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(r.model_dump_json()) for r in records]
    (out / "evidence.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
    meta = export_meta(records)
    (out / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")
    return meta


def main(argv: list[str]) -> int:
    con = build()
    n = con.execute("SELECT count(*) FROM evidence").fetchone()[0] if load_records() else 0
    print(f"{n} claims in {DB.relative_to(ROOT)}")
    if "--export" in argv:
        meta = export()
        print(f"exported {meta['n_claims']} claims ({meta['status_counts']}) to {EXPORTS.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
