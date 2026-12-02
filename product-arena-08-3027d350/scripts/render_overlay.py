#!/usr/bin/env python3
"""Render layout QA images: detected gutters, block boxes and reading order.

Usage: python render_overlay.py --pdf paper.pdf --document out/document.json --out out/overlay
"""
from __future__ import annotations

import json
import sys

sys.dont_write_bytecode = True  # keep the skill directory free of __pycache__ (sandbox rejects non-text files)
from pathlib import Path

import pymupdf

COLORS = {
    "paragraph": (0.10, 0.45, 0.85),
    "heading": (0.85, 0.20, 0.20),
    "caption": (0.95, 0.55, 0.10),
    "table": (0.15, 0.65, 0.35),
    "equation": (0.55, 0.25, 0.75),
    "footnote": (0.45, 0.45, 0.45),
    "reference": (0.20, 0.60, 0.60),
    "title": (0.75, 0.10, 0.55),
}


def render(pdf_path: str, document: dict, out_dir: str, dpi: int = 110) -> list[str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(pdf_path)
    by_page: dict[int, list[dict]] = {}
    for b in document.get("blocks", []):
        by_page.setdefault(b["page"], []).append(b)
    tables_by_page: dict[int, list[dict]] = {}
    for t in document.get("tables", []):
        tables_by_page.setdefault(t["page"], []).append(t)

    written = []
    for pno, blocks in by_page.items():
        page = doc[pno - 1]
        for b in blocks:
            kind = b.get("type", "body")
            if kind in ("body", "abstract"):
                color = COLORS["paragraph"]
            elif kind == "title":
                color = COLORS["title"]
            else:
                color = COLORS.get(kind, (0.5, 0.5, 0.5))
            r = pymupdf.Rect(b["bbox"])
            page.draw_rect(r, color=color, width=0.7)
            idx = b["id"].split("-")[-1]
            page.insert_text((r.x0 + 1, max(r.y0 + 6, 8)), idx, fontsize=5.5, color=color)
        for t in tables_by_page.get(pno, []):
            page.draw_rect(pymupdf.Rect(t["bbox"]), color=COLORS["table"], width=1.2, dashes="[2 2] 0")
        pix = page.get_pixmap(dpi=dpi)
        target = out / f"page{pno:02d}.png"
        pix.save(str(target))
        written.append(str(target))
    return written


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--document", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    d = json.loads(Path(args.document).read_text(encoding="utf-8"))
    files = render(args.pdf, d, args.out)
    print("\n".join(files))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
