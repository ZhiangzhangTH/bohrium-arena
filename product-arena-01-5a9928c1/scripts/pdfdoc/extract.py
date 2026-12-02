"""Page and block extraction with geometry retained for every unit of text."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import pymupdf

from .symbols import FidelityReport, clean_text, remap_symbol_font

PAGE_NUMBER_RE = re.compile(
    r"^\s*(?:page\s*)?(?:\d{1,4}|[ivxlc]{1,7})(?:\s*(?:/|of)\s*\d{1,4})?\s*$", re.I
)


@dataclass
class Span:
    text: str
    font: str
    size: float
    flags: int
    bbox: tuple[float, float, float, float]
    origin_y: float
    color: int = 0

    @property
    def bold(self) -> bool:
        return bool(self.flags & 16) or "bold" in self.font.lower() or "black" in self.font.lower()

    @property
    def italic(self) -> bool:
        return bool(self.flags & 2) or "italic" in self.font.lower()


@dataclass
class Line:
    spans: list[Span]
    bbox: tuple[float, float, float, float]
    text: str
    size: float
    baseline: float
    markup: str = ""  # text with ^{} / _{} reconstructed

    @property
    def bold(self) -> bool:
        return any(s.bold for s in self.spans)


@dataclass
class Block:
    page: int
    index: int
    bbox: tuple[float, float, float, float]
    lines: list[Line]
    kind: str = "body"          # body|heading|caption|footnote|equation|reference|abstract
    role: str = "text"
    column: int = -1
    column_count: int = 1
    section: str = ""
    zone: str = "body"
    merged: bool = False
    flags: list[str] = field(default_factory=list)
    block_id: str = ""
    markup: str = ""

    @property
    def text(self) -> str:
        from .symbols import join_lines

        return join_lines([l.text for l in self.lines])[0].strip()

    @property
    def raw(self) -> str:
        return "\n".join(l.text for l in self.lines).strip()

    @property
    def x0(self) -> float:
        return self.bbox[0]

    @property
    def y0(self) -> float:
        return self.bbox[1]

    @property
    def x1(self) -> float:
        return self.bbox[2]

    @property
    def y1(self) -> float:
        return self.bbox[3]

    @property
    def width(self) -> float:
        return self.bbox[2] - self.bbox[0]

    @property
    def height(self) -> float:
        return self.bbox[3] - self.bbox[1]

    @property
    def size(self) -> float:
        if not self.lines:
            return 0.0
        return max(l.size for l in self.lines)

    @property
    def bold(self) -> bool:
        return bool(self.lines) and sum(l.bold for l in self.lines) >= len(self.lines) / 2

    @property
    def n_chars(self) -> int:
        return sum(len(l.text) for l in self.lines)


def _line_markup(line: Line) -> str:
    """Rebuild superscripts/subscripts from per-span size and baseline shift."""
    if len(line.spans) < 2:
        return line.text
    dominant = max(line.spans, key=lambda s: (s.size * len(s.text), s.size))
    base_size = dominant.size
    parts: list[str] = []
    for sp in line.spans:
        txt = sp.text
        if not txt:
            continue
        shift = sp.origin_y - line.baseline
        if sp.size < base_size * 0.82 and abs(shift) > base_size * 0.12 and txt.strip():
            if shift < 0:
                parts.append("^{" + txt + "}")
            else:
                parts.append("_{" + txt + "}")
        else:
            parts.append(txt)
    return "".join(parts)


def extract_page(page: pymupdf.Page, pageno: int, report: FidelityReport) -> list[Block]:
    """Return text blocks with span geometry; images are returned as role='image'."""
    d = page.get_text("dict", sort=False)
    blocks: list[Block] = []
    idx = 0
    for raw_block in d.get("blocks", []):
        bbox = tuple(round(v, 2) for v in raw_block["bbox"])
        if raw_block.get("type") == 1:
            blocks.append(Block(page=pageno, index=idx, bbox=bbox, lines=[], role="image"))
            idx += 1
            continue
        lines: list[Line] = []
        for raw_line in raw_block.get("lines", []):
            spans: list[Span] = []
            for s in raw_line.get("spans", []):
                txt = clean_text(s.get("text", ""), report)
                txt = remap_symbol_font(txt, s.get("font", ""), report)
                if not txt:
                    continue
                spans.append(
                    Span(
                        text=txt,
                        font=s.get("font", ""),
                        size=float(s.get("size", 0)),
                        flags=int(s.get("flags", 0)),
                        bbox=tuple(round(v, 2) for v in s["bbox"]),
                        origin_y=float(s["origin"][1]),
                        color=int(s.get("color", 0)),
                    )
                )
            if not spans:
                continue
            ltext = "".join(s.text for s in spans).strip()
            if not ltext:
                continue
            lb = tuple(round(v, 2) for v in raw_line["bbox"])
            size = max(s.size for s in spans)
            baseline = max(s.origin_y for s in spans if s.size >= size * 0.9) if spans else lb[3]
            line = Line(
                spans=spans,
                bbox=lb,
                text=ltext,
                size=size,
                baseline=baseline,
            )
            line.markup = _line_markup(line)
            lines.append(line)
        if not lines:
            continue
        blocks.append(Block(page=pageno, index=idx, bbox=bbox, lines=lines))
        idx += 1
    for b in blocks:
        if b.lines:
            b.lines.sort(key=lambda l: (round(l.bbox[1], 1), l.bbox[0]))
            b.bbox = (
                round(min(l.bbox[0] for l in b.lines), 2),
                round(min(l.bbox[1] for l in b.lines), 2),
                round(max(l.bbox[2] for l in b.lines), 2),
                round(max(l.bbox[3] for l in b.lines), 2),
            )
    return blocks


def body_font_size(pages_blocks: list[list[Block]]) -> float:
    """Character-weighted mode of the dominant text size."""
    from collections import Counter

    hist: Counter = Counter()
    for blocks in pages_blocks:
        for b in blocks:
            for l in b.lines:
                for s in l.spans:
                    hist[round(s.size, 1)] += len(s.text)
    if not hist:
        return 10.0
    return hist.most_common(1)[0][0]


def detect_running_heads(
    pages_blocks: list[list[Block]], page_heights: list[float], body_size: float
) -> tuple[set[tuple[int, int]], dict[tuple[int, int], str]]:
    """Flag repeated marginal text (running heads, footers, page numbers).

    A block is marginal when it sits in the top/bottom 9% of the page.  It is
    removed only when the same normalised string recurs on at least two pages
    or is a bare page number, so one-off margin notes are preserved.
    """
    from collections import defaultdict

    seen: dict[str, set[int]] = defaultdict(set)
    candidates: dict[tuple[int, int], tuple[str, str]] = {}
    for blocks, h in zip(pages_blocks, page_heights):
        for b in blocks:
            if not b.lines:
                continue
            if b.y1 <= h * 0.09:
                zone = "header"
            elif b.y0 >= h * 0.91:
                zone = "footer"
            else:
                continue
            txt = " ".join(b.text.split())
            if len(txt) > 160:
                continue
            norm = re.sub(r"\d+", "#", txt.lower())
            seen[norm].add(b.page)
            candidates[(b.page, b.index)] = (norm, zone)
    n_pages = len(pages_blocks)
    drop: set[tuple[int, int]] = set()
    reasons: dict[tuple[int, int], str] = {}
    for key, (norm, zone) in candidates.items():
        txt = norm.strip()
        if PAGE_NUMBER_RE.match(txt.replace("#", "1")):
            drop.add(key)
            reasons[key] = "page_number"
        elif len(seen[norm]) >= max(2, int(0.5 * n_pages)):
            drop.add(key)
            reasons[key] = "repeated_" + zone
    return drop, reasons
