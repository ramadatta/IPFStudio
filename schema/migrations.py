"""Schema migrations. Every schema change bumps SCHEMA_VERSION, adds a step here,
and adds a fixture under tests/fixtures/schema_v<old>/ that must migrate cleanly."""

from __future__ import annotations

from typing import Callable

from schema.models import SCHEMA_VERSION, ClaimRecord

# from_version -> function(dict) -> dict at the next version
def _v100_to_v110(raw: dict) -> dict:
    # Additive: CohortArm.n_samples (optional). Existing n_subjects values are kept;
    # we cannot know whether a v1.0.0 count was of people or specimens, so nothing moves.
    return raw


def _v110_to_v120(raw: dict) -> dict:
    # Additive: Source.capture_method, captured_on, corroborated_by (all optional).
    # capture_method is left unset rather than guessed for older records.
    return raw


def _v120_to_v130(raw: dict) -> dict:
    # Additive: extraction_model / verification_model (ModelRef), supporting_quote_chunk,
    # verification_chunks. Older records keep them empty: the model that made them was not
    # recorded per record, and guessing it would be inventing provenance.
    return raw


MIGRATIONS: dict[str, tuple[str, Callable[[dict], dict]]] = {
    "1.0.0": ("1.1.0", _v100_to_v110),
    "1.1.0": ("1.2.0", _v110_to_v120),
    "1.2.0": ("1.3.0", _v120_to_v130),
}


def migrate(raw: dict) -> ClaimRecord:
    version = raw.get("schema_version", SCHEMA_VERSION)
    while version != SCHEMA_VERSION:
        if version not in MIGRATIONS:
            raise ValueError(f"no migration from schema_version {version!r}")
        version, step = MIGRATIONS[version]
        raw = step(raw)
        raw["schema_version"] = version
    return ClaimRecord.model_validate(raw)
