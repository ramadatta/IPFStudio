"""Schema migrations. Every schema change bumps SCHEMA_VERSION, adds a step here,
and adds a fixture under tests/fixtures/schema_v<old>/ that must migrate cleanly."""

from __future__ import annotations

from typing import Callable

from schema.models import SCHEMA_VERSION, ClaimRecord

# from_version -> function(dict) -> dict at the next version
MIGRATIONS: dict[str, tuple[str, Callable[[dict], dict]]] = {}


def migrate(raw: dict) -> ClaimRecord:
    version = raw.get("schema_version", SCHEMA_VERSION)
    while version != SCHEMA_VERSION:
        if version not in MIGRATIONS:
            raise ValueError(f"no migration from schema_version {version!r}")
        version, step = MIGRATIONS[version]
        raw = step(raw)
        raw["schema_version"] = version
    return ClaimRecord.model_validate(raw)
