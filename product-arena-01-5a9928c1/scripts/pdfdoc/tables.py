"""Table detection and grid reconstruction with merged-cell spans.

PyMuPDF supplies cell rectangles for detected tables.  This module rebuilds the
logical grid from those rectangles so that rowspan/colspan and multi-level
headers survive as structure instead of collapsing into blank cells.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from statistics import median

import pymupdf

from .symbols import clean_text


@dataclass
class Cell:
    r: int
    c: int
    rowspan: int
    colspan: int
    text: str
    bbox: list[float]
    header: bool = False


@dataclass
class ExtractedTable:
    page: int
    bbox: list[float]
    cells: list[Cell]
    n_rows: int
    n_cols: int
    caption: str = ""
    caption_bbox: list[float] | None = None
    source: str = "lines"
    continued_from: str | None = None
    continued_to: str | None = None
    id: str = ""

    def matrix(self) -> list[list[str]]:
        grid = [["" for _ in range(self.n_cols)] for _ in range(self.n_rows)]
        for c in self.cells:
            if c.r < self.n_rows and c.c < self.n_cols:
                grid[c.r][c.c] = c.text
        return grid

    def html(self) -> str:
        rows: dict[int, list[Cell]] = {}
        for c in self.cells:
            rows.setdefault(c.r, []).append(c)
        out = ["<table>"]
        for r in range(self.n_rows):
            out.append("<tr>")
            for c in sorted(rows.get(r, []), key=lambda x: x.c):
                tag = "th" if c.header else "td"
                attrs = ""
                if c.rowspan > 1:
                    attrs += f' rowspan="{c.rowspan}"'
                if c.colspan > 1:
                    attrs += f' colspan="{c.colspan}"'
                txt = (c.text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                out.append(f"<{tag}{attrs}>{txt}</{tag}>")
            out.append("</tr>")
        out.append("</table>")
        return "\n".join(out)

    def markdown(self) -> str:
        """GFM table; span regions are left blank in covered slots."""
        grid = self.matrix()
        covered = set()
        for c in self.cells:
            for dr in range(c.rowspan):
                for dc in range(c.colspan):
                    if dr or dc:
                        covered.add((c.r + dr, c.c + dc))
        esc = lambda s: (s or "").replace("|", "\\|").replace("\n", " ")
        if not grid:
            return ""
        lines = ["| " + " | ".join(esc(x) for x in grid[0]) + " |"]
        lines.append("|" + "|".join(["---"] * self.n_cols) + "|")
        for r, row in enumerate(grid[1:], start=1):
            lines.append("| " + " | ".join("" if (r, i) in covered else esc(x) for i, x in enumerate(row)) + " |")
        return "\n".join(lines)

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "page": self.page,
            "bbox": self.bbox,
            "caption": self.caption,
            "caption_bbox": self.caption_bbox,
            "n_rows": self.n_rows,
            "n_cols": self.n_cols,
            "source": self.source,
            "continued_from": self.continued_from,
            "continued_to": self.continued_to,
            "markdown": self.markdown(),
            "html": self.html(),
            "cells": [
                {
                    "r": c.r, "c": c.c,
                    "rowspan": c.rowspan, "colspan": c.colspan,
                    "text": c.text, "bbox": c.bbox, "header": c.header,
                }
                for c in self.cells
            ],
        }


def _cluster_edges(values: list[float], tol: float = 2.0) -> list[float]:
    values = sorted(values)
    edges: list[float] = []
    for v in values:
        if not edges or v - edges[-1] > tol:
            edges.append(v)
        else:
            edges[-1] = (edges[-1] + v) / 2
    return edges


def _band(edges: list[float], v: float) -> int:
    """Index of the grid band that contains coordinate v."""
    import bisect

    return max(0, bisect.bisect_right(edges, v) - 1)


def _as_rect(c):
    """PyMuPDF versions return cells either as Rect or as (x0, y0, x1, y1) tuples."""
    if c is None:
        return None
    if isinstance(c, pymupdf.Rect):
        return c
    try:
        return pymupdf.Rect(*c)
    except TypeError:
        return pymupdf.Rect(c)


def _text_in_rect(rect, lines) -> str:
    """Cell text from already-extracted lines (much cheaper than get_textbox)."""
    sel = []
    for l in lines:
        cx = (l.bbox[0] + l.bbox[2]) / 2
        cy = (l.bbox[1] + l.bbox[3]) / 2
        if rect.x0 - 1 <= cx <= rect.x1 + 1 and rect.y0 - 1 <= cy <= rect.y1 + 1:
            sel.append(l)
    sel.sort(key=lambda l: (round(l.bbox[1], 1), l.bbox[0]))
    return " ".join(l.text.strip() for l in sel).strip()


def _grid_from_table(page: pymupdf.Page, tab, source: str, lines=None) -> ExtractedTable | None:
    raw_rows = [[_as_rect(r) for r in row.cells] for row in tab.rows]
    rects = [r for row in raw_rows for r in row if r is not None]
    if len(rects) < 4:
        return None
    xs = _cluster_edges([r.x0 for r in rects] + [r.x1 for r in rects])
    ys = _cluster_edges([r.y0 for r in rects] + [r.y1 for r in rects])
    if len(xs) < 3 or len(ys) < 3:
        return None

    cells: list[Cell] = []
    for rect in rects:
        c0 = _band(xs, rect.x0 + 1.5)
        c1 = _band(xs, rect.x1 - 1.5)
        r0 = _band(ys, rect.y0 + 1.5)
        r1 = _band(ys, rect.y1 - 1.5)
        if lines is not None:
            txt = _text_in_rect(rect, lines)
        else:
            txt = page.get_textbox(rect).strip()
        txt = re.sub(r"[ \t]*\n[ \t]*", " ", txt)
        txt = clean_text(txt).strip()
        cells.append(
            Cell(
                r=r0,
                c=c0,
                rowspan=max(1, r1 - r0 + 1),
                colspan=max(1, c1 - c0 + 1),
                text=txt,
                bbox=[round(rect.x0, 1), round(rect.y0, 1), round(rect.x1, 1), round(rect.y1, 1)],
                header=(r0 == 0),
            )
        )
    n_cols = max(c.c + c.colspan for c in cells)
    n_rows = max(c.r + c.rowspan for c in cells)
    if n_rows < 2 or n_cols < 2:
        return None

    # multi-level header: a first row made only of spanning cells implies a
    # second header row underneath
    top = [c for c in cells if c.r == 0]
    if any(c.colspan > 1 for c in top) and sum(c.colspan for c in top) >= n_cols:
        for c in cells:
            if c.r <= 1:
                c.header = True
    return ExtractedTable(
        page=page.number + 1,
        bbox=[round(v, 1) for v in tab.bbox],
        cells=cells,
        n_rows=n_rows,
        n_cols=n_cols,
        source=source,
    )


def _ruling_counts(drawings, page: pymupdf.Page, cap: int = 40) -> tuple[int, int]:
    """Count long horizontal/vertical rules; figures rarely produce a grid."""
    h = v = 0
    for path in drawings:
        for item in path.get("items", []):
            if item[0] == "l":
                p1, p2 = item[1], item[2]
                if abs(p1.y - p2.y) < 1.0 and abs(p1.x - p2.x) > page.rect.width * 0.2:
                    h += 1
                elif abs(p1.x - p2.x) < 1.0 and abs(p1.y - p2.y) > page.rect.height * 0.03:
                    v += 1
            elif item[0] == "re":
                r = item[1]
                if r.width > page.rect.width * 0.2 and r.height < 2:
                    h += 1
                elif r.height > page.rect.height * 0.03 and r.width < 2:
                    v += 1
        if h >= cap and v >= cap:
            break
    return h, v


def extract_tables(
    page: pymupdf.Page, page_text: str | None = None, lines=None
) -> list[ExtractedTable]:
    """Ruled tables first; an alignment-based pass only where a caption suggests one.

    PyMuPDF's table finder runs a layout model, which costs ~0.4 s per call, so
    pages without rulings and without a caption are skipped outright.
    """
    text = page_text if page_text is not None else page.get_text("text")
    has_caption = bool(re.search(r"(?im)^\s*(table|表)\s*(\d{1,3}|[IVX]{1,5})\s*[:.|：]", text))
    try:
        drawings = page.get_drawings()
    except Exception:
        drawings = []
    n_h, n_v = _ruling_counts(drawings, page)
    ruled = n_h >= 3 and n_v >= 3
    if not ruled and not has_caption:
        return []
    # tens of thousands of vector paths mean a complex figure; probing it with
    # the table model costs tens of seconds and almost never finds a table
    if len(drawings) > 8000:
        return []

    found: list[ExtractedTable] = []
    strategies = ["lines_strict"]
    if ruled:
        strategies.append("lines")
    if has_caption:
        strategies.append("text")
    for strategy in strategies:
        try:
            tabs = page.find_tables(strategy=strategy)
        except Exception:
            continue
        for tab in tabs.tables:
            if tab.row_count < 2 or tab.col_count < 2:
                continue
            t = _grid_from_table(page, tab, strategy, lines)
            if t:
                found.append(t)
        if found:
            break
    return _dedupe(found)


def _dedupe(items: list[ExtractedTable]) -> list[ExtractedTable]:
    kept: list[ExtractedTable] = []
    for t in items:
        replaced = False
        for i, k in enumerate(kept):
            ix = max(0.0, min(t.bbox[2], k.bbox[2]) - max(t.bbox[0], k.bbox[0]))
            iy = max(0.0, min(t.bbox[3], k.bbox[3]) - max(t.bbox[1], k.bbox[1]))
            inter = ix * iy
            area = min(
                (t.bbox[2] - t.bbox[0]) * (t.bbox[3] - t.bbox[1]),
                (k.bbox[2] - k.bbox[0]) * (k.bbox[3] - k.bbox[1]),
            )
            if area > 0 and inter / area > 0.6:
                if len(t.cells) > len(k.cells):
                    kept[i] = t
                replaced = True
                break
        if not replaced:
            kept.append(t)
    return kept


def attach_captions(tables: list[ExtractedTable], blocks, max_dist: float = 60.0) -> None:
    """Attach the nearest 'Table N' caption above (preferred) or below."""
    from .structure import CAPTION_RE

    for t in tables:
        best = None
        best_d = 1e9
        for b in blocks:
            if b.page != t.page or not b.lines:
                continue
            txt = b.text.strip()
            m = CAPTION_RE.match(txt)
            if not m or not txt.lower().startswith(("table", "表")):
                continue
            if b.x1 < t.bbox[0] - 5 or b.x0 > t.bbox[2] + 5:
                continue
            if b.y1 <= t.bbox[1] + 2:
                d = t.bbox[1] - b.y1
            elif b.y0 >= t.bbox[3] - 2:
                d = b.y0 - t.bbox[3]
            else:
                d = 0.0
            if d <= max_dist and d < best_d:
                best, best_d = b, d
        if best is not None:
            t.caption = " ".join(best.text.split())
            t.caption_bbox = list(best.bbox)
            best.kind = "caption"
            best.role = "table_caption"
            best.flags.append("linked_table")


def link_continuations(tables: list[ExtractedTable], page_h: float) -> list[dict]:
    """Link a table that resumes on the next page; return logical groupings."""
    ordered = sorted(tables, key=lambda t: (t.page, t.bbox[1]))
    groups: list[dict] = []
    for t in ordered:
        prev = groups[-1]["members"][-1] if groups else None
        if (
            prev is not None
            and t.page == prev.page + 1
            and prev.bbox[3] > page_h * 0.72
            and t.bbox[1] < page_h * 0.35
            and abs(t.n_cols - prev.n_cols) <= 1
        ):
            prev_head = [c.text.strip().lower() for c in prev.cells if c.r == 0]
            t_head = [c.text.strip().lower() for c in t.cells if c.r == 0]
            shared = len(set(prev_head) & set(t_head))
            if shared >= 1 or t.n_cols == prev.n_cols:
                t.continued_from = prev.id
                prev.continued_to = t.id
                groups[-1]["members"].append(t)
                continue
        groups.append({"members": [t]})
    out = []
    for i, g in enumerate(groups, 1):
        members = g["members"]
        combined = []
        header = members[0].matrix()[0]
        combined.append(header)
        for mi, t in enumerate(members):
            mat = t.matrix()
            start = 1
            if mi > 0 and [c.text.strip().lower() for c in t.cells if c.r == 0] == [
                c.text.strip().lower() for c in members[0].cells if c.r == 0
            ]:
                start = 1  # repeated header: drop it
            elif mi > 0:
                start = 0
            combined.extend(mat[start:])
        esc = lambda s: (s or "").replace("|", "\\|")
        md = "| " + " | ".join(esc(x) for x in combined[0]) + " |\n"
        md += "|" + "|".join(["---"] * len(combined[0])) + "|\n"
        for row in combined[1:]:
            md += "| " + " | ".join(esc(x) for x in row) + " |\n"
        out.append(
            {
                "id": f"lt{i}",
                "table_ids": [m.id for m in members],
                "pages": [m.page for m in members],
                "n_rows": len(combined),
                "n_cols": len(combined[0]),
                "caption": members[0].caption,
                "combined_markdown": md.strip(),
            }
        )
    return out
