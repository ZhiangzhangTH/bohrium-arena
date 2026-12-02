"""Structural roles: title, authors, abstract, sections, equations, references."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .extract import Block
from .symbols import has_math, strip_equation_number

NUMBERED_HEADING = re.compile(
    r"^\s*(\d{1,2}(?:\.\d{1,2}){0,3})\.?\s+([A-Z\u4e00-\u9fa5][^\n]{1,90})$"
)
ROMAN_HEADING = re.compile(r"^\s*([IVX]{1,5})\.\s+([A-Z][^\n]{1,90})$")
KNOWN_HEADINGS = {
    "abstract", "introduction", "background", "related work", "method", "methods",
    "methodology", "materials and methods", "results", "results and discussion",
    "discussion", "conclusion", "conclusions", "references", "bibliography",
    "acknowledgements", "acknowledgments", "appendix", "supplementary material",
    "摘要", "引言", "前言", "方法", "结果", "讨论", "结论", "参考文献", "致谢",
}
CAPTION_RE = re.compile(
    r"^\s*(?:Figure|Fig\.?|FIGURE|Table|TABLE|Scheme|Algorithm|图|表)\s*"
    r"([0-9]{1,3}|[IVX]{1,5})\s*[.:：|]?\s*(.*)$"
)
REF_ITEM_RE = re.compile(r"^\s*(?:\[(\d{1,3})\]|(\d{1,3})\.)\s+")
AFFIL_RE = re.compile(
    r"(?i)\b(universit|institut|depart|college|laborator|school|cent(er|re)|academy|hospital|inc\.|ltd|corp|gmbh)"
    r"|大学|学院|研究所|实验室|系\b|@"
)


@dataclass
class Section:
    id: str
    level: int
    number: str
    title: str
    page: int
    bbox: list[float]
    parent: str | None = None
    path: str = ""

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "level": self.level,
            "number": self.number,
            "title": self.title,
            "page": self.page,
            "bbox": self.bbox,
            "parent": self.parent,
            "path": self.path,
        }


def is_caption(text: str) -> bool:
    return bool(CAPTION_RE.match(text.strip())) and len(text.strip().split()) <= 60


def is_heading_candidate(b: Block, body_size: float) -> bool:
    if b.lines and len(b.lines) > 4:
        return False
    txt = b.text.strip()
    if not txt or len(txt) > 110:
        return False
    if has_math(txt) and len(txt) < 60:
        return False
    first = b.lines[0]
    size = first.size
    if size >= body_size * 1.06 and not txt.endswith((".", "。", ",", "，")):
        return True
    if NUMBERED_HEADING.match(txt) and size >= body_size * 0.95 and b.bold:
        return True
    if ROMAN_HEADING.match(txt):
        return True
    low = txt.lower().rstrip(".:")
    if low in KNOWN_HEADINGS and size >= body_size * 1.0:
        return True
    if b.bold and size >= body_size * 0.98 and len(txt) <= 60 and not txt.endswith("."):
        # bold run-in headings are only accepted when nothing follows on the line
        return True
    return False


def heading_parts(txt: str) -> tuple[str, str]:
    txt = " ".join(txt.split())
    m = NUMBERED_HEADING.match(txt)
    if m:
        return m.group(1), m.group(2).strip()
    m = ROMAN_HEADING.match(txt)
    if m:
        return m.group(1), m.group(2).strip()
    return "", txt.strip().rstrip(".:")


def assign_sections(blocks: list[Block], body_size: float) -> list[Section]:
    """Assign heading/section roles in reading order and build the hierarchy."""
    sections: list[Section] = []
    stack: list[Section] = []
    size_levels: dict[float, int] = {}
    prev_end: Block | None = None

    for b in blocks:
        txt = b.text.strip()
        if not txt:
            continue
        if b.role in ("title", "authors", "affiliation"):
            continue
        if b.page == 1 and re.match(r"^(abstract\b|\u6458\u8981)", txt, re.I) and len(txt) > 80:
            b.kind = "abstract"
            b.role = "abstract"
            sec = Section(f"sec{len(sections) + 1}", 1, "", "Abstract", b.page, list(b.bbox))
            sec.path = "Abstract"
            sections.append(sec)
            b.section = sec.path
            continue
        if is_caption(txt):
            b.kind = "caption"
            if not txt.lower().startswith(("table", "表")):
                b.role = "figure_caption"
            else:
                b.role = "table_caption"
        elif b.kind == "body" and is_heading_candidate(b, body_size):
            b.kind = "heading"
            number, title = heading_parts(txt)
            size = round(b.size, 1)
            if number:
                level = number.count(".") + 1
            else:
                if size not in size_levels:
                    size_levels[size] = len(size_levels) + 1
                level = size_levels[size]
            if title.lower().rstrip(".:") in ("abstract", "摘要"):
                level = 1
            sec = Section(
                id=f"sec{len(sections) + 1}",
                level=level,
                number=number,
                title=title,
                page=b.page,
                bbox=list(b.bbox),
            )
            while stack and stack[-1].level >= level:
                stack.pop()
            if stack:
                sec.parent = stack[-1].id
            stack.append(sec)
            sec.path = build_path(sec, sections)
            sections.append(sec)
            b.section = sec.path
            b.role = f"heading_h{min(level, 6)}"
        else:
            if not b.section and sections:
                b.section = sections[-1].path
        prev_end = b
    if not sections and blocks:
        # no headings detected: keep a single implicit section so text is routable
        sec = Section("sec1", 1, "", "Document body", blocks[0].page, list(blocks[0].bbox))
        sec.path = "Document body"
        sections.append(sec)
        for b in blocks:
            b.section = sec.path
    return sections


def build_path(sec: Section, prior: list[Section]) -> str:
    if not sec.number:
        return sec.title
    # Follow the actual parent chain. Collecting every earlier matching number
    # duplicates labels when a section number recurs after a bad heading split.
    by_id = {s.id: s for s in prior}
    chain, current, seen = [], sec, set()
    while current is not None and current.id not in seen:
        seen.add(current.id)
        chain.append(current)
        current = by_id.get(current.parent) if current.parent else None
    return " > ".join(
        (f"{s.number} {s.title}" if s.number else s.title) for s in reversed(chain)
    ).strip()


def mark_equations(blocks: list[Block], body_size: float) -> list[dict]:
    """Flag display equations and return their number/text/geometry."""
    eqs: list[dict] = []
    for b in blocks:
        if b.kind not in ("body",):
            continue
        if b.role == "image" or not b.lines:
            continue
        text = b.text
        math_spans = 0
        total_spans = 0
        for l in b.lines:
            for s in l.spans:
                total_spans += 1
                if has_math(s.text) or any(k in s.font.lower() for k in ("math", "symbol", "cmmi", "cmsy", "stix")):
                    math_spans += 1
        ratio = math_spans / max(total_spans, 1)
        looks_centered = abs((b.x0 + b.x1) / 2 - (b.x0 + b.width / 2)) < 1
        short = b.width < 320 and len(b.lines) <= 3
        compact = re.sub(r"\s+", "", text)
        ascii_math = bool("=" in compact and len(compact) <= 120 and
                          re.fullmatch(r"[A-Za-z0-9_^+*/=().,{}\[\]<>-]+", compact))
        if (ratio >= 0.5 and short) or (short and ("=" in text or "\u2211" in text) and
                                        (has_math(text) or ascii_math)):
            body, num = strip_equation_number(text)
            if num is None and len(b.lines) > 1:
                body2, num2 = strip_equation_number(b.lines[-1].text)
                if num2:
                    body = "\n".join(l.text for l in b.lines[:-1]) + " " + body2
                    num = num2
            b.kind = "equation"
            b.role = "equation"
            eqs.append(
                {
                    "id": f"eq{len(eqs) + 1}",
                    "page": b.page,
                    "bbox": list(b.bbox),
                    "number": num,
                    "text": body.strip(),
                    "markup": "\n".join(l.markup for l in b.lines).strip(),
                    "block": b.index,
                }
            )
    return eqs


def split_references(blocks: list[Block]) -> list[dict]:
    """Extract reference entries after a References/Bibliography heading.

    Two conventions are handled: numbered entries ('[12] ...' / '12. ...') and
    author-year entries, where an entry starts with a capitalised author name
    and continuation lines start in lower case or with a year/pages fragment.
    """
    refs: list[dict] = []
    in_refs = False
    current: dict | None = None
    for b in blocks:
        if b.kind == "heading":
            low = b.text.lower().rstrip(".:")
            in_refs = low in ("references", "bibliography", "参考文献")
            b.role = "heading_references" if in_refs else b.role
            continue
        if not in_refs:
            continue
        # Footnotes are emitted after page body text and can therefore follow
        # the reference list in reading order; they are not reference continuations.
        if b.kind in ("footnote", "caption", "equation", "title", "authors", "affiliation", "abstract"):
            continue
        txt = " ".join(b.text.split())
        if not txt:
            continue
        m = REF_ITEM_RE.match(txt)
        is_new = False
        if m:
            is_new = True
            num = m.group(1) or m.group(2)
            body = REF_ITEM_RE.sub("", txt, count=1).strip()
        elif current is not None and (txt[:1].islower() or re.match(r"^(In |pp\.|vol\.|\d)", txt)):
            body = txt
        elif len(txt) > 25 and re.match(r"^[A-Z\u00c0-\u024f]", txt):
            is_new = True
            num = None
            body = txt
        else:
            body = txt
        if is_new:
            if current:
                refs.append(current)
            current = {
                "id": f"ref{len(refs) + 1}",
                "index": int(num) if num and num.isdigit() else (len(refs) + 1),
                "text": body,
                "page": b.page,
                "bbox": list(b.bbox),
                "numbered": bool(m),
                "evidence": [{"page": b.page, "bbox": list(b.bbox), "source_id": b.block_id}],
            }
            b.kind = "reference"
            b.role = "reference"
        elif current is not None:
            current["text"] += " " + body
            current["evidence"].append({"page": b.page, "bbox": list(b.bbox), "source_id": b.block_id})
            b.kind = "reference"
            b.role = "reference"
    if current:
        refs.append(current)
    return refs


def title_and_authors(blocks: list[Block], page_h: float, body_size: float) -> tuple[dict, list[dict]]:
    """Best-effort title/author block detection on page 1 (marked low confidence)."""
    first = [b for b in blocks if b.page == 1 and b.lines]
    if not first:
        return {}, []
    first.sort(key=lambda b: (b.y0, b.x0))
    top = [b for b in first if b.y0 < page_h * 0.45]
    if not top:
        return {}, []
    max_size = max(b.size for b in top)
    title_blocks = [
        b for b in top
        if b.size >= max_size - 0.8 and b.y0 < page_h * 0.35 and (b.bold or b.size >= body_size * 1.25)
    ]
    if not title_blocks:
        # scanned pages carry no font information: fall back to the topmost
        # wide, short line and mark the result as heuristic
        for b in top:
            if b.y0 < page_h * 0.3 and 12 <= len(b.text) <= 200 and b.width > 250:
                title_blocks = [b]
                break
    title = ""
    if title_blocks:
        title_blocks.sort(key=lambda b: b.y0)
        title = " ".join(b.text.replace("\n", " ") for b in title_blocks).strip()
        for b in title_blocks:
            b.role = "title"
            b.kind = "title"
    authors = []
    if title_blocks:
        y_after = max(b.y1 for b in title_blocks)
        abs_y = min(
            (b.y0 for b in first if b.text.lower().startswith(("abstract", "摘要"))),
            default=page_h * 0.45,
        )
        cand = [b for b in first if y_after < b.y0 < abs_y and b.size < max_size - 1.0]
        cand.sort(key=lambda b: b.y0)
        for b in cand[:12]:
            names = []
            # Split before line joining: otherwise an affiliation on the next
            # visual line becomes part of the final author name and both vanish.
            author_source = b.raw or b.text
            for p in [p.strip() for p in re.split(r"[,\n;]| and ", author_source) if p.strip()]:
                if "@" in p or re.search(r"\d{3,}", p) or AFFIL_RE.search(p):
                    continue
                # a bare place name ("China") is an affiliation tail, not a person
                if not re.fullmatch(r"[\u4e00-\u9fff]{2,4}", p) and len(p.split()) < 2 and "." not in p:
                    continue
                if 2 < len(p) <= 60:
                    names.append(p)
            if names:
                b.role = "authors"
                b.kind = "authors"
                authors.extend({"name": n, "page": b.page, "bbox": list(b.bbox)} for n in names)
            else:
                b.role = "affiliation"
                b.kind = "affiliation"
    return {"title": re.sub(r"\s{2,}", " ", title)}, authors
