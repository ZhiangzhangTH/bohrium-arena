"""Build editable DOCX artifacts from JSON specs.

Two modes share one entry point:

1. Generic spec (kernel-compatible)::

       python scripts/build_docx.py --spec spec.json --out out.docx
       # spec = {"title": "...", "meta": [...],
       #         "sections": [{"heading": "...", "paragraphs": [...],
       #                       "table": {"headers": [...], "rows": [...]}}]}

2. Translation outputs (used by scripts/main.py as a module)::

       build_bilingual(plan, bilingual_paragraphs, terms, out_path)
       build_terms_docx(terms, out_path)
       build_terms_csv(terms, out_path)

The bilingual document uses one table per section with columns
``段号 | 原文 | 译文 | 译法依据``, and the terminology table uses
``术语ID | 原文术语/缩写 | 全称 | 译文 | 领域 | 出现段号``.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from docx import Document
from docx.shared import Pt

MISSING = "<MISSING>"


def _add_table(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    if not headers:
        return
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Light Grid Accent 1"
    for j, h in enumerate(headers):
        table.rows[0].cells[j].text = str(h)
    for row in rows:
        cells = table.add_row().cells
        for j in range(len(headers)):
            cells[j].text = str(row[j]) if j < len(row) else ""


def build(spec: dict, out: Path) -> None:
    """Generic DOCX builder (same contract as the shared kernel)."""
    doc = Document()
    if spec.get("title"):
        doc.add_heading(spec["title"], level=0)
    for line in spec.get("meta") or []:
        doc.add_paragraph(line)
    for section in spec.get("sections") or []:
        if section.get("heading"):
            doc.add_heading(section["heading"], level=1)
        for para in section.get("paragraphs") or []:
            doc.add_paragraph(para)
        table = section.get("table")
        if table:
            headers = table.get("headers") or []
            rows = table.get("rows") or []
            _add_table(doc, headers, rows)
    doc.save(str(out))


def _para_meta(p: dict) -> str:
    bits = [str(p.get("paragraph_id", ""))]
    typ = p.get("type", "")
    if typ:
        bits.append(typ)
    if p.get("page") is not None:
        bits.append(f"p.{p['page']}")
    return " · ".join(x for x in bits if x)


def _bilingual_rows(plan: list[dict], translations: dict, terms: list[dict]) -> list[list[str]]:
    rows = []
    for p in plan or []:
        pid = p.get("paragraph_id", "")
        tr = (translations or {}).get(pid, {}) if isinstance(translations, dict) else {}
        if not isinstance(tr, dict):
            tr = {}
        src = p.get("source_text", "")
        trans = tr.get("translation", "")
        basis = tr.get("translation_basis", "")
        if tr.get("uncertain"):
            basis = (basis + " " if basis else "") + "⚠ 译不准/待核"
        rows.append([_para_meta(p), src, trans, basis])
    return rows


def build_bilingual(plan: list[dict], translations: dict, terms: list[dict],
                    out: Path, title: str = "双语对照翻译", meta: list[str] | None = None) -> None:
    """Bilingual paragraph-level DOCX: 段号 | 原文 | 译文 | 译法依据."""
    doc = Document()
    doc.add_heading(title, level=0)
    for line in meta or []:
        doc.add_paragraph(line)

    by_section: dict[str, list[dict]] = {}
    for p in plan or []:
        section = p.get("section") or "（未分节）"
        by_section.setdefault(section, []).append(p)

    for section, items in by_section.items():
        doc.add_heading(section, level=1)
        _add_table(doc, ["段号", "原文", "译文", "译法依据"],
                   _bilingual_rows(items, translations, terms))

    if terms:
        doc.add_heading("术语表", level=1)
        _add_table(doc, ["术语ID", "原文术语/缩写", "全称", "译文", "领域", "出现段号"],
                   _term_rows(terms))
    doc.save(str(out))


def _term_rows(terms: list[dict]) -> list[list[str]]:
    rows = []
    for t in terms or []:
        rows.append([
            t.get("term_id", ""),
            t.get("abbreviation") or t.get("term", ""),
            t.get("full_form", ""),
            t.get("translation", ""),
            t.get("domain", ""),
            ", ".join(t.get("occurrence_paragraph_ids", []) or []),
        ])
    return rows


def build_terms_docx(terms: list[dict], out: Path, title: str = "术语表") -> None:
    doc = Document()
    doc.add_heading(title, level=0)
    doc.add_paragraph("本表由术语抽取骨架 + Agent 填写的译名合成；空译文表示尚未确认。")
    _add_table(doc, ["术语ID", "原文术语/缩写", "全称", "译文", "领域", "出现段号", "依据"],
               [
                   [t.get("term_id", ""), t.get("abbreviation") or t.get("term", ""),
                    t.get("full_form", ""), t.get("translation", ""),
                    t.get("domain", ""),
                    ", ".join(t.get("occurrence_paragraph_ids", []) or []),
                    t.get("translation_basis", "")]
                   for t in terms or []
               ])
    doc.save(str(out))


def build_terms_csv(terms: list[dict], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["term_id", "term", "abbreviation", "full_form", "translation",
                         "domain", "frequency", "occurrence_paragraph_ids",
                         "translation_basis", "note"])
        for t in terms or []:
            writer.writerow([
                t.get("term_id", ""), t.get("term", ""), t.get("abbreviation", ""),
                t.get("full_form", ""), t.get("translation", ""), t.get("domain", ""),
                t.get("frequency", ""),
                " ".join(t.get("occurrence_paragraph_ids", []) or []),
                t.get("translation_basis", ""), t.get("note", ""),
            ])
    print(f"wrote {out}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--spec", help="generic spec JSON")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    if not args.spec:
        print("ERROR: --spec is required for the generic builder", file=sys.stderr)
        return 2
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8-sig"))
    build(spec, Path(args.out))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
