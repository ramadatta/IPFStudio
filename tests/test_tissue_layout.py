"""The tissue schematic places a card only where its own `location` text says.

data/overview/tissue-layout.json maps exact location strings to drawn zones. These tests keep
that mapping in step with the healthy-lung export: no card location left unmapped, no stale
match strings, no duplicate zone ids.
"""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LAYOUT = ROOT / "data" / "overview" / "tissue-layout.json"
PAGE = ROOT / "data" / "exports" / "overview" / "healthy-lung.json"


@pytest.fixture(scope="module")
def zones():
    return json.loads(LAYOUT.read_text())["zones"]


@pytest.fixture(scope="module")
def locations():
    page = json.loads(PAGE.read_text())
    return {(it.get("location") or "").strip()
            for sec in page["sections"] for it in sec["items"]} - {""}


def test_zone_shape(zones):
    for z in zones:
        assert set(z) == {"id", "label", "match"}, z
        assert z["id"] and z["label"] and isinstance(z["match"], list) and z["match"]


def test_zone_ids_unique(zones):
    ids = [z["id"] for z in zones]
    assert len(ids) == len(set(ids)), ids


def test_every_location_is_placed(zones, locations):
    matched = {m for z in zones for m in z["match"]}
    missing = sorted(locations - matched)
    assert not missing, f"card locations with no zone: {missing}"


def test_no_stale_match_strings(zones, locations):
    stale = sorted({m for z in zones for m in z["match"]} - locations)
    assert not stale, f"match strings not found on any card: {stale}"
