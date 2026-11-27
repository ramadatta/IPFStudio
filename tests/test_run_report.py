import pytest

from pipeline.run_report import bucket


@pytest.mark.parametrize("reason,expected", [
    ("verifier error: model refused (category=bio)", "refusal: bio"),
    ("verifier error: model refused (category=None)", "refusal: None"),
    ("verifier error: rate limited: 429", "rate limited / API / connection error"),
    ("verifier quote(s) not found verbatim in cached source; ...",
     "verifier quote not located (legacy reason, cause not recorded)"),
    ("verifier quote check failed (over_length): quote 1 is verbatim but 31 words (cap 25); verifier verdict=supported",
     "verifier quote over word cap (verbatim)"),
    ("verifier quote check failed (ellipsis_stitched): ...; verifier verdict=contradicted",
     "verifier quote stitched with '...'"),
    ("verifier quote check failed (not_in_source): ...", "verifier quote not in source"),
    ("verifier quote check failed (no_quotes): no quotes returned; verifier verdict=not_found",
     "verifier quote not in source"),
    ("species: claim=human source=mouse; verifier verdict=supported", "species mismatch"),
    ("verifier verdict=not_found; ...", "source does not say this"),
    ("verifier verdict=partially_supported; ...", "partially supported"),
    ("verifier was served by claude-opus-5-5, the extraction model", "verifier served by extraction model"),
    (None, "(no reason)"),
    ("something new", "other"),
])
def test_reason_buckets(reason, expected):
    assert bucket(reason) == expected
