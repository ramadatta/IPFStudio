import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from schema import export
from schema.migrations import migrate
from schema.models import (
    ClaimRecord, CohortArm, EntityAlias, LabelMapping, RegistryEntity, DevelopmentStatus,
)

SHA = "a" * 64


def base(**over):
    rec = {
        "claim_id": "test-claim",
        "statement": "Test statement.",
        "entities": [{"type": "gene", "id": "gene:ITGB6", "label": "ITGB6"}],
        "relation": "expresses",
        "direction": "up",
        "evidence_class": "rna_expression",
        "species": "human",
        "provenance": {"peer_reviewed": True},
        "source": {"pmid": "12345678"},
        "source_access": "full_text_oa",
    }
    rec.update(over)
    return rec


def verified(**over):
    rec = base(
        supporting_quote="a short verbatim quote",
        verification_status="verified",
        verification_reason="quote found in cached full text",
        verified_on=date(2026, 11, 26).isoformat(),
        extraction_run_id="ext-1",
        verification_run_id="ver-1",
    )
    rec.update(over)
    return rec


def test_minimal_unverified_ok():
    ClaimRecord.model_validate(base())


def test_verified_ok():
    ClaimRecord.model_validate(verified())


@pytest.mark.parametrize("field", ["supporting_quote"])
def test_verified_requires_quote(field):
    with pytest.raises(ValidationError, match="supporting_quote"):
        ClaimRecord.model_validate(verified(**{field: None}))


def test_verified_without_pmid_or_doi_needs_url_sha_and_cache():
    src = {"url": "https://example.org/pr"}
    with pytest.raises(ValidationError):
        ClaimRecord.model_validate(verified(source=src, source_access="press_release"))
    with pytest.raises(ValidationError):
        ClaimRecord.model_validate(
            verified(source={**src, "content_sha256": SHA}, source_access="press_release")
        )
    ClaimRecord.model_validate(
        verified(
            source={**src, "content_sha256": SHA, "raw_cache_path": "data/raw/url/x.html"},
            source_access="press_release",
        )
    )


def test_verified_doi_only_still_needs_sha():
    with pytest.raises(ValidationError, match="content_sha256"):
        ClaimRecord.model_validate(verified(source={"doi": "10.1000/xyz"}))
    ClaimRecord.model_validate(verified(source={"doi": "10.1000/xyz", "content_sha256": SHA}))


def test_source_needs_an_identifier():
    with pytest.raises(ValidationError, match="identifier|pmid, doi, url"):
        ClaimRecord.model_validate(base(source={"journal": "X"}))


def test_non_unverified_status_needs_reason():
    with pytest.raises(ValidationError, match="verification_reason"):
        ClaimRecord.model_validate(base(verification_status="failed"))


def test_self_verification_rejected():
    with pytest.raises(ValidationError, match="self-verified"):
        ClaimRecord.model_validate(verified(verification_run_id="ext-1"))


def test_quote_word_limit():
    with pytest.raises(ValidationError, match="25 words"):
        ClaimRecord.model_validate(base(supporting_quote=" ".join(["w"] * 26)))


def test_found_via_cannot_be_source():
    with pytest.raises(ValidationError, match="found_via"):
        ClaimRecord.model_validate(base(found_via="12345678"))


@pytest.mark.parametrize(
    "species,label,ok",
    [
        ("human", "ITGB6", True), ("human", "Itgb6", False), ("human", "C1orf112", True),
        ("mouse", "Itgb6", True), ("mouse", "ITGB6", False), ("mouse", "H2", True),
        ("in_vitro_human", "COL1A1", True),
    ],
)
def test_gene_case_follows_species(species, label, ok):
    rec = base(species=species, entities=[{"type": "gene", "id": f"gene:{label}", "label": label}])
    if ok:
        ClaimRecord.model_validate(rec)
    else:
        with pytest.raises(ValidationError, match="wrong case"):
            ClaimRecord.model_validate(rec)


def test_cohort_arm_roles():
    for role in ("disease", "comparator_disease", "control"):
        CohortArm(label="x", role=role, n_subjects=1)
    with pytest.raises(ValidationError):
        CohortArm(label="x", role="healthy")


def test_removed_enum_values_rejected():
    with pytest.raises(ValidationError):
        ClaimRecord.model_validate(base(evidence_class="sponsor_disclosure"))
    with pytest.raises(ValidationError):
        ClaimRecord.model_validate(base(relation="development_discontinued"))


def test_label_mapping_requires_cell_state_and_default_provisional():
    lm = {"cell_state_id": "cs:aberrant-basaloid",
          "atlas_labels": [{"atlas": "Habermann 2020", "label": "KRT5-/KRT17+"}]}
    with pytest.raises(ValidationError, match="cell_state"):
        ClaimRecord.model_validate(base(label_mapping=[lm]))
    rec = ClaimRecord.model_validate(base(
        entities=[{"type": "cell_state", "id": "cs:aberrant-basaloid", "label": "aberrant basaloid"}],
        label_mapping=[lm],
    ))
    assert rec.label_mapping[0].provisional is True
    with pytest.raises(ValidationError, match="equated_by_pmid"):
        LabelMapping.model_validate({**lm, "provisional": False})


def test_alias_non_provisional_needs_evidence():
    with pytest.raises(ValidationError):
        EntityAlias(alias="PLN-74809", provisional=False)
    EntityAlias(alias="PLN-74809", provisional=False,
                evidence_url="https://clinicaltrials.gov/study/NCT00000000",
                evidence_quote="Drug: PLN-74809")


def test_development_status_only_on_drug_and_follows_fidelity_rules():
    ds = {"indication": "IPF", "status": "discontinued",
          "source": {"url": "https://example.org/pr"}, "source_access": "press_release",
          "supporting_quote": "q", "verification_status": "verified",
          "verification_reason": "r"}
    with pytest.raises(ValidationError):
        DevelopmentStatus.model_validate(ds)  # no sha/cache for a URL-only source
    ds["source"].update(content_sha256=SHA, raw_cache_path="data/raw/url/x.html")
    RegistryEntity(id="drug:x", type="drug", label="x", development_status=[ds])
    with pytest.raises(ValidationError, match="drug"):
        RegistryEntity(id="gene:x", type="gene", label="X", development_status=[ds])


def test_members_only_on_complex():
    RegistryEntity(id="pc:avb6", type="protein_complex", label="αvβ6",
                   members=["gene:ITGAV", "gene:ITGB6"])
    with pytest.raises(ValidationError):
        RegistryEntity(id="gene:ITGAV", type="gene", label="ITGAV", members=["x"])


def test_extra_fields_forbidden():
    with pytest.raises(ValidationError):
        ClaimRecord.model_validate(base(made_up_field=1))


# ---- migration tests -------------------------------------------------------
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("path", sorted(FIXTURES.glob("schema_v*/*.json")), ids=lambda p: p.name)
def test_old_fixtures_migrate(path):
    migrate(json.loads(path.read_text()))


def test_unknown_version_rejected():
    with pytest.raises(ValueError, match="no migration"):
        migrate({**base(), "schema_version": "0.0.1"})


def test_committed_json_schema_is_current():
    assert export.main(check=True) == 0, "run `uv run python -m schema.export`"


def test_v100_cohort_migrates_and_keeps_subjects():
    raw = {**base(), "schema_version": "1.0.0",
           "cohort_n": {"arms": [{"label": "IPF", "role": "disease", "n_subjects": 4}]}}
    rec = migrate(raw)
    assert rec.schema_version == "1.3.0"
    assert rec.cohort_n.arms[0].n_subjects == 4 and rec.cohort_n.arms[0].n_samples is None


def test_manual_capture_requires_date_hash_and_path():
    src = {"url": "https://ir.example.com/pr", "capture_method": "manual"}
    with pytest.raises(ValidationError, match="manual capture"):
        ClaimRecord.model_validate(base(source=src, source_access="press_release"))
    ClaimRecord.model_validate(base(
        source={**src, "captured_on": "2026-11-27", "content_sha256": SHA,
                "raw_cache_path": "data/raw/url/ir.example.com/x.html"},
        source_access="press_release"))


def test_corroborating_copy_validated():
    copy = {"url": "https://wire.example.com/pr", "raw_cache_path": "data/raw/url/w/x.html",
            "content_sha256": SHA, "capture_method": "http_fetch"}
    rec = ClaimRecord.model_validate(base(source={"pmid": "12345678", "corroborated_by": [copy]}))
    assert rec.source.corroborated_by[0].capture_method == "http_fetch"
    with pytest.raises(ValidationError):
        ClaimRecord.model_validate(base(source={"pmid": "12345678",
                                                "corroborated_by": [{**copy, "capture_method": "manual"}]}))


def test_alias_assertion_verified_quote_must_name_both():
    from schema.models import AliasAssertion
    a = dict(alias_id="a-1", entity_type="drug", name="Bexotegrast", alias="PLN-74809",
             source={"pmid": "38843105"}, source_access="full_text_oa",
             supporting_quote="Bexotegrast (PLN-74809) is an oral drug",
             verification_status="verified", verification_reason="r", verified_on="2026-11-27",
             extraction_run_id="e", verification_run_id="v")
    AliasAssertion.model_validate(a)
    with pytest.raises(ValidationError, match="both names"):
        AliasAssertion.model_validate({**a, "supporting_quote": "Bexotegrast is an oral drug"})
    with pytest.raises(ValidationError, match="self-verified"):
        AliasAssertion.model_validate({**a, "verification_run_id": "e"})


def _m(id_, fam):
    return {"provider": "blablador", "id": id_, "family": fam}


def test_model_refs_enforce_different_family():
    v = verified(extraction_model=_m("m-a-70b", "fam-a"), verification_model=_m("m-b-8b", "fam-b"))
    ClaimRecord.model_validate(v)
    with pytest.raises(ValidationError, match="both family"):
        ClaimRecord.model_validate({**v, "verification_model": _m("m-a-8b", "FAM-A")})
    with pytest.raises(ValidationError, match="same model"):
        ClaimRecord.model_validate({**v, "verification_model": _m("m-a-70b", "fam-b")})


def test_verified_requires_verification_model_only_when_extraction_model_recorded():
    # pre-1.3.0 style records (no model refs) remain valid; new pipeline records always carry them
    ClaimRecord.model_validate(verified())
