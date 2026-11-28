"""Figures from source papers, shown next to the overview cards they illustrate.

A figure is the source itself, so it adds no claim of ours; the rules are about provenance:
- the image comes from PMC's open-access dataset (AWS Open Data bucket `pmc-oa-opendata`),
  fetched through the write-once cache with a sidecar, and its md5 must match the one PMC
  publishes in the article's metadata JSON;
- the licence comes from that same API metadata (cross-checked against paper.json) and must be
  a Creative Commons licence; the image is shown unmodified (resized only) with a credit line
  built from API metadata;
- the label and legend are copied verbatim from the cached full-text XML;
- curation (data/overview/figures.json) is checked in code: the figure must come from one of
  the card's own evidence sources, its legend must name something the card names, and a
  legend that describes mouse work can never be attached as a human figure.

    uv run python -m pipeline.figures candidates [page]   # legend matches per card, for curation
    uv run python -m pipeline.figures fetch                # fetch the curated images (network)
    (pipeline.overview export then checks the curation and writes web copies)
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

from pipeline.retrieve import RAW, ROOT, Fetcher, load_paper, read_cache
from pipeline.text import normalise

BUCKET = "https://pmc-oa-opendata.s3.amazonaws.com"
CURATION = ROOT / "data" / "overview" / "figures.json"
FIG_EXPORT = ROOT / "data" / "exports" / "figures"
XLINK = "{http://www.w3.org/1999/xlink}href"
ALLOWED_LICENCES = {"CC BY", "CC BY-SA", "CC BY-NC", "CC BY-NC-SA", "CC BY-NC-ND", "CC BY-ND", "CC0"}
MOUSE_RE = re.compile(r"\b(mouse|mice|murine|bleomycin|rat|rats)\b", re.I)
SPECIES = ("human", "mouse", "human_and_mouse", "human_cells_in_vitro", "not_stated")
WEB_WIDTH, THUMB_WIDTH = 1400, 520


# --------------------------------------------------------------------------- #
# Figures in the cached full text
# --------------------------------------------------------------------------- #
def _flat(el: ET.Element | None) -> str:
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip() if el is not None else ""


@lru_cache(maxsize=None)
def figures_in_xml(pmid: str) -> tuple[dict, ...]:
    """Every <fig> with an image: id, label, verbatim caption, image href(s), licence URL."""
    p = RAW / "papers" / pmid / "fulltext.xml"
    if not p.exists():
        return ()
    root = ET.fromstring(p.read_bytes())
    lic = root.find(".//permissions/license")
    lic_url = lic.get(XLINK) if lic is not None else None
    out = []
    for fig in root.iter("fig"):
        hrefs = [g.get(XLINK) for g in fig.iter("graphic") if g.get(XLINK)]
        if not hrefs:
            continue
        out.append({"pmid": pmid, "fig": fig.get("id") or hrefs[0], "label": _flat(fig.find("label")),
                    "caption": _flat(fig.find("caption")), "hrefs": hrefs, "licence_url": lic_url})
    return tuple(out)


def find_figure(pmid: str, fig_id: str) -> dict | None:
    return next((f for f in figures_in_xml(pmid) if f["fig"] == fig_id), None)


# --------------------------------------------------------------------------- #
# PMC open-access dataset
# --------------------------------------------------------------------------- #
def _oa_dir(pmid: str) -> Path:
    return RAW / "papers" / pmid / "pmc_oa"


def oa_metadata(pmid: str, fetcher: Fetcher | None = None) -> dict:
    """The article's PMC OA metadata JSON (latest version), fetched through the cache."""
    rec = load_paper(pmid)
    if not rec.pmcid:
        raise ValueError(f"{pmid}: no PMCID")
    f = fetcher or Fetcher()
    listing = f.get(BUCKET + "/", _oa_dir(pmid) / "listing.xml",
                    params={"list-type": "2", "prefix": f"{rec.pmcid}.", "max-keys": "1000"})
    keys = re.findall(r"<Key>([^<]+)</Key>", (ROOT / listing.path).read_text())
    metas = sorted((k for k in keys if re.fullmatch(rf"{rec.pmcid}\.\d+/{rec.pmcid}\.\d+\.json", k)),
                   key=lambda k: int(k.split("/")[0].split(".")[1]))
    if not metas:
        raise ValueError(f"{pmid}: {rec.pmcid} not in the PMC open-access dataset")
    key = metas[-1]
    e = f.get(f"{BUCKET}/{key}", _oa_dir(pmid) / key.split("/")[1])
    return json.loads((ROOT / e.path).read_text())


def cached_oa_metadata(pmid: str) -> dict | None:
    d = _oa_dir(pmid)
    metas = sorted(d.glob("PMC*.json"), key=lambda p: int(p.stem.split(".")[1])) if d.exists() else []
    metas = [m for m in metas if not m.name.endswith(".meta.json")]
    return json.loads(metas[-1].read_text()) if metas else None


def _media_for(meta: dict, href: str) -> tuple[str, str] | None:
    """(s3 key, md5) of the media file for an XML graphic href (which may omit the extension)."""
    stem = Path(href).stem if Path(href).suffix.lower() in {".jpg", ".jpeg", ".png", ".gif", ".tif", ".webp"} else href
    best = None
    for u in meta.get("media_urls", []):
        m = re.match(r"s3://pmc-oa-opendata/([^?]+)\?md5=([0-9a-f]{32})", u)
        if not m:
            continue
        name = m.group(1).split("/")[-1]
        if Path(name).stem == stem:
            ext = Path(name).suffix.lower()
            rank = {".jpg": 0, ".jpeg": 0, ".png": 1, ".webp": 1, ".gif": 2}.get(ext, 9)
            if best is None or rank < best[0]:
                best = (rank, m.group(1), m.group(2))
    return (best[1], best[2]) if best and best[0] < 9 else None


def image_path(pmid: str, fig: dict, meta: dict | None = None) -> Path | None:
    meta = meta or cached_oa_metadata(pmid)
    media = _media_for(meta, fig["hrefs"][0]) if meta else None
    return RAW / "papers" / pmid / "figures" / media[0].split("/")[-1] if media else None


def fetch_figure(pmid: str, fig_id: str, fetcher: Fetcher | None = None) -> Path:
    fig = find_figure(pmid, fig_id)
    if not fig:
        raise ValueError(f"{pmid}: no figure {fig_id!r} in the cached XML")
    meta = oa_metadata(pmid, fetcher)
    media = _media_for(meta, fig["hrefs"][0])
    if not media:
        raise ValueError(f"{pmid}: no image for {fig['hrefs'][0]!r} in the PMC OA dataset")
    key, md5 = media
    dest = RAW / "papers" / pmid / "figures" / key.split("/")[-1]
    (fetcher or Fetcher()).get(f"{BUCKET}/{key}", dest)
    got = hashlib.md5(dest.read_bytes()).hexdigest()
    if got != md5:
        dest.unlink()
        dest.with_name(dest.name + ".meta.json").unlink(missing_ok=True)
        raise ValueError(f"{pmid}/{key}: md5 {got} != published {md5}")
    return dest


def licence(pmid: str) -> str | None:
    """Licence code from the PMC OA metadata, cross-checked with Europe PMC's paper.json."""
    meta = cached_oa_metadata(pmid)
    code = (meta or {}).get("license_code")
    epmc = (load_paper(pmid).license or "").upper().strip()
    if code and epmc and code.upper() != epmc:
        return None  # sources disagree: do not guess
    return code


# --------------------------------------------------------------------------- #
# Curation
# --------------------------------------------------------------------------- #
def card_terms(it: dict) -> list[str]:
    from pipeline.links import _cell_variants, _drug_variants, _strip_paren
    terms = {_strip_paren(it["name"])}
    terms |= set(_cell_variants(it)) | set(_drug_variants(it))
    terms |= {lab["label"] for lab in it.get("atlas_labels", [])}
    for f in ("markers", "key_genes"):
        terms |= set(it.get(f, []) or [])
    for f in ("ligand", "receptor"):
        if it.get(f):
            terms.add(it[f])
    return sorted({t for t in terms if len(t) >= 3}, key=len, reverse=True)


def _hit(term: str, text: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(normalise(term))}(?![\w])", normalise(text), re.I) is not None


def legend_terms(it: dict, caption: str) -> list[str]:
    return [t for t in card_terms(it) if _hit(t, caption)]


def check_figures(entries: list[dict], pages: dict[str, dict]) -> list[str]:
    errs = []
    cards = {(pid, it["id"]): it for pid, p in pages.items() for s in p["sections"] for it in s.get("items", [])}
    seen = set()
    for i, e in enumerate(entries):
        where = f"figures[{i}] {e.get('page')}/{e.get('card')} {e.get('pmid')}:{e.get('fig')}"
        key = (e.get("page"), e.get("card"), e.get("pmid"), e.get("fig"))
        if key in seen:
            errs.append(f"{where}: duplicate")
        seen.add(key)
        it = cards.get((e.get("page"), e.get("card")))
        if not it:
            errs.append(f"{where}: no such card")
            continue
        pmid = str(e.get("pmid"))
        if pmid not in {str(x["pmid"]) for x in it.get("evidence", [])}:
            errs.append(f"{where}: not one of the card's evidence sources")
        fig = find_figure(pmid, str(e.get("fig")))
        if not fig:
            errs.append(f"{where}: figure not in the cached XML")
            continue
        if not legend_terms(it, fig["caption"]):
            errs.append(f"{where}: legend names nothing the card names")
        sp = e.get("species")
        if sp not in SPECIES:
            errs.append(f"{where}: species {sp!r} not one of {SPECIES}")
        elif sp == "human" and MOUSE_RE.search(fig["caption"]):
            errs.append(f"{where}: legend describes animal work but species is 'human'")
        lic = licence(pmid)
        if lic not in ALLOWED_LICENCES:
            errs.append(f"{where}: licence {lic!r} not an allowed Creative Commons licence")
        img = image_path(pmid, fig)
        if not img or not img.exists():
            errs.append(f"{where}: image not fetched")
            continue
        side = read_cache(img)
        if not side or side.sha256 != hashlib.sha256(img.read_bytes()).hexdigest():
            errs.append(f"{where}: image sha does not match its sidecar")
    return errs


def credit(pmid: str, label: str) -> str:
    r = load_paper(pmid)
    surname = (r.first_author or "").split(" ")[0]
    who = f"{surname} et al." if surname else f"PMID {pmid}"
    lab = label.rstrip(".") or "Figure"
    return f"{lab} from {who} {r.year or ''}, {r.journal or ''}".replace(" ,", ",").strip(", ")


def export_figures(pages: dict[str, dict], entries: list[dict], out: Path | None = None) -> int:
    """Writes resized web copies and attaches item['figures']. Resizing only, never cropping."""
    from PIL import Image

    out = out or FIG_EXPORT
    out.mkdir(parents=True, exist_ok=True)
    cards = {(pid, it["id"]): it for pid, p in pages.items() for s in p["sections"] for it in s.get("items", [])}
    for it in cards.values():
        it["figures"] = []
    written = set()
    for e in entries:
        pmid, fig = str(e["pmid"]), find_figure(str(e["pmid"]), e["fig"])
        img = image_path(pmid, fig)
        base = re.sub(r"[^A-Za-z0-9._-]", "_", f"{pmid}-{e['fig']}")
        dims = {}
        for suffix, width in (("", WEB_WIDTH), ("-thumb", THUMB_WIDTH)):
            name = f"{base}{suffix}.jpg"
            with Image.open(img) as im:
                im = im.convert("RGB")
                if im.width > width:
                    im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
                dims[suffix] = im.size
                if name not in written:
                    im.save(out / name, "JPEG", quality=85, optimize=True, progressive=True)
                    written.add(name)
        r = load_paper(pmid)
        cards[(e["page"], e["card"])]["figures"].append({
            "src": f"figures/{base}.jpg", "thumb": f"figures/{base}-thumb.jpg",
            "width": dims[""][0], "height": dims[""][1], "thumb_width": dims["-thumb"][0],
            "thumb_height": dims["-thumb"][1], "label": fig["label"], "caption": fig["caption"],
            "pmid": pmid, "pmcid": r.pmcid, "credit": credit(pmid, fig["label"]), "licence": licence(pmid),
            "licence_url": fig["licence_url"], "species": e["species"],
            "parts": len({Path(h).stem for h in fig["hrefs"]})})  # >1: only the first image part is shown
    for stale in out.glob("*.jpg"):
        if stale.name not in written:
            stale.unlink()
    return len(entries)


def load_curation() -> list[dict]:
    return json.loads(CURATION.read_text()) if CURATION.exists() else []


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _built_pages() -> dict[str, dict]:
    from pipeline.overview import EXPORT, PAGES
    return {pid: json.loads((EXPORT / f"{pid}.json").read_text()) for pid in PAGES if (EXPORT / f"{pid}.json").exists()}


def candidates(page_filter: str | None = None) -> None:
    for pid, page in _built_pages().items():
        if page_filter and pid != page_filter:
            continue
        for s in page["sections"]:
            for it in s.get("items", []):
                pmids = list(dict.fromkeys(str(e["pmid"]) for e in it.get("evidence", [])))
                rows = []
                for pm in pmids:
                    for f in figures_in_xml(pm):
                        hits = legend_terms(it, f["caption"])
                        if hits:
                            rows.append((len(hits), pm, f, hits))
                if rows:
                    print(f"\n== {pid}/{it['id']}  ({it['name']})")
                    for n, pm, f, hits in sorted(rows, key=lambda r: -r[0])[:6]:
                        animal = " [ANIMAL]" if MOUSE_RE.search(f["caption"]) else ""
                        print(f"  {pm}:{f['fig']} {f['label']}{animal} hits={hits[:5]} | {f['caption'][:150]}")


def fetch() -> int:
    f, bad = Fetcher(), 0
    for e in load_curation():
        try:
            p = fetch_figure(str(e["pmid"]), e["fig"], f)
            print(f"ok {e['pmid']}:{e['fig']} -> {p.relative_to(ROOT)}")
        except Exception as ex:  # visible, never silently dropped
            print(f"FAILED {e['pmid']}:{e['fig']}: {ex}")
            bad += 1
    return 1 if bad else 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["candidates"]:
        candidates(argv[1] if len(argv) > 1 else None)
        return 0
    if argv[:1] == ["fetch"]:
        return fetch()
    if argv[:1] == ["preview"] and len(argv) == 4:  # preview <pmid> <fig> <out.jpg>: fetch + copy for viewing
        p = fetch_figure(argv[1], argv[2])
        Path(argv[3]).write_bytes(p.read_bytes())
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
