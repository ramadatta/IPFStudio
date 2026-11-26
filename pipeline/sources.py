"""Named sources whose primary copy has to be chosen deliberately.

BEACON-IPF release (2025-06-27): the primary source is Pliant's own IR page, captured
manually from a browser (the site blocks automated clients). Newswire reprints are
corroboration only. Until the manual capture exists, the BioSpace reprint stands in
and `pending_manual_capture` is True, so builds can say so.

Register the capture with:
    uv run python -m pipeline.retrieve register-manual <saved.html> \\
        --url <the IR page URL> --captured-on YYYY-MM-DD --label pliant-beacon-ipf-2025-06-27
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pipeline.retrieve import find_manual, read_cache, url_cache_path

BEACON_LABEL = "pliant-beacon-ipf-2025-06-27"
BEACON_PUBLISHED_ON = "2025-06-27"
PLIANT = "Pliant Therapeutics, Inc."
BEACON_COPIES = [
    ("https://www.biospace.com/press-releases/pliant-therapeutics-provides-update-on-beacon-ipf",
     "GLOBE NEWSWIRE reprint hosted by BioSpace"),
    ("https://natlawreview.com/press-releases/pliant-therapeutics-provides-update-beacon-ipf",
     "GLOBE NEWSWIRE reprint hosted by National Law Review"),
]


@dataclass
class ChosenSource:
    url: str
    publisher: str
    capture_method: str
    captured_on: str | None
    copies: list[dict] = field(default_factory=list)   # SourceCopy dicts
    pending_manual_capture: bool = False


def _copy(url: str, publisher: str) -> dict | None:
    e = read_cache(url_cache_path(url))
    if not e:
        return None
    return {"url": url, "publisher": publisher, "raw_cache_path": e.path, "content_sha256": e.sha256,
            "capture_method": e.capture_method, "captured_on": e.captured_on}


def beacon() -> ChosenSource:
    manual = find_manual(BEACON_LABEL)
    copies = [c for u, p in BEACON_COPIES if (c := _copy(u, p))]
    if manual:
        return ChosenSource(url=manual.url, publisher=PLIANT, capture_method="manual",
                            captured_on=manual.captured_on, copies=copies)
    primary, rest = copies[0], copies[1:]
    return ChosenSource(url=primary["url"], publisher=f"{PLIANT} ({primary['publisher']})",
                        capture_method=primary["capture_method"], captured_on=None,
                        copies=rest, pending_manual_capture=True)
