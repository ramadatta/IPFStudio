"""Gold-standard entry: a ClaimRecord plus what the scorer needs to match predictions to it."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from schema.models import ClaimRecord, Strict

HardCase = Literal[
    "null_result", "mouse_only", "tissue_level_not_cell_type", "retracted_or_contradicted",
    "press_release", "assertion_mismatch",
]


class GoldEntry(Strict):
    gold_id: str
    record: ClaimRecord
    # A prediction matches when it has the same source, species and direction and its
    # entity ids include all of these.
    match_entities: list[str] = Field(min_length=1)
    # Optional extra discriminators (e.g. dose, week); all must appear in the prediction's
    # statement or result, after normalisation.
    match_terms: list[str] = []
    hard_cases: list[HardCase] = []
    asserted_by_user: str | None = None   # the user's original assertion, verbatim
    discrepancies: list[str] = []         # where the fetched source disagrees with the assertion
    curated_by: str                       # who built this record from the source
    human_reviewed: bool = False          # True only once a human has signed off THIS record


class GoldSource(Strict):
    source_key: str                       # "pmid:<n>" or "url:<url>"
    exhaustive: bool                      # gold lists every in-scope claim in this source
    scope: str                            # what "every claim" means for this source
