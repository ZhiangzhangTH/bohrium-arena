"""Scanned-page detection and OCR fallback.

Engines are probed in order: RapidOCR (offline, bundled models) then the
`tesseract` CLI.  When neither is usable the page is reported as
`text_layer_missing` and no text is invented.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass

import pymupdf

from .extract import Block, Line, Span

_ENGINE = None
_ENGINE_CHECKED = False


@dataclass
class OCRResult:
    blocks: list[Block]
    confidence: float
    engine: str
    page: int


def page_text_chars(page: pymupdf.Page) -> int:
    return len(page.get_text("text").strip())


def image_coverage(page: pymupdf.Page) -> float:
    area = abs(page.rect)
    if area <= 0:
        return 0.0
    covered = 0.0
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) & page.rect
        covered += max(0.0, r.get_area())
    return min(1.0, covered / area)


def is_scanned(page: pymupdf.Page, char_threshold: int = 40) -> bool:
    return page_text_chars(page) < char_threshold and image_coverage(page) > 0.35


def _get_engine() -> str | None:
    global _ENGINE, _ENGINE_CHECKED
    if _ENGINE_CHECKED:
        return _ENGINE
    _ENGINE_CHECKED = True
    try:
        import rapidocr_onnxruntime  # noqa: F401

        _ENGINE = "rapidocr"
        return _ENGINE
    except Exception:
        pass
    if shutil.which("tesseract"):
        _ENGINE = "tesseract"
        return _ENGINE
    _ENGINE = None
    return None


def ocr_page(page: pymupdf.Page, dpi: int = 200) -> OCRResult | None:
    engine = _get_engine()
    if engine is None:
        return None
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    fd, img_path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        pix.save(img_path)
        lines = _run_engine(engine, img_path)
    finally:
        try:
            os.unlink(img_path)
        except OSError:
            pass  # a locked temp file must not fail the parse

    # pixel -> PDF point conversion
    sx = page.rect.width / pix.width
    sy = page.rect.height / pix.height
    blocks = _lines_to_blocks(lines, sx, sy, page.number + 1)
    conf = sum(s for _, _, s in lines) / len(lines) if lines else 0.0
    return OCRResult(blocks=blocks, confidence=conf, engine=engine, page=page.number + 1)


def _run_engine(engine: str, img_path: str) -> list[tuple[list[float], str, float]]:
    lines: list[tuple[list[float], str, float]] = []
    if engine == "rapidocr":
        from rapidocr_onnxruntime import RapidOCR

        result, _ = RapidOCR()(img_path)
        for box, txt, score in result or []:
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            lines.append(([min(xs), min(ys), max(xs), max(ys)], txt, float(score)))
    else:
        import csv
        import io

        out = subprocess.run(
            ["tesseract", img_path, "stdout", "--psm", "3", "tsv"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        for row in csv.DictReader(io.StringIO(out.stdout), delimiter="\t"):
            if row.get("text", "").strip():
                x, y = float(row["left"]), float(row["top"])
                w, h = float(row["width"]), float(row["height"])
                lines.append(([x, y, x + w, y + h], row["text"], float(row.get("conf", 0)) / 100))
    return lines


def _lines_to_blocks(lines, sx: float, sy: float, pageno: int) -> list[Block]:
    if not lines:
        return []
    items = []
    for bbox, txt, score in lines:
        items.append(
            (
                (bbox[0] * sx, bbox[1] * sy, bbox[2] * sx, bbox[3] * sy),
                txt.strip(),
                score,
            )
        )
    items.sort(key=lambda it: (it[0][1], it[0][0]))
    heights = [it[0][3] - it[0][1] for it in items]
    heights.sort()
    med_h = heights[len(heights) // 2] if heights else 12.0

    groups: list[list] = []
    for it in items:
        if groups:
            g = groups[-1]
            gb = g[-1][0]
            gap = it[0][1] - gb[3]
            x_overlap = min(gb[2], it[0][2]) - max(gb[0], it[0][0])
            if gap < med_h * 0.9 and x_overlap > 0.3 * min(gb[2] - gb[0], it[0][2] - it[0][0]):
                g.append(it)
                continue
        groups.append([it])

    blocks: list[Block] = []
    for i, g in enumerate(groups):
        spans, ls = [], []
        for bbox, txt, score in g:
            sp = Span(text=txt, font="ocr", size=med_h * 0.75, flags=0, bbox=bbox, origin_y=bbox[3])
            spans.append(sp)
            ls.append(Line(spans=[sp], bbox=bbox, text=txt, size=med_h * 0.75, baseline=bbox[3]))
        bbox = (
            min(l.bbox[0] for l in ls),
            min(l.bbox[1] for l in ls),
            max(l.bbox[2] for l in ls),
            max(l.bbox[3] for l in ls),
        )
        blocks.append(Block(page=pageno, index=i, bbox=bbox, lines=ls, flags=["ocr"]))
    return blocks
