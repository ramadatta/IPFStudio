"""Load data/evidence.jsonl into DuckDB for querying, and emit static JSON for the site.

    uv run python -m pipeline.store            # builds data/evidence.duckdb
    uv run python -m pipeline.store --export   # also writes data/exports/evidence.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb

from pipeline.retrieve import ROOT
from schema.migrations import migrate
from schema.models import ClaimRecord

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


def main(argv: list[str]) -> int:
    con = build()
    n = con.execute("SELECT count(*) FROM evidence").fetchone()[0] if load_records() else 0
    print(f"{n} claims in {DB.relative_to(ROOT)}")
    if "--export" in argv:
        EXPORTS.mkdir(parents=True, exist_ok=True)
        rows = [json.loads(r.model_dump_json()) for r in load_records()]
        (EXPORTS / "evidence.json").write_text(json.dumps(rows, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
