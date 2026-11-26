"""Evidence schema for IPF Studio.

One ClaimRecord = one claim. Every page in the app is a query over a table of these.
See CLAUDE.md for the non-negotiable rules this schema enforces.

Design notes (decisions recorded in DECISIONS.md):
- "verified" is about FIDELITY (we re-read retrieved bytes and they say what we
  claim), not source QUALITY. Quality is carried by source_access + peer_reviewed.
- Drug development status (e.g. "discontinued in IPF") is not evidence about
  biology; it lives on RegistryEntity.development_status, not on claims.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

SCHEMA_VERSION = "1.3.0"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


EntityType = Literal[
    "gene", "cell_state", "pathway", "organ", "drug", "cohort", "protein_complex"
]
Relation = Literal[
    "expresses", "activates", "inhibits", "correlates_with", "differentiates_into",
    "predicts", "localizes_to", "reduces", "increases",
]
Direction = Literal["up", "down", "unchanged", "n/a"]
EvidenceClass = Literal[
    "rna_expression", "protein_in_tissue", "spatial", "inferred_signalling",
    "perturbation_ex_vivo", "perturbation_in_vivo", "genetic_association",
    "clinical_outcome",
]
Species = Literal["human", "mouse", "rat", "in_vitro_human", "other"]
SourceAccess = Literal["full_text_oa", "abstract_only", "preprint", "press_release"]
CaptureMethod = Literal["api", "http_fetch", "manual"]
VerificationStatus = Literal["verified", "unverified", "failed", "conflicting"]

PMID_RE = r"^\d{1,9}$"
PMCID_RE = r"^PMC\d+$"
DOI_RE = r"^10\.\d{4,9}/\S+$"
SHA256_RE = r"^[0-9a-f]{64}$"

MAX_QUOTE_WORDS = 25


# --------------------------------------------------------------------------- #
# Source and provenance
# --------------------------------------------------------------------------- #
class ModelRef(Strict):
    """The exact model that produced or checked a record. `family` is declared in
    config/models.json and cross-checked against the id; it is never inferred silently."""

    provider: str
    id: str = Field(min_length=1)
    family: str = Field(min_length=1)


def _check_models(where: str, status: str, ext: "ModelRef | None", ver: "ModelRef | None") -> None:
    if status == "verified" and ext is not None and ver is None:
        raise ValueError(f"{where}: verified requires verification_model when extraction_model is recorded")
    if ext and ver:
        if ext.id == ver.id:
            raise ValueError(f"{where}: extraction and verification used the same model {ext.id!r}")
        if ext.family.lower() == ver.family.lower():
            raise ValueError(f"{where}: extraction and verification models are both family {ext.family!r}")


# --------------------------------------------------------------------------- #
def _check_capture(where: str, method: str | None, captured_on, sha: str | None, path: str | None) -> None:
    if method == "manual" and not (captured_on and sha and path):
        raise ValueError(f"{where}: manual capture requires captured_on, content_sha256 and raw_cache_path")


class SourceCopy(Strict):
    """Another copy of the same document (e.g. a newswire reprint). Corroboration only:
    the claim cites the parent Source, never a copy."""

    url: HttpUrl
    publisher: str | None = None
    raw_cache_path: str
    content_sha256: str = Field(pattern=SHA256_RE)
    capture_method: CaptureMethod
    captured_on: date | None = None

    @model_validator(mode="after")
    def _capture(self) -> "SourceCopy":
        _check_capture(f"copy {self.url}", self.capture_method, self.captured_on,
                       self.content_sha256, self.raw_cache_path)
        return self


class Source(Strict):
    pmid: str | None = Field(None, pattern=PMID_RE)
    pmcid: str | None = Field(None, pattern=PMCID_RE)
    doi: str | None = Field(None, pattern=DOI_RE)
    url: HttpUrl | None = None
    journal: str | None = None
    publisher: str | None = None          # press releases, registries
    year: int | None = Field(None, ge=1900, le=2100)
    published_on: date | None = None
    first_author: str | None = None
    figure: str | None = None             # as labelled in the source, e.g. "Fig 5C"
    retracted: bool | None = None         # None = not checked
    raw_cache_path: str | None = None     # data/raw/... : the bytes the verifier re-read
    content_sha256: str | None = Field(None, pattern=SHA256_RE)
    capture_method: CaptureMethod | None = None   # how raw_cache_path was obtained
    captured_on: date | None = None               # required for manual captures
    corroborated_by: list[SourceCopy] = []

    def has_identifier(self) -> bool:
        return bool(self.pmid or self.doi or self.url)

    @model_validator(mode="after")
    def _capture(self) -> "Source":
        _check_capture("source", self.capture_method, self.captured_on,
                       self.content_sha256, self.raw_cache_path)
        return self


class Provenance(Strict):
    """None means 'not retrieved'; an empty list/'none declared' string means checked."""

    funding_statement: str | None = None  # verbatim
    funders: list[str] = []
    author_coi: str | None = None         # verbatim COI statement
    sponsor_affiliated: bool | None = None  # any author employed by the drug's sponsor
    peer_reviewed: bool


# --------------------------------------------------------------------------- #
# Entities and the normalisation registry
# --------------------------------------------------------------------------- #
class Entity(Strict):
    type: EntityType
    id: str = Field(min_length=1)          # canonical registry id, e.g. "drug:bexotegrast"
    label: str = Field(min_length=1)       # canonical display label
    source_label: str | None = None        # exactly as the source wrote it


class EntityAlias(Strict):
    alias: str
    evidence_url: HttpUrl | None = None    # a fetched page stating the equivalence
    evidence_quote: str | None = None
    raw_cache_path: str | None = None
    provisional: bool = True

    @model_validator(mode="after")
    def _non_provisional_needs_evidence(self) -> "EntityAlias":
        if not self.provisional and not (self.evidence_url and self.evidence_quote):
            raise ValueError(
                f"alias {self.alias!r}: provisional=False requires evidence_url and evidence_quote"
            )
        return self


class DevelopmentStatus(Strict):
    """A sourced statement about a drug programme. Rendered on the Therapeutics view,
    never in the evidence ledger."""

    indication: str
    status: Literal["active", "discontinued", "approved", "on_hold", "completed"]
    as_of: date | None = None
    source: Source
    source_access: SourceAccess
    supporting_quote: str | None = None
    verification_status: VerificationStatus = "unverified"
    verification_reason: str | None = None

    @model_validator(mode="after")
    def _verified_rules(self) -> "DevelopmentStatus":
        _check_fidelity(
            self.verification_status, self.supporting_quote, self.source,
            self.verification_reason, where=f"development_status[{self.indication}]",
        )
        return self


class RegistryEntity(Strict):
    id: str
    type: EntityType
    label: str
    xrefs: dict[str, str] = {}             # only values taken from API responses
    aliases: list[EntityAlias] = []
    members: list[str] = []                # protein_complex -> gene entity ids
    development_status: list[DevelopmentStatus] = []

    @model_validator(mode="after")
    def _type_specific(self) -> "RegistryEntity":
        if self.members and self.type != "protein_complex":
            raise ValueError("members is only valid on protein_complex entities")
        if self.development_status and self.type != "drug":
            raise ValueError("development_status is only valid on drug entities")
        return self


# --------------------------------------------------------------------------- #
# Cohort
# --------------------------------------------------------------------------- #
class CohortArm(Strict):
    label: str                             # source's wording: "IPF", "SSc-ILD", "COPD"
    role: Literal["disease", "comparator_disease", "control"]
    n_subjects: int | None = Field(None, ge=0)   # people, only if the source states it
    n_samples: int | None = Field(None, ge=0)    # specimens; may exceed n_subjects (e.g. lobes)


class Cohort(Strict):
    arms: list[CohortArm] = []
    n_cells: int | None = Field(None, ge=0)


# --------------------------------------------------------------------------- #
# Cell-state label harmonisation
# --------------------------------------------------------------------------- #
class AtlasLabel(Strict):
    atlas: str                             # e.g. "Habermann 2020"
    atlas_pmid: str | None = Field(None, pattern=PMID_RE)
    label: str                             # verbatim label used by that atlas


class LabelMapping(Strict):
    cell_state_id: str
    atlas_labels: list[AtlasLabel] = Field(min_length=1)
    provisional: bool = True
    equated_by_pmid: str | None = Field(None, pattern=PMID_RE)

    @model_validator(mode="after")
    def _non_provisional_needs_source(self) -> "LabelMapping":
        if not self.provisional and not self.equated_by_pmid:
            raise ValueError("label_mapping provisional=False requires equated_by_pmid")
        return self


class Contested(Strict):
    summary: str
    disputing_sources: list[str] = Field(min_length=1)   # claim_ids or PMIDs


# --------------------------------------------------------------------------- #
# Shared validation
# --------------------------------------------------------------------------- #
def _check_fidelity(
    status: str, quote: str | None, source: Source, reason: str | None, where: str
) -> None:
    if quote and len(quote.split()) > MAX_QUOTE_WORDS:
        raise ValueError(f"{where}: supporting_quote exceeds {MAX_QUOTE_WORDS} words")
    if not source.has_identifier():
        raise ValueError(f"{where}: source needs at least one of pmid, doi, url")
    if not source.pmid and not source.content_sha256 and status == "verified":
        # Non-PMID sources must be reproducible from cached bytes.
        raise ValueError(f"{where}: verified non-PMID source requires content_sha256")
    if status != "unverified" and not reason:
        raise ValueError(f"{where}: status {status!r} requires verification_reason")
    if status == "verified":
        if not quote:
            raise ValueError(f"{where}: verified requires supporting_quote")
        if not (
            source.pmid
            or source.doi
            or (source.url and source.content_sha256 and source.raw_cache_path)
        ):
            raise ValueError(
                f"{where}: verified requires pmid, doi, or url+content_sha256+raw_cache_path"
            )


_ORF = re.compile(r"orf")


def _gene_case_ok(label: str, species: str) -> bool:
    letters = [c for c in label if c.isalpha()]
    if not letters:
        return True
    if species in ("human", "in_vitro_human"):
        return not any(c.islower() for c in _ORF.sub("", label))
    if species in ("mouse", "rat"):
        # Title case: first letter upper; a multi-letter all-caps symbol is a human symbol.
        return letters[0].isupper() and not (len(letters) > 1 and all(c.isupper() for c in letters))
    return True


# --------------------------------------------------------------------------- #
# The spine
# --------------------------------------------------------------------------- #
class ClaimRecord(Strict):
    schema_version: Literal["1.3.0"] = SCHEMA_VERSION
    claim_id: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
    statement: str = Field(min_length=1)
    entities: list[Entity] = Field(min_length=1)
    relation: Relation
    direction: Direction
    evidence_class: EvidenceClass
    species: Species
    system: str | None = None
    cohort_n: Cohort | None = None
    dataset_accession: list[str] = []
    assay: str | None = None
    comparator: str | None = None
    result: str | None = None              # verbatim numbers and p-values
    limitation: str | None = None
    provenance: Provenance
    source: Source
    source_access: SourceAccess
    found_via: str | None = None
    supporting_quote: str | None = None
    verification_status: VerificationStatus = "unverified"
    verification_reason: str | None = None
    verified_on: date | None = None
    extraction_run_id: str | None = None
    verification_run_id: str | None = None
    extraction_model: ModelRef | None = None
    verification_model: ModelRef | None = None
    supporting_quote_chunk: str | None = None   # section chunk the quote was found in
    verification_chunks: list[str] = []          # chunks the verifier was shown
    label_mapping: list[LabelMapping] = []
    contested: Contested | None = None

    @model_validator(mode="after")
    def _rules(self) -> "ClaimRecord":
        where = self.claim_id
        _check_fidelity(
            self.verification_status, self.supporting_quote, self.source,
            self.verification_reason, where,
        )
        if self.verification_status == "verified":
            if not self.verified_on:
                raise ValueError(f"{where}: verified requires verified_on")
            if not self.verification_run_id:
                raise ValueError(f"{where}: verified requires verification_run_id")
            if self.verification_run_id == self.extraction_run_id:
                raise ValueError(f"{where}: self-verified (same run extracted and verified)")
        _check_models(where, self.verification_status, self.extraction_model, self.verification_model)

        # Rule 6: reviews are maps, not evidence.
        if self.found_via and self.found_via in {self.source.pmid, self.source.doi}:
            raise ValueError(f"{where}: found_via must not be the cited source itself")

        # Conventions: gene symbol case follows species.
        for e in self.entities:
            if e.type == "gene" and not _gene_case_ok(e.label, self.species):
                raise ValueError(
                    f"{where}: gene label {e.label!r} has wrong case for species {self.species}"
                )

        if self.label_mapping:
            cs_ids = {e.id for e in self.entities if e.type == "cell_state"}
            if not cs_ids:
                raise ValueError(f"{where}: label_mapping requires a cell_state entity")
            for m in self.label_mapping:
                if m.cell_state_id not in cs_ids:
                    raise ValueError(
                        f"{where}: label_mapping {m.cell_state_id!r} is not among the entities"
                    )
        return self


# --------------------------------------------------------------------------- #
# Alias assertions: "the document states X and Y name the same thing"
# --------------------------------------------------------------------------- #
class AliasAssertion(Strict):
    """Extracted and verified like a claim. A registry alias may be non-provisional only
    when a verified AliasAssertion (or a hand-checked equivalent) supports it."""

    alias_id: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
    entity_type: EntityType
    name: str = Field(min_length=1)
    alias: str = Field(min_length=1)
    resolved_entity_id: str | None = None
    source: Source
    source_access: SourceAccess
    supporting_quote: str | None = None
    verification_status: VerificationStatus = "unverified"
    verification_reason: str | None = None
    verified_on: date | None = None
    extraction_run_id: str | None = None
    verification_run_id: str | None = None
    extraction_model: ModelRef | None = None
    verification_model: ModelRef | None = None
    supporting_quote_chunk: str | None = None

    @model_validator(mode="after")
    def _rules(self) -> "AliasAssertion":
        where = self.alias_id
        _check_models(where, self.verification_status, self.extraction_model, self.verification_model)
        _check_fidelity(self.verification_status, self.supporting_quote, self.source,
                        self.verification_reason, where)
        if self.verification_status == "verified":
            if not (self.verified_on and self.verification_run_id):
                raise ValueError(f"{where}: verified requires verified_on and verification_run_id")
            if self.verification_run_id == self.extraction_run_id:
                raise ValueError(f"{where}: self-verified")
            from_quote = self.supporting_quote.lower()
            if self.name.lower() not in from_quote or self.alias.lower() not in from_quote:
                raise ValueError(f"{where}: verified alias quote must contain both names")
        return self
