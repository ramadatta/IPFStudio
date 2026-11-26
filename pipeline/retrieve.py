"""Retrieval: Europe PMC, NCBI E-utilities, ClinicalTrials.gov and plain URLs.

Every raw response is cached under data/raw/ with a sidecar .meta.json recording
the URL, fetch time, HTTP status and SHA-256 of the bytes. Extraction and
verification read only from this cache, so they never call the network again.

Only identifiers returned by an API end up in the output. PMIDs from Europe PMC
are cross-checked against NCBI esummary, and any DOI mismatch is recorded.

CLI:
    uv run python -m pipeline.retrieve paper 33859634 34666752
    uv run python -m pipeline.retrieve search "aberrant basaloid IPF" --max 20
    uv run python -m pipeline.retrieve trial NCT04396756
    uv run python -m pipeline.retrieve url https://example.org/press-release
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"

EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
CTGOV = "https://clinicaltrials.gov/api/v2/studies"

USER_AGENT = "ipfstudio-pipeline/0.1 (research; open-access literature retrieval)"
PMID_RE = re.compile(r"^\d{1,9}$")
NCT_RE = re.compile(r"^NCT\d{8}$")


class RetrievalError(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# Cache
# --------------------------------------------------------------------------- #
@dataclass
class CacheEntry:
    path: str            # relative to repo root
    url: str
    sha256: str
    fetched_at: str
    status: int
    content_type: str | None
    capture_method: str = "api"        # api | http_fetch | manual
    captured_on: str | None = None     # ISO date, required for manual
    label: str | None = None           # stable handle for manual captures
    note: str | None = None


def _rel(p: Path) -> str:
    return str(p.relative_to(ROOT))


def _meta_path(p: Path) -> Path:
    return p.with_name(p.name + ".meta.json")


def read_cache(path: Path) -> CacheEntry | None:
    meta = _meta_path(path)
    if path.exists() and meta.exists():
        return CacheEntry(**json.loads(meta.read_text()))
    return None


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Fetcher:
    """HTTP with per-host rate limits and a write-once cache."""

    def __init__(self, refresh: bool = False, client: httpx.Client | None = None):
        self.refresh = refresh
        self.client = client or httpx.Client(
            timeout=60, follow_redirects=True, headers={"User-Agent": USER_AGENT}
        )
        ncbi_rate = 10 if os.environ.get("NCBI_API_KEY") else 3
        self._min_interval = {"eutils.ncbi.nlm.nih.gov": 1.0 / ncbi_rate}
        self._last: dict[str, float] = {}

    def _throttle(self, host: str) -> None:
        gap = self._min_interval.get(host, 0.34)
        wait = self._last.get(host, 0) + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last[host] = time.monotonic()

    def get(self, url: str, dest: Path, params: dict | None = None,
            capture_method: str = "api") -> CacheEntry:
        hit = read_cache(dest)
        if hit and (not self.refresh or hit.capture_method == "manual"):
            return hit  # a manual capture is never overwritten by a fetch
        host = urlparse(url).netloc
        self._throttle(host)
        try:
            resp = self.client.get(url, params=params)
        except httpx.HTTPError as e:
            raise RetrievalError(f"{url}: {e}") from e
        if resp.status_code != 200:
            raise RetrievalError(f"{url}: HTTP {resp.status_code}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(resp.content)
        # Strip the API key from the recorded URL.
        recorded = str(resp.request.url).split("&api_key=")[0]
        entry = CacheEntry(
            path=_rel(dest),
            url=recorded,
            sha256=hashlib.sha256(resp.content).hexdigest(),
            fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            status=resp.status_code,
            content_type=resp.headers.get("content-type"),
            capture_method=capture_method,
        )
        _meta_path(dest).write_text(json.dumps(asdict(entry), indent=2) + "\n")
        return entry


# --------------------------------------------------------------------------- #
# Papers
# --------------------------------------------------------------------------- #
@dataclass
class PaperRecord:
    """Manifest for one cached paper. Every value is copied from an API response."""

    pmid: str
    pmcid: str | None
    doi: str | None
    title: str | None
    first_author: str | None
    author_string: str | None
    journal: str | None
    year: int | None
    is_open_access: bool
    license: str | None
    pub_types: list[str]
    retracted: bool | None
    grants: list[dict]
    source_access: str                       # full_text_oa | abstract_only
    metadata: CacheEntry
    fulltext: CacheEntry | None = None
    ncbi_summary: CacheEntry | None = None
    ncbi_doi: str | None = None
    warnings: list[str] = field(default_factory=list)


def _ncbi_params(extra: dict) -> dict:
    p = {"tool": "ipfstudio", **extra}
    if key := os.environ.get("NCBI_API_KEY"):
        p["api_key"] = key
    return p


RETRACTION_TYPES = {"retracted publication", "retraction of publication"}


def get_paper(pmid: str, fetcher: Fetcher | None = None) -> PaperRecord:
    if not PMID_RE.match(pmid):
        raise RetrievalError(f"not a PMID: {pmid!r}")
    f = fetcher or Fetcher()
    base = RAW / "papers" / pmid

    meta = f.get(
        f"{EPMC}/search",
        base / "epmc_core.json",
        params={"query": f"EXT_ID:{pmid} AND SRC:MED", "format": "json", "resultType": "core"},
    )
    results = json.loads((ROOT / meta.path).read_text())["resultList"]["result"]
    if not results:
        raise RetrievalError(f"PMID {pmid} not found in Europe PMC")
    r = results[0]
    if r.get("pmid") != pmid:
        raise RetrievalError(f"Europe PMC returned pmid {r.get('pmid')!r} for {pmid}")

    pub_types = (r.get("pubTypeList") or {}).get("pubType") or []
    authors = (r.get("authorList") or {}).get("author") or []
    jinfo = r.get("journalInfo") or {}
    is_oa = r.get("isOpenAccess") == "Y"
    pmcid = r.get("pmcid")

    rec = PaperRecord(
        pmid=pmid,
        pmcid=pmcid,
        doi=r.get("doi"),
        title=r.get("title"),
        first_author=(authors[0].get("fullName") if authors else None),
        author_string=r.get("authorString"),
        journal=(jinfo.get("journal") or {}).get("medlineAbbreviation")
        or (jinfo.get("journal") or {}).get("title"),
        year=int(r["pubYear"]) if r.get("pubYear") else None,
        is_open_access=is_oa,
        license=r.get("license"),
        pub_types=pub_types,
        retracted=any(t.lower() in RETRACTION_TYPES for t in pub_types),
        grants=(r.get("grantsList") or {}).get("grant") or [],
        source_access="abstract_only",
        metadata=meta,
    )

    if is_oa and pmcid:
        try:
            rec.fulltext = f.get(f"{EPMC}/{pmcid}/fullTextXML", base / "fulltext.xml")
            rec.source_access = "full_text_oa"
        except RetrievalError as e:
            rec.warnings.append(f"full text fetch failed: {e}")
    else:
        rec.warnings.append("not open access in Europe PMC; abstract only")

    # Cross-check against NCBI so a bad Europe PMC record can't slip a wrong id through.
    try:
        rec.ncbi_summary = f.get(
            f"{EUTILS}/esummary.fcgi",
            base / "ncbi_esummary.json",
            params=_ncbi_params({"db": "pubmed", "id": pmid, "retmode": "json"}),
        )
        summ = json.loads((ROOT / rec.ncbi_summary.path).read_text())
        doc = summ.get("result", {}).get(pmid)
        if not doc or doc.get("error"):
            rec.warnings.append("PMID not found in NCBI esummary")
        else:
            ids = {a["idtype"]: a["value"] for a in doc.get("articleids", [])}
            rec.ncbi_doi = ids.get("doi")
            if rec.doi and rec.ncbi_doi and rec.doi.lower() != rec.ncbi_doi.lower():
                rec.warnings.append(f"DOI mismatch: EPMC {rec.doi} vs NCBI {rec.ncbi_doi}")
            ncbi_types = {t.lower() for t in doc.get("pubtype", [])}
            if ncbi_types & RETRACTION_TYPES:
                rec.retracted = True
    except RetrievalError as e:
        rec.warnings.append(f"NCBI cross-check failed: {e}")

    (base / "paper.json").write_text(json.dumps(asdict(rec), indent=2) + "\n")
    return rec


def load_paper(pmid: str) -> PaperRecord:
    """Read a cached paper manifest. Never touches the network."""
    path = RAW / "papers" / pmid / "paper.json"
    if not path.exists():
        raise RetrievalError(f"PMID {pmid} not cached; run `pipeline.retrieve paper {pmid}`")
    d = json.loads(path.read_text())
    for k in ("metadata", "fulltext", "ncbi_summary"):
        if d.get(k):
            d[k] = CacheEntry(**d[k])
    return PaperRecord(**d)


def search(query: str, max_results: int = 25, fetcher: Fetcher | None = None) -> list[dict]:
    """Europe PMC search restricted to open-access full text indexed in Europe PMC with a PMID."""
    f = fetcher or Fetcher()
    q = f"({query}) AND OPEN_ACCESS:y AND IN_EPMC:y AND SRC:MED"
    key = hashlib.sha256(f"{q}|{max_results}".encode()).hexdigest()[:16]
    entry = f.get(
        f"{EPMC}/search",
        RAW / "search" / f"{key}.json",
        params={"query": q, "format": "json", "resultType": "lite", "pageSize": max_results},
    )
    data = json.loads((ROOT / entry.path).read_text())
    hits = []
    for r in data.get("resultList", {}).get("result", []):
        if r.get("pmid") and r.get("pmcid") and r.get("isOpenAccess") == "Y":
            hits.append({k: r.get(k) for k in ("pmid", "pmcid", "doi", "title", "pubYear", "journalTitle")})
    return hits


# --------------------------------------------------------------------------- #
# Trials and plain URLs
# --------------------------------------------------------------------------- #
def get_trial(nct: str, fetcher: Fetcher | None = None) -> CacheEntry:
    if not NCT_RE.match(nct):
        raise RetrievalError(f"not an NCT id: {nct!r}")
    f = fetcher or Fetcher()
    return f.get(f"{CTGOV}/{nct}", RAW / "trials" / f"{nct}.json", params={"format": "json"})


def url_cache_path(url: str) -> Path:
    host = urlparse(url).netloc.replace(":", "_")
    return RAW / "url" / host / (hashlib.sha256(url.encode()).hexdigest()[:20] + ".html")


def fetch_url(url: str, fetcher: Fetcher | None = None) -> CacheEntry:
    """Plain fetch for sources outside the literature APIs (e.g. press releases)."""
    if urlparse(url).scheme not in ("http", "https"):
        raise RetrievalError(f"refusing non-http url {url!r}")
    f = fetcher or Fetcher()
    return f.get(url, url_cache_path(url), capture_method="http_fetch")


def register_manual(file: Path, url: str, captured_on: str, label: str, note: str | None = None) -> CacheEntry:
    """Place a page saved from a browser into the cache as a `manual` capture.

    Only the bytes are read. The file is never executed or parsed beyond a sanity check.
    """
    from datetime import date as _date

    if urlparse(url).scheme not in ("http", "https"):
        raise RetrievalError(f"refusing non-http url {url!r}")
    _date.fromisoformat(captured_on)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,80}", label):
        raise RetrievalError("label must be lowercase letters, digits and hyphens")
    data = Path(file).read_bytes()
    head = data[:2048].lstrip().lower()
    if not (head.startswith(b"<!doctype html") or head.startswith(b"<html") or b"<html" in head):
        raise RetrievalError("only HTML captures are supported (save the page as 'Webpage, HTML only')")
    if (other := find_manual(label)) and other.url != url:
        raise RetrievalError(f"label {label!r} already used for {other.url}")
    dest = url_cache_path(url)
    existing = read_cache(dest)
    if existing and existing.capture_method == "manual" and existing.sha256 != hashlib.sha256(data).hexdigest():
        raise RetrievalError(f"a different manual capture already exists at {existing.path}; remove it first")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    entry = CacheEntry(
        path=_rel(dest), url=url, sha256=hashlib.sha256(data).hexdigest(),
        fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), status=200,
        content_type="text/html", capture_method="manual", captured_on=captured_on,
        label=label, note=note,
    )
    _meta_path(dest).write_text(json.dumps(asdict(entry), indent=2) + "\n")
    return entry


def find_manual(label: str) -> CacheEntry | None:
    for meta in sorted((RAW / "url").glob("*/*.meta.json")):
        d = json.loads(meta.read_text())
        if d.get("capture_method") == "manual" and d.get("label") == label:
            return CacheEntry(**d)
    return None


# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline.retrieve")
    ap.add_argument("--refresh", action="store_true", help="ignore cache and refetch")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("paper"); p.add_argument("pmids", nargs="+")
    s = sub.add_parser("search"); s.add_argument("query"); s.add_argument("--max", type=int, default=25)
    t = sub.add_parser("trial"); t.add_argument("ncts", nargs="+")
    u = sub.add_parser("url"); u.add_argument("urls", nargs="+")
    m = sub.add_parser("register-manual", help="add a browser-saved HTML page as a manual capture")
    m.add_argument("file", type=Path); m.add_argument("--url", required=True)
    m.add_argument("--captured-on", required=True, help="YYYY-MM-DD"); m.add_argument("--label", required=True)
    m.add_argument("--note")
    a = ap.parse_args(argv)
    if a.cmd == "register-manual":
        try:
            e = register_manual(a.file, a.url, a.captured_on, a.label, a.note)
        except (RetrievalError, ValueError, OSError) as e:
            print(f"FAILED: {e}", file=sys.stderr); return 1
        print(f"{e.path}\t{e.sha256}\tmanual {e.captured_on}\t{e.label}")
        return 0
    f = Fetcher(refresh=a.refresh)
    rc = 0
    if a.cmd == "paper":
        for pmid in a.pmids:
            try:
                r = get_paper(pmid, f)
                print(f"{pmid}\t{r.source_access}\t{r.pmcid}\t{r.doi}\tretracted={r.retracted}\t{'; '.join(r.warnings)}")
            except RetrievalError as e:
                print(f"{pmid}\tFAILED\t{e}", file=sys.stderr); rc = 1
    elif a.cmd == "search":
        for h in search(a.query, a.max, f):
            print(json.dumps(h))
    elif a.cmd == "trial":
        for nct in a.ncts:
            try:
                e = get_trial(nct, f); print(f"{nct}\t{e.path}\t{e.sha256}")
            except RetrievalError as e:
                print(f"{nct}\tFAILED\t{e}", file=sys.stderr); rc = 1
    elif a.cmd == "url":
        for url in a.urls:
            try:
                e = fetch_url(url, f); print(f"{e.path}\t{e.sha256}\t{e.url}")
            except RetrievalError as e:
                print(f"{url}\tFAILED\t{e}", file=sys.stderr); rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
