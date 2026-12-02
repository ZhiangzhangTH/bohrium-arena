"""Column detection and reading-order reconstruction at the line level.

Frame-based producers (InDesign, Word, many journal templates) emit text line
by line across both columns, so library "blocks" can already contain lines from
two columns in storage order.  This module therefore ignores the producer's
block grouping: it takes the line boxes, finds the gutter, cuts the page into
bands at full-width lines, reads each band column by column, and only then
rebuilds paragraphs from vertical spacing and alignment.
"""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass

from .extract import Block, Line


@dataclass
class ColumnLayout:
    n_cols: int
    gutters: list[float]
    x_min: float
    x_max: float
    method: str

    def column_of(self, x0: float, x1: float) -> int:
        if self.n_cols == 1:
            return 0
        c = 0
        for g in self.gutters:
            if (x0 + x1) / 2 > g:
                c += 1
        return min(c, self.n_cols - 1)


def _runs(cover: list[int], x_min: float, step: float) -> list[tuple[float, float]]:
    runs, i, n = [], 0, len(cover)
    while i < n:
        if cover[i] == 0:
            j = i
            while j < n and cover[j] == 0:
                j += 1
            runs.append((x_min + i * step, x_min + j * step))
            i = j
        else:
            i += 1
    return runs


def _vertical_gap_ratio(narrow: list[Line], x: float, body_top: float, body_bottom: float) -> float:
    """Largest vertical stretch with no line crossing x, relative to body height."""
    intervals = sorted(
        (l.bbox[1], l.bbox[3]) for l in narrow if l.bbox[0] < x - 1 and l.bbox[2] > x + 1
    )
    merged: list[list[float]] = []
    for y0, y1 in intervals:
        if merged and y0 <= merged[-1][1] + 2:
            merged[-1][1] = max(merged[-1][1], y1)
        else:
            merged.append([y0, y1])
    height = max(body_bottom - body_top, 1.0)
    best = (merged[0][0] - body_top) if merged else height
    for (_, y1), (y0, _) in zip(merged, merged[1:]):
        best = max(best, y0 - y1)
    if merged:
        best = max(best, body_bottom - merged[-1][1])
    return best / height


def detect_layout(lines: list[Line], page_w: float) -> ColumnLayout:
    lines = [l for l in lines if l.text.strip() and l.bbox[2] - l.bbox[0] > 2]
    if not lines:
        return ColumnLayout(1, [], 0, page_w, "empty")
    x_min = min(l.bbox[0] for l in lines)
    x_max = max(l.bbox[2] for l in lines)
    body_w = max(x_max - x_min, 1.0)
    body_top = min(l.bbox[1] for l in lines)
    body_bottom = max(l.bbox[3] for l in lines)
    narrow = [l for l in lines if (l.bbox[2] - l.bbox[0]) < body_w * 0.62]
    if len(narrow) < 4:
        return ColumnLayout(1, [], x_min, x_max, "few_lines")

    def acceptable(gutter: float) -> bool:
        left = sum(1 for l in narrow if l.bbox[2] <= gutter + 1)
        right = sum(1 for l in narrow if l.bbox[0] >= gutter - 1)
        if left < 2 or right < 2:
            return False
        # journal gutters sit near the optical centre of the page; an off-centre
        # split is almost always an artifact of ragged table cells or OCR
        if abs(gutter - page_w / 2) > page_w * 0.12:
            return False
        cross_h = sum(
            (l.bbox[3] - l.bbox[1]) for l in narrow if l.bbox[0] < gutter - 1 and l.bbox[2] > gutter + 1
        )
        total_h = sum((l.bbox[3] - l.bbox[1]) for l in narrow) or 1.0
        # most text must sit on one side of the candidate line; table cells and
        # captions otherwise look like a gutter
        if cross_h / total_h > 0.45:
            return False
        # and the free strip must run vertically past a fair part of the body
        return _vertical_gap_ratio(narrow, gutter, body_top, body_bottom) >= 0.20

    step = 1.0
    bins = int(body_w / step) + 1
    cover = [0] * bins
    for l in narrow:
        i0 = max(0, int((l.bbox[0] - x_min) / step))
        i1 = min(bins - 1, int((l.bbox[2] - x_min) / step))
        for i in range(i0, i1 + 1):
            cover[i] += 1
    runs = [r for r in _runs(cover, x_min, step) if r[1] - r[0] >= 5]
    lo, hi = x_min + body_w * 0.22, x_min + body_w * 0.78
    inner = [r for r in runs if r[0] > lo and r[1] < hi + body_w * 0.1]
    if inner:
        inner.sort(key=lambda r: r[1] - r[0], reverse=True)
        for run in inner:
            gutter = sum(run) / 2
            if acceptable(gutter):
                return ColumnLayout(2, [gutter], x_min, x_max, "whitespace_histogram")

    # fallback A: the least-covered vertical band (tolerates a few stray lines
    # such as a centred affiliation that reaches across the gutter)
    lo_i = max(0, int(body_w * 0.30))
    hi_i = min(bins - 1, int(body_w * 0.70))
    if hi_i > lo_i:
        best_i = min(range(lo_i, hi_i + 1), key=lambda i: (cover[i], abs(i - bins / 2)))
        if cover[best_i] <= max(1, int(0.12 * len(narrow))):
            j0 = best_i
            while j0 > lo_i and cover[j0 - 1] == cover[best_i]:
                j0 -= 1
            j1 = best_i
            while j1 < hi_i and cover[j1 + 1] == cover[best_i]:
                j1 += 1
            gutter = x_min + (j0 + j1) / 2 * step
            if acceptable(gutter):
                return ColumnLayout(2, [gutter], x_min, x_max, "min_coverage_band")

    # fallback B: cluster left edges (columns that touch the gutter)
    xs = sorted(l.bbox[0] for l in narrow)
    gaps = sorted(((xs[i + 1] - xs[i], i) for i in range(len(xs) - 1)), reverse=True)
    for gap, i in gaps[:1]:
        if gap < body_w * 0.18:
            continue
        split = (xs[i] + xs[i + 1]) / 2
        if (
            sum(1 for x in xs if x < split) >= 3
            and sum(1 for x in xs if x >= split) >= 3
            and split - x_min > body_w * 0.2
            and x_max - split > body_w * 0.2
            and acceptable(split)
        ):
            return ColumnLayout(2, [split], x_min, x_max, "left_edge_clustering")
    return ColumnLayout(1, [], x_min, x_max, "single")


def _spanning(line: Line, layout: ColumnLayout, page_h: float) -> bool:
    if layout.n_cols == 1:
        return False
    body_w = layout.x_max - layout.x_min
    w = line.bbox[2] - line.bbox[0]
    if w >= body_w * 0.58:
        return True
    # front matter (title, authors, affiliation) is centred on the page and is
    # visually full width even when the string is short
    cx = (line.bbox[0] + line.bbox[2]) / 2
    body_cx = (layout.x_min + layout.x_max) / 2
    if abs(cx - body_cx) < 5 and w < body_w * 0.75 and line.bbox[1] < page_h * 0.4:
        return True
    crosses = any(line.bbox[0] < g - 2 and line.bbox[2] > g + 2 for g in layout.gutters)
    return crosses and w > body_w / layout.n_cols * 1.15


def _pitch(lines: list[Line]) -> float:
    vals = []
    for a, b in zip(lines, lines[1:]):
        d = b.bbox[1] - a.bbox[1]
        if 0 < d < 40:
            vals.append(d)
    return statistics.median(vals) if vals else 12.0


def _new_block(lines: list[Line], page: int, column: int, n_cols: int) -> Block:
    lines = sorted(lines, key=lambda l: (l.bbox[1], l.bbox[0]))
    bbox = (
        min(l.bbox[0] for l in lines),
        min(l.bbox[1] for l in lines),
        max(l.bbox[2] for l in lines),
        max(l.bbox[3] for l in lines),
    )
    return Block(page=page, index=0, bbox=bbox, lines=lines, column=column, column_count=n_cols)


def _break_before(prev: Line, cur: Line, gap_thr: float, col_left: float) -> bool:
    gap = cur.bbox[1] - prev.bbox[3]
    if gap > gap_thr:
        return True
    if abs(cur.size - prev.size) > 1.2:
        return True
    txt = cur.text.strip()
    # a short bold line starts a heading (or a bold run-in label)
    if cur.bold != prev.bold and (len(txt) < 70 or gap > 0.3 * cur.size):
        return True
    # numbered list / reference entries start a new unit even when tight
    if re.match(r"^(\[\d{1,3}\]|\d{1,3}[.)]\s|[IVX]{1,5}\.\s)", txt) and abs(cur.bbox[0] - col_left) < 6:
        return True
    # hanging-indent continuation lines are indented; returning to the left edge
    # after an indented line means a new entry
    if abs(cur.bbox[0] - col_left) < 3 and prev.bbox[0] - col_left > 6:
        return True
    return False


def build_ordered_blocks(
    lines: list[Line],
    layout: ColumnLayout,
    page: int,
    page_h: float = 792.0,
    span_bands: list[tuple[float, float]] | None = None,
) -> list[Block]:
    """Band the page, read columns, and rebuild paragraphs from line geometry."""
    if not lines:
        return []
    lines = [l for l in lines if l.text.strip()]
    lines.sort(key=lambda l: (l.bbox[1], l.bbox[0]))

    def in_band(l: Line) -> bool:
        if not span_bands:
            return False
        cy = (l.bbox[1] + l.bbox[3]) / 2
        return any(y0 <= cy <= y1 for y0, y1 in span_bands)

    body_lines = [l for l in lines if not in_band(l)]
    gaps = [
        b.bbox[1] - a.bbox[3]
        for a, b in zip(body_lines, body_lines[1:])
        if 0 <= b.bbox[1] - a.bbox[3] < 30 and a.bbox[0] < b.bbox[0] + 50
    ]
    gaps.sort()
    g_intra = gaps[len(gaps) // 4] if gaps else 0.7
    sized = sorted(l.size for l in body_lines) or [10.0]
    med_size = sized[len(sized) // 2]
    gap_thr = max(g_intra + 0.28 * med_size, 2.6)

    col_left = {c: layout.x_min for c in range(layout.n_cols)}
    if layout.n_cols > 1:
        for c in range(layout.n_cols):
            members = [
                l.bbox[0]
                for l in body_lines
                if not _spanning(l, layout, page_h) and layout.column_of(l.bbox[0], l.bbox[2]) == c
            ]
            if members:
                col_left[c] = statistics.mode([round(m, 0) for m in members])

    def split_paragraphs(group: list[Line], col: int) -> list[Block]:
        group = sorted(group, key=lambda l: (l.bbox[1], l.bbox[0]))
        blocks, para = [], []
        left = col_left.get(col, group[0].bbox[0])
        for l in group:
            if para and _break_before(para[-1], l, gap_thr, left):
                blocks.append(_new_block(para, page, col, layout.n_cols))
                para = []
            para.append(l)
        if para:
            blocks.append(_new_block(para, page, col, layout.n_cols))
        return blocks

    regions: list[tuple[str, list[Line]]] = []
    cur_col: list[Line] = []

    def flush_col() -> None:
        if cur_col:
            regions.append(("col", list(cur_col)))
            cur_col.clear()

    for l in lines:
        if _spanning(l, layout, page_h) or in_band(l):
            flush_col()
            if (
                regions
                and regions[-1][0] == "span"
                and l.bbox[1] - regions[-1][1][-1].bbox[3] < gap_thr
            ):
                regions[-1][1].append(l)
            else:
                regions.append(("span", [l]))
        elif (
            regions
            and regions[-1][0] == "span"
            and not cur_col
            and l.bbox[1] - regions[-1][1][-1].bbox[3] < gap_thr
            and abs(l.size - regions[-1][1][-1].size) < 0.6
            and abs(l.bbox[0] - regions[-1][1][-1].bbox[0]) < 40
        ):
            # a short final line of a full-width paragraph (e.g. "pipelines.")
            regions[-1][1].append(l)
        else:
            cur_col.append(l)
    flush_col()

    ordered: list[Block] = []
    for kind, group in regions:
        if kind == "span":
            ordered.extend(split_paragraphs(group, -1))
            continue
        cols: dict[int, list[Line]] = {}
        for l in group:
            cols.setdefault(layout.column_of(l.bbox[0], l.bbox[2]), []).append(l)
        for c in sorted(cols):
            ordered.extend(split_paragraphs(cols[c], c))
    return ordered


def median_line_pitch(blocks: list[Block]) -> float:
    pitches = []
    for b in blocks:
        for a, c in zip(b.lines, b.lines[1:]):
            d = c.bbox[1] - a.bbox[1]
            if 0 < d < 40:
                pitches.append(d)
    return statistics.median(pitches) if pitches else 12.0
