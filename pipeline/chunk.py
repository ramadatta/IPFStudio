"""Section-aware chunking.

Papers run to 100k+ characters, and most open-weight models' context limits are
unknown. Chunks follow the paper's own structure, not character counts:

    abstract | introduction | methods | results | discussion | figure_legends | tables |
    funding_coi | press_release | other

A section larger than the budget (IPF_CHUNK_CHARS, default 20000) splits at its
subsections, then at paragraph boundaries. It never splits mid-paragraph. Each chunk
keeps labelled parts (a figure, a subsection, a paragraph), so a quote can be traced
to e.g. "figure_legends/1#Fig. 1" or "results/2#Effect of dual inhibition".

Text is produced by the same _itertext used for the whole-document text, so a quote
found in a chunk is also found in the full text.
"""

from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from pipeline.retrieve import ROOT, load_paper
from pipeline.text import _itertext, html_to_text, normalise

DEFAULT_BUDGET = 20000

CLAIM_KINDS = {"abstract", "results", "figure_legends", "tables", "press_release"}
ALIAS_ONLY_KINDS = {"introduction", "methods", "discussion", "other"}
PROVENANCE_KINDS = {"funding_coi"}

_SKIP_SEC_TYPES = {"ref-list", "associated-data", "glossary", "supplementary-material"}
_TITLE_RULES = [
    ("funding_coi", r"funding|conflict|competing|disclos|declaration|acknowledg|author.?s?.? contribution"),
    ("methods", r"method|materials|patients|study design|experimental|subjects"),
    ("results", r"result"),
    ("discussion", r"discussion|conclusion"),
    ("introduction", r"introduction|background"),
    ("skip", r"reference|abbreviation|supplementa|data availability|availability of data|footnote|associated data"),
]


@dataclass
class Part:
    label: str
    text: str


@dataclass
class Chunk:
    chunk_id: str
    kind: str
    title: str
    parts: list[Part] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n\n".join(p.text for p in self.parts if p.text.strip())

    def locate(self, quote: str) -> str | None:
        """Return 'chunk_id#part label' for the part containing quote, else None."""
        nq = normalise(quote)
        for p in self.parts:
            if nq and nq in normalise(p.text):
                return f"{self.chunk_id}#{p.label}"
        return self.chunk_id if nq and nq in normalise(self.text) else None


def budget() -> int:
    return int(os.environ.get("IPF_CHUNK_CHARS", DEFAULT_BUDGET))


def classify(sec: ET.Element) -> str:
    st = (sec.get("sec-type") or "").lower()
    if st in _SKIP_SEC_TYPES:
        return "skip"
    if st == "ack":
        return "funding_coi"
    for kind in ("methods", "results", "discussion"):
        if kind in st:
            return kind
    if "intro" in st:
        return "introduction"
    title = (sec.findtext("title") or "").lower()
    for kind, pat in _TITLE_RULES:
        if re.search(pat, title):
            return kind
    return "other"


def _parts_of(el: ET.Element, label: str) -> list[Part]:
    """Paragraph-level parts of a section, labelled by nearest subsection title."""
    parts: list[Part] = []
    title = (el.findtext("title") or "").strip()
    direct = []
    for child in el:
        tag = child.tag.split("}")[-1]
        if tag == "sec":
            if direct:
                parts.append(Part(title or label, "\n".join(direct)))
                direct = []
            parts.extend(_parts_of(child, (child.findtext("title") or label).strip()))
        elif tag in ("fig", "table-wrap"):
            continue  # captured separately
        elif tag != "title":
            t = _itertext(child).strip()
            if t:
                direct.append(t)
    if direct:
        parts.append(Part(title or label, "\n".join(direct)))
    return parts


def _pack(kind: str, title: str, parts: list[Part], limit: int) -> list[Chunk]:
    """Group parts into chunks under the budget; an oversized part is split at paragraphs."""
    flat: list[Part] = []
    for p in parts:
        if len(p.text) <= limit:
            flat.append(p)
            continue
        buf = ""
        for para in p.text.split("\n"):
            if buf and len(buf) + len(para) > limit:
                flat.append(Part(p.label, buf.strip()))
                buf = ""
            buf += para + "\n"
        if buf.strip():
            flat.append(Part(p.label, buf.strip()))
    chunks, cur, size = [], [], 0
    for p in flat:
        if cur and size + len(p.text) > limit:
            chunks.append(cur)
            cur, size = [], 0
        cur.append(p)
        size += len(p.text)
    if cur:
        chunks.append(cur)
    return [Chunk(f"{kind}/{i + 1}", kind, title, c) for i, c in enumerate(chunks)]


def chunk_jats(xml_bytes: bytes, limit: int | None = None) -> list[Chunk]:
    limit = limit or budget()
    root = ET.fromstring(xml_bytes)
    by_kind: dict[str, list[Part]] = {}

    def add(kind, parts):
        by_kind.setdefault(kind, []).extend(p for p in parts if p.text.strip())

    meta = root.find("front/article-meta")
    if meta is not None:
        for ab in meta.findall("abstract"):
            add("abstract", _parts_of(ab, "Abstract") or [Part("Abstract", _itertext(ab).strip())])
        for fg in meta.findall("funding-group"):
            add("funding_coi", [Part("Funding", _itertext(fg).strip())])
        for an in meta.findall("author-notes"):
            add("funding_coi", [Part("Author notes", _itertext(an).strip())])

    body = root.find("body")
    if body is not None:
        loose = [_itertext(c).strip() for c in body if c.tag.split("}")[-1] not in ("sec", "fig", "table-wrap")]
        if any(loose):
            add("introduction", [Part("Introduction", "\n".join(t for t in loose if t))])
        for sec in body.findall("sec"):
            kind = classify(sec)
            if kind != "skip":
                add(kind, _parts_of(sec, (sec.findtext("title") or kind).strip()))

    back = root.find("back")
    if back is not None:
        for child in back:
            tag = child.tag.split("}")[-1]
            if tag in ("ack", "fn-group"):
                add("funding_coi", [Part(tag, _itertext(child).strip())])
            elif tag == "sec" and classify(child) == "funding_coi":
                add("funding_coi", _parts_of(child, (child.findtext("title") or "").strip()))

    for fig in root.iter("fig"):
        label = (fig.findtext("label") or fig.get("id") or "Figure").strip()
        add("figure_legends", [Part(label, _itertext(fig).strip())])
    for tw in root.iter("table-wrap"):
        label = (tw.findtext("label") or tw.get("id") or "Table").strip()
        add("tables", [Part(label, _itertext(tw).strip())])

    order = ["abstract", "introduction", "methods", "results", "figure_legends", "tables", "discussion",
             "other", "funding_coi"]
    out: list[Chunk] = []
    for kind in order:
        if kind in by_kind:
            out.extend(_pack(kind, kind.replace("_", " "), by_kind[kind], limit))
    return out


def chunk_plain(text: str, kind: str, limit: int | None = None) -> list[Chunk]:
    limit = limit or budget()
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return _pack(kind, kind, [Part(f"para {i + 1}", p) for i, p in enumerate(paras)], limit)


def chunk_paper(pmid: str, limit: int | None = None) -> list[Chunk]:
    rec = load_paper(pmid)
    if rec.fulltext:
        return chunk_jats((ROOT / rec.fulltext.path).read_bytes(), limit)
    r = json.loads((ROOT / rec.metadata.path).read_text())["resultList"]["result"][0]
    abstract = html_to_text((r.get("abstractText") or "").encode())
    return [Chunk("abstract/1", "abstract", "abstract", [Part("Abstract", f"{r.get('title', '')}\n\n{abstract}")])]


def chunk_text_source(text: str, limit: int | None = None) -> list[Chunk]:
    return chunk_plain(text, "press_release", limit)


def rank_chunks(chunks: list[Chunk], query: str) -> list[Chunk]:
    """Lexical overlap ranking, used by the verifier to pick chunks from the CLAIM CARD
    alone, never from where the extractor found the quote."""
    q = set(re.findall(r"[a-z0-9][a-z0-9\-βα]+", normalise(query)))
    q -= {"the", "and", "with", "in", "of", "a", "to", "is", "by", "for", "on", "not", "does"}

    def score(c: Chunk) -> float:
        words = re.findall(r"[a-z0-9][a-z0-9\-βα]+", normalise(c.text))
        if not words:
            return 0.0
        hits = sum(1 for w in words if w in q)
        return hits / (len(words) ** 0.5)

    return sorted(chunks, key=lambda c: (-score(c), c.chunk_id))
