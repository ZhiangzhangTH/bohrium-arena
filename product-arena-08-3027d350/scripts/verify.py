#!/usr/bin/env python3
"""Re-check a parsed document against the PDF (the 'can I trace it back?' step).

Checks
  1. every block and table cell is inside its page and re-extracts to the same
     text from the PDF at that bbox;
  2. block ids are unique and pages are in range;
  3. a quoted sentence can be located on the page it is attributed to.

    python verify.py --pdf paper.pdf --document out/document.json
    python verify.py --pdf paper.pdf --quote "exact sentence from the paper"
"""
from __future__ import annotations

import argparse
import json
import re
import sys

sys.dont_write_bytecode = True  # keep the skill directory free of __pycache__ (sandbox rejects non-text files)
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

import pymupdf


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = s.replace("\u00ad", "-").replace("\ufb01", "fi").replace("\ufb02", "fl")
    s = re.sub(r"-\s+", "", s)  # undo end-of-line hyphenation on both sides
    return re.sub(r"\s+", " ", s).strip().lower()


def compare(a: str, b: str) -> float:
    a, b = norm(a), norm(b)
    if not a and not b:
        return 1.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--document")
    ap.add_argument("--quote")
    ap.add_argument("--min-similarity", type=float, default=0.97)
    ap.add_argument("--out", help="optional path for the JSON verification report")
    args = ap.parse_args(argv)

    doc = pymupdf.open(args.pdf)
    problems: list[str] = []

    if args.quote:
        q = norm(args.quote)
        hits = []
        for page in doc:
            txt = norm(page.get_text("text"))
            if q in txt:
                rects = page.search_for(args.quote)
                box = [round(v, 1) for v in rects[0]] if rects else None
                hits.append({"page": page.number + 1, "bbox": box})
        print(json.dumps({"quote": args.quote, "found": bool(hits), "locations": hits}, ensure_ascii=False, indent=1))
        return 0 if hits else 1

    if not args.document:
        print("ERROR: --document or --quote is required", file=sys.stderr)
        return 2

    d = json.loads(Path(args.document).read_text(encoding="utf-8"))
    seen: set[str] = set()
    checked = bad = 0
    eq_checked = eq_bad = 0
    no_text = 0
    sims: list[float] = []
    for b in d.get("blocks", []):
        bid = b.get("id")
        if bid in seen:
            problems.append(f"duplicate block id {bid}")
        seen.add(bid)
        page_no = b.get("page", 0)
        if not 1 <= page_no <= doc.page_count:
            problems.append(f"{bid}: page {page_no} out of range")
            continue
        page = doc[page_no - 1]
        rect = pymupdf.Rect(b["bbox"])
        if not page.rect.contains(rect):
            problems.append(f"{bid}: bbox outside page")
        if not page.get_text("text").strip():
            # image-only page: the block came from OCR and cannot be re-read
            # from a text layer, so similarity is not defined
            no_text += 1
            continue
        got = page.get_textbox(rect)
        if b.get("type") == "equation":
            # formula layout is two-dimensional; compare the multiset of
            # characters, not their linear order
            eq_checked += 1
            if sorted(norm(got).replace(" ", "")) != sorted(norm(b.get("text", "")).replace(" ", "")):
                eq_bad += 1
                if len(problems) < 20:
                    problems.append(f"{bid} p{page_no}: equation glyphs differ")
            continue
        sim = compare(got, b.get("text", ""))
        sims.append(sim)
        checked += 1
        if sim < args.min_similarity:
            bad += 1
            if len(problems) < 20:
                problems.append(f"{bid} p{page_no}: bbox text differs (sim={sim:.2f})")

    cell_checked = cell_bad = 0
    for t in d.get("tables", []):
        page = doc[t["page"] - 1]
        for c in t.get("cells", []):
            got = page.get_textbox(pymupdf.Rect(c["bbox"]))
            cell_checked += 1
            if norm(got) != norm(c["text"]):
                cell_bad += 1
                if len(problems) < 20:
                    problems.append(f"{t['id']} r{c['r']}c{c['c']}: cell text differs")

    head_checked = head_bad = 0
    for h in d.get("running_heads", []):
        page_no = h.get("page", 0)
        if not 1 <= page_no <= doc.page_count:
            head_bad += 1
            problems.append(f"running head page {page_no} out of range")
            continue
        rect = pymupdf.Rect(h["bbox"])
        got = doc[page_no - 1].get_textbox(rect)
        head_checked += 1
        if compare(got, h.get("text", "")) < args.min_similarity:
            head_bad += 1
            problems.append(f"running head p{page_no}: bbox text differs")

    reference_checked = reference_bad = 0
    for ref in d.get("references", []):
        for evidence in ref.get("evidence", []):
            page_no = evidence.get("page", 0)
            if not 1 <= page_no <= doc.page_count:
                reference_bad += 1
                problems.append(f"{ref.get('id')}: evidence page out of range")
                continue
            got = doc[page_no - 1].get_textbox(pymupdf.Rect(evidence["bbox"]))
            got = re.sub(r"^\s*(?:\[\d{1,3}\]|\d{1,3}\.)\s+", "", got)
            reference_checked += 1
            if norm(got) not in norm(ref.get("text", "")):
                reference_bad += 1
                problems.append(f"{ref.get('id')} p{page_no}: reference evidence text differs")

    figure_checked = figure_bad = 0
    for i, fig in enumerate(d.get("figures", []), 1):
        page_no = fig.get("page", 0)
        if not 1 <= page_no <= doc.page_count:
            figure_bad += 1
            problems.append(f"figure {i}: page out of range")
            continue
        figure_checked += 1
        if not doc[page_no - 1].rect.contains(pymupdf.Rect(fig["bbox"])):
            figure_bad += 1
            problems.append(f"figure {i} p{page_no}: bbox outside page")

    if no_text:
        problems.append(
            f"{no_text} blocks sit on pages without a text layer (OCR); their text cannot be re-read from the PDF"
        )
    structural_ok = not bad and not eq_bad and not cell_bad and not head_bad and not reference_bad and not figure_bad
    if no_text and structural_ok:
        verdict = "pass_ocr_unverified"
    elif problems:
        verdict = "review"
    else:
        verdict = "pass"
    report = {
        "pdf": str(args.pdf),
        "pages": doc.page_count,
        "blocks_checked": checked,
        "blocks_below_threshold": bad,
        "equations_checked": eq_checked,
        "equations_mismatched": eq_bad,
        "blocks_on_pages_without_text": no_text,
        "mean_text_similarity": round(sum(sims) / len(sims), 4) if sims else None,
        "table_cells_checked": cell_checked,
        "table_cells_mismatched": cell_bad,
        "running_heads_checked": head_checked,
        "running_heads_mismatched": head_bad,
        "reference_evidence_checked": reference_checked,
        "reference_evidence_mismatched": reference_bad,
        "figures_checked": figure_checked,
        "figures_invalid_bbox": figure_bad,
        "problems": problems,
        "verdict": verdict,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    doc.close()
    return 0 if verdict in ("pass", "pass_ocr_unverified") else 1


if __name__ == "__main__":
    raise SystemExit(main())
