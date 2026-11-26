"""Turn cached raw sources into plain text, deterministically.

Extraction and verification both read sources through this module so that a
supporting quote can be checked by exact substring match against the same text.
Nothing here calls the network.
"""

from __future__ import annotations

import html
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class SourceText:
    kind: str                 # paper | url | trial
    key: str                  # pmid, url, nct
    text: str                 # full plain text, sections separated by blank lines
    raw_path: str
    sha256: str


def normalise(s: str) -> str:
    """Normalisation used for quote matching: NFKC, unified quotes/dashes, collapsed space."""
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"[‐-―−]", "-", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip().lower()


def quote_in_text(quote: str, text: str) -> bool:
    return bool(quote) and normalise(quote) in normalise(text)


# --------------------------------------------------------------------------- #
# JATS full text (Europe PMC fullTextXML)
# --------------------------------------------------------------------------- #
_BLOCK = {"p", "title", "caption", "label", "td", "th", "list-item", "fn", "ack"}
_SKIP = {"ref-list", "xref-group", "object-id", "inline-formula", "disp-formula", "graphic",
         "media", "supplementary-material"}


def _itertext(el: ET.Element) -> str:
    parts: list[str] = []

    def walk(e: ET.Element):
        tag = e.tag.split("}")[-1]
        if tag in _SKIP:
            if e.tail:
                parts.append(e.tail)
            return
        if e.text:
            parts.append(e.text)
        for c in e:
            walk(c)
        if tag in _BLOCK:
            parts.append("\n")
        if e.tail:
            parts.append(e.tail)

    walk(el)
    return "".join(parts)


def jats_to_text(xml_bytes: bytes) -> str:
    root = ET.fromstring(xml_bytes)
    out: list[str] = []
    front = root.find("front")
    if front is not None:
        art = front.find("article-meta")
        if art is not None:
            for path in ("title-group/article-title", "abstract"):
                for el in art.findall(path):
                    out.append(_itertext(el))
            for path in ("funding-group", "author-notes"):
                for el in art.findall(path):
                    out.append("[FRONT " + path.upper() + "]\n" + _itertext(el))
    body = root.find("body")
    if body is not None:
        out.append(_itertext(body))
    # Figure and table captions are often in floats-group rather than body.
    for fig in root.iter():
        tag = fig.tag.split("}")[-1]
        if tag in ("fig", "table-wrap") and body is not None and fig not in set(body.iter()):
            out.append(_itertext(fig))
    back = root.find("back")
    if back is not None:
        for child in back:
            if child.tag.split("}")[-1] != "ref-list":
                out.append(_itertext(child))
    text = "\n\n".join(t.strip() for t in out if t.strip())
    return re.sub(r"[ \t]+", " ", re.sub(r"\n{3,}", "\n\n", text))


def html_to_text(raw: bytes) -> str:
    t = raw.decode("utf-8", errors="replace")
    t = re.sub(r"<(script|style|noscript)\b.*?</\1>", " ", t, flags=re.S | re.I)
    t = re.sub(r"<(br|/p|/div|/li|/h\d)\b[^>]*>", "\n", t, flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    t = re.sub(r"[ \t]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n\n", t).strip()


def figure_captions(text: str) -> dict[str, str]:
    """Best-effort map 'Figure 5' -> caption text, from jats_to_text output."""
    caps = {}
    for m in re.finditer(r"(?m)^(Fig(?:ure)?\.?\s*(\d+))\s*\n(.{0,4000}?)(?=\n\n|\Z)", text, re.S):
        caps.setdefault(f"Figure {m.group(2)}", m.group(3).strip())
    return caps


# --------------------------------------------------------------------------- #
def load_paper_text(pmid: str) -> SourceText:
    from pipeline.retrieve import load_paper

    rec = load_paper(pmid)
    if rec.fulltext:
        p = ROOT / rec.fulltext.path
        return SourceText("paper", pmid, jats_to_text(p.read_bytes()), rec.fulltext.path, rec.fulltext.sha256)
    # Abstract only: take it from the cached Europe PMC metadata.
    p = ROOT / rec.metadata.path
    r = json.loads(p.read_text())["resultList"]["result"][0]
    abstract = html_to_text((r.get("abstractText") or "").encode())
    return SourceText("paper", pmid, f"{r.get('title','')}\n\n{abstract}", rec.metadata.path, rec.metadata.sha256)


def load_url_text(url: str) -> SourceText:
    from pipeline.retrieve import read_cache, url_cache_path

    p = url_cache_path(url)
    entry = read_cache(p)
    if not entry:
        raise FileNotFoundError(f"{url} not cached; run `pipeline.retrieve url {url}`")
    return SourceText("url", url, html_to_text(p.read_bytes()), entry.path, entry.sha256)
