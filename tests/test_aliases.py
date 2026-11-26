import json

import pytest

from pipeline import extract, verify
from pipeline.registry import Registry
from tests.fakes import EXT, VER, FakeLLM, RoutedFakeLLM

LANCASTER = "38843105"
Q_DRUG = "Bexotegrast (PLN-74809) is an oral, once-daily, investigational drug"
Q_TRIAL = "INTEGRIS-IPF (PLN-74809-IPF-202; ClinicalTrials.gov: NCT04396756)"


@pytest.fixture(scope="module")
def drafted():
    ctx = extract.paper_context(LANCASTER)
    out = {"stated_aliases": [
        {"entity_type": "drug", "name": "Bexotegrast", "alias": "PLN-74809", "supporting_quote": Q_DRUG},
        {"entity_type": "cohort", "name": "INTEGRIS-IPF", "alias": "PLN-74809-IPF-202", "supporting_quote": Q_TRIAL},
        # the trap: a study code is not a drug alias, and this quote is invented
        {"entity_type": "drug", "name": "PLN-74809", "alias": "PLN-74809-109",
         "supporting_quote": "PLN-74809, also called PLN-74809-109"},
    ]}
    # the drug alias is in the abstract; route the whole set there, the trial alias quote lives in methods
    routes = {"abstract/1": {"claims": [], "stated_aliases": [out["stated_aliases"][0], out["stated_aliases"][2]]},
              "methods/1": {"stated_aliases": [out["stated_aliases"][1]]}}
    res = extract.run([ctx], RoutedFakeLLM(routes), EXT, registry=Registry.load(), run_id="ext-alias", write=False)
    return res


def test_alias_extraction_guards(drafted):
    a = {x.alias: x for x in drafted["aliases"]}
    assert a["PLN-74809"].supporting_quote == Q_DRUG
    assert a["PLN-74809"].resolved_entity_id == "drug:bexotegrast"
    assert a["PLN-74809-IPF-202"].supporting_quote == Q_TRIAL
    assert a["PLN-74809-IPF-202"].supporting_quote_chunk.startswith("methods/1")
    assert a["PLN-74809"].extraction_model.family == "fam-a"
    assert a["PLN-74809-109"].supporting_quote is None
    assert any(r.get("kind") == "alias_guard_notes" for r in drafted["rejects"])


def verdict(**over):
    v = {"verdict": "stated", "quotes": [Q_DRUG], "reason": "parenthetical equivalence"}
    v.update(over)
    return v


def test_alias_verifier_is_blind_and_verifies(drafted):
    a = next(x for x in drafted["aliases"] if x.alias == "PLN-74809")
    fake = FakeLLM([verdict()])
    res = verify.run_aliases([a], fake, VER, run_id="ver-alias", write=False)
    shown = fake.prompts[0]["user"] + fake.prompts[0]["system"]
    assert Q_DRUG not in shown and "ext-alias" not in shown
    assert json.loads(fake.prompts[0]["user"].split("Names to check:\n", 1)[1])["name_2"] == "PLN-74809"
    assert res["records"][0].verification_status == "verified"


@pytest.mark.parametrize("over,status", [
    ({"verdict": "not_stated"}, "failed"),
    ({"verdict": "contradicted"}, "conflicting"),
    ({"quotes": ["an oral, once-daily, investigational drug"]}, "unverified"),  # lacks both names
    ({"quotes": ["made-up text"]}, "unverified"),
])
def test_alias_status_mapping(drafted, over, status):
    a = next(x for x in drafted["aliases"] if x.alias == "PLN-74809")
    res = verify.run_aliases([a], FakeLLM([verdict(**over)]), VER, write=False)
    assert res["records"][0].verification_status == status
