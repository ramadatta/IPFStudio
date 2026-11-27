import json

import pytest

from pipeline import retrieve, trials


def study(nct, interventions, conditions=("Idiopathic Pulmonary Fibrosis",), phases=("PHASE3",),
          status="COMPLETED", why=None, start="2020-01-01", study_type="INTERVENTIONAL"):
    return {"protocolSection": {
        "identificationModule": {"nctId": nct, "briefTitle": f"Trial {nct}"},
        "statusModule": {"overallStatus": status, "whyStopped": why, "startDateStruct": {"date": start}},
        "designModule": {"phases": list(phases), "studyType": study_type, "enrollmentInfo": {"count": 100}},
        "sponsorCollaboratorsModule": {"leadSponsor": {"name": "Sponsor"}},
        "conditionsModule": {"conditions": list(conditions)},
        "armsInterventionsModule": {"interventions": [{"name": n} for n in interventions]}},
        "hasResults": False}


@pytest.mark.parametrize("term,name,ok", [
    ("pirfenidone", "Pirfenidone", True),
    ("pirfenidone", "LYT-100 (Deupirfenidone)", False),
    ("BI 1015550", "BI1015550", True),
    ("BI 1015550", "BI-1015550 18 mg", True),
    ("nintedanib", "Nintedanib 150 mg bid", True),
    ("", "anything", False),
])
def test_names_match_whole_words(term, name, ok):
    assert trials.names_match(term, name) is ok


def test_registry_summary_filters_and_keeps_why_stopped_verbatim(tmp_path, monkeypatch):
    monkeypatch.setattr(trials, "RAW", tmp_path)
    data = {"studies": [
        study("NCT00000001", ["Drug X"], phases=("PHASE2",), status="TERMINATED", why="Futility at interim analysis"),
        study("NCT00000002", ["Drug X", "Placebo"], phases=("PHASE3",), start="2022-05-01"),
        study("NCT00000003", ["Deudrug X"]),                                   # different drug
        study("NCT00000004", ["Drug X"], conditions=("Systemic Sclerosis",)),  # not IPF
        study("NCT00000005", ["Drug X"], study_type="OBSERVATIONAL"),
    ]}
    p = trials._cache_path("Drug X")
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps(data))
    retrieve._meta_path(p).write_text(json.dumps({"path": str(p), "url": "u", "sha256": "x",
                                                  "fetched_at": "2026-11-27T10:00:00+00:00", "status": 200,
                                                  "content_type": "application/json"}))
    r = trials.registry_summary(["Drug X"])
    assert [t["nct"] for t in r["trials"]] == ["NCT00000002", "NCT00000001"]  # phase 3 first
    assert r["trials"][1]["why_stopped"] == "Futility at interim analysis"
    assert r["retrieved_on"] == "2026-11-27" and r["not_fetched"] == []


def test_missing_cache_is_reported_not_filled(tmp_path, monkeypatch):
    monkeypatch.setattr(trials, "RAW", tmp_path)
    r = trials.registry_summary(["Never fetched"])
    assert r["not_fetched"] == ["Never fetched"] and r["trials"] == [] and r["retrieved_on"] is None


def T(nct, status, phase="PHASE3", why=None):
    return {"nct": nct, "status": status, "phases": [phase], "why_stopped": why}


def test_flag_pipeline_drug_whose_top_trial_was_stopped():
    reg = {"trials": [T("NCT1", "TERMINATED", "PHASE2", "DSMB recommendation"), T("NCT2", "COMPLETED", "PHASE2")],
           "not_fetched": []}
    f = trials.registry_flags(reg, "pipeline")
    assert len(f) == 1 and "NCT1" in f[0] and "“DSMB recommendation”" in f[0] and "out of date" in f[0]


def test_flag_pipeline_drug_with_no_registry_trial():
    assert "No interventional IPF trial" in trials.registry_flags({"trials": [], "not_fetched": []}, "pipeline")[0]


def test_no_flag_for_active_pipeline_drug_or_approved_drug():
    reg = {"trials": [T("NCT1", "RECRUITING"), T("NCT2", "TERMINATED")], "not_fetched": []}
    assert trials.registry_flags(reg, "pipeline") == []
    assert trials.registry_flags(reg, "approved") == []


def test_flag_failed_drug_with_active_trial_and_terminated_wording_mismatch():
    reg = {"trials": [T("NCT9", "COMPLETED", "PHASE2")], "not_fetched": []}
    f = trials.registry_flags(reg, "failed", "Phase 2 study terminated early for adverse events (2025 review)")
    assert len(f) == 1 and "no terminated IPF trial" in f[0]
    reg2 = {"trials": [T("NCT8", "RECRUITING")], "not_fetched": []}
    assert "NCT8" in trials.registry_flags(reg2, "failed")[0]


@pytest.mark.parametrize("term,name,ok", [
    ("dasatinib quercetin", "Dasatinib + Quercetin", True),
    ("dasatinib quercetin", "Dasatinib", False),
    ("prednisone azathioprine", "Prednisone and Azathioprine", True),
])
def test_combination_names(term, name, ok):
    assert trials.names_match(term, name) is ok


def test_generic_pulmonary_fibrosis_condition_needs_ipf_in_title():
    s = trials.summarise_study(study("NCT1", ["Drug X"], conditions=("Pulmonary Fibrosis",)))
    s["title"] = "Drug X in Idiopathic Pulmonary Fibrosis"
    assert trials.relevant(s, ["Drug X"])
    s["title"] = "Drug X in scleroderma lung"
    assert not trials.relevant(s, ["Drug X"])
