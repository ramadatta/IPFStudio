import json

import httpx
import pytest

from pipeline import retrieve
from pipeline.text import normalise, quote_in_text


@pytest.fixture
def tmp_root(tmp_path, monkeypatch):
    monkeypatch.setattr(retrieve, "ROOT", tmp_path)
    monkeypatch.setattr(retrieve, "RAW", tmp_path / "data" / "raw")
    return tmp_path


def make_fetcher(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    f = retrieve.Fetcher(client=client)
    f._min_interval = {}
    return f


def test_cache_prevents_second_request(tmp_root):
    calls = []

    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(200, content=b"<html>hello</html>", headers={"content-type": "text/html"})

    f = make_fetcher(handler)
    e1 = retrieve.fetch_url("https://example.org/pr", f)
    e2 = retrieve.fetch_url("https://example.org/pr", f)
    assert len(calls) == 1
    assert e1.sha256 == e2.sha256 == retrieve.sha256_file(tmp_root / e1.path)


def test_http_error_is_raised_not_cached(tmp_root):
    f = make_fetcher(lambda req: httpx.Response(403))
    with pytest.raises(retrieve.RetrievalError, match="403"):
        retrieve.fetch_url("https://example.org/blocked", f)
    assert not retrieve.url_cache_path("https://example.org/blocked").exists()


def test_rejects_bad_ids(tmp_root):
    with pytest.raises(retrieve.RetrievalError):
        retrieve.get_paper("PMC123")
    with pytest.raises(retrieve.RetrievalError):
        retrieve.get_trial("NCT123")
    with pytest.raises(retrieve.RetrievalError):
        retrieve.fetch_url("file:///etc/passwd")


def test_get_paper_mismatched_pmid_rejected(tmp_root):
    body = {"resultList": {"result": [{"pmid": "999", "isOpenAccess": "N"}]}}
    f = make_fetcher(lambda req: httpx.Response(200, json=body))
    with pytest.raises(retrieve.RetrievalError, match="returned pmid"):
        retrieve.get_paper("123", f)


def test_get_paper_not_oa_is_abstract_only_and_flags_retraction(tmp_root):
    core = {"resultList": {"result": [{
        "pmid": "123", "doi": "10.1/x", "isOpenAccess": "N", "pubYear": "2020",
        "pubTypeList": {"pubType": ["Journal Article", "Retracted Publication"]},
    }]}}
    summ = {"result": {"123": {"articleids": [{"idtype": "doi", "value": "10.1/y"}], "pubtype": []}}}

    def handler(req):
        return httpx.Response(200, json=summ if "esummary" in str(req.url) else core)

    rec = retrieve.get_paper("123", make_fetcher(handler))
    assert rec.source_access == "abstract_only"
    assert rec.retracted is True
    assert any("DOI mismatch" in w for w in rec.warnings)


def test_api_key_not_written_to_cache_meta(tmp_root, monkeypatch):
    monkeypatch.setenv("NCBI_API_KEY", "SECRET")
    f = make_fetcher(lambda req: httpx.Response(200, json={}))
    e = f.get("https://eutils.ncbi.nlm.nih.gov/x", tmp_root / "x.json",
              params=retrieve._ncbi_params({"db": "pubmed"}))
    assert "SECRET" not in json.dumps(e.__dict__)


def test_quote_matching_normalises_typography():
    assert quote_in_text("integrin αVβ6 – elevated", "Integrin αVβ6 - elevated here")
    assert not quote_in_text("", "anything")
    assert normalise("A  B") == "a b"
