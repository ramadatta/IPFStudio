"""CLAUDE.md is the constitution; it must not drift from schema/models.py."""

import re
from pathlib import Path

from schema.models import (SCHEMA_VERSION, AliasAssertion, ClaimRecord, CohortArm, Provenance, Source,
                           SourceCopy)

CLAUDE_MD = (Path(__file__).parent.parent / "CLAUDE.md").read_text()
BLOCK = CLAUDE_MD.split("## Evidence schema", 1)[1].split("### What", 1)[0]


def test_version_matches():
    assert f"## Evidence schema (v{SCHEMA_VERSION})" in CLAUDE_MD
    assert f'"{SCHEMA_VERSION}"' in BLOCK


def test_every_claim_field_is_documented():
    documented = set(re.findall(r"(?m)^([a-z_]+)\s", BLOCK.split("```")[1]))
    assert set(ClaimRecord.model_fields) <= documented, set(ClaimRecord.model_fields) - documented


def test_nested_fields_are_documented():
    for model in (Source, Provenance, CohortArm, SourceCopy):
        for f in model.model_fields:
            assert re.search(rf"\b{f}\b", BLOCK), f"{model.__name__}.{f} missing from CLAUDE.md"


def test_alias_assertion_documented():
    for f in AliasAssertion.model_fields:
        assert re.search(rf"\b{f}\b", CLAUDE_MD), f"AliasAssertion.{f} missing from CLAUDE.md"
