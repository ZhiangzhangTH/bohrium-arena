"""Build an editable DOCX from a small JSON spec (derived from the shared kernel).

Spec:
{
  "title": "…",
  "meta": ["line", "line"],
  "sections": [
    {"heading": "…", "paragraphs": ["p1", "p2"],
     "table": {"headers": [...], "rows": [[...], ...]}}
  ]
}

Paragraphs may be plain strings, or run objects for exact formatting of citation
superscripts:
  {"runs": [{"text": "结论成立", "superscript": false},
            {"text": "[1]", "superscript": true}]}
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

from docx import Document
from docx.shared import Pt

# in-text numeric citation markers, rendered as superscript runs in the manuscript
_CITE_MARK = re.compile(r"\[\s*\d+(?:\s*[,，、\-–]\s*\d+)*\s*\]")
_MD_EMPH = re.compile(r"\*\*([^*]+)\*\*|\*([^*]+)\*|_([^_]+)_")


def _md_runs(text: str) -> list[dict]:
    runs, pos = [], 0
    for m in _CITE_MARK.finditer(text):
        if m.start() > pos:
            runs.append({"text": text[pos:m.start()], "superscript": False})
        runs.append({"text": m.group(0), "superscript": True})
        pos = m.end()
    if pos < len(text):
        runs.append({"text": text[pos:], "superscript": False})
    return runs or [{"text": text, "superscript": False}]


def _add_paragraph(doc: Document, para) -> None:
    if isinstance(para, str):
        doc.add_paragraph(para)
        return
    if not isinstance(para, dict):
        doc.add_paragraph(str(para))
        return
    runs = para.get("runs")
    if runs:
        p = doc.add_paragraph()
        for run in runs:
            text = run.get("text", "") if isinstance(run, dict) else str(run)
            r = p.add_run(text)
            if isinstance(run, dict):
                if run.get("superscript"):
                    r.font.superscript = True
                if run.get("bold"):
                    r.bold = True
                if run.get("italic"):
                    r.italic = True
                if run.get("size"):
                    r.font.size = Pt(float(run["size"]))
        return
    text = para.get("text", "")
    style = para.get("style")
    if style == "quote":
        p = doc.add_paragraph(text)
        p.style = "Intense Quote"
        return
    doc.add_paragraph(text)


def build(spec: dict, out: Path) -> None:
    doc = Document()
    if spec.get("title"):
        doc.add_heading(spec["title"], level=0)
    for line in spec.get("meta") or []:
        doc.add_paragraph(line)
    for section in spec.get("sections") or []:
        if not isinstance(section, dict):
            doc.add_paragraph(str(section))
            continue
        if section.get("heading"):
            doc.add_heading(section["heading"], level=1)
        paragraphs = section.get("paragraphs") or []
        if isinstance(paragraphs, str):
            paragraphs = [paragraphs]
        for para in paragraphs:
            _add_paragraph(doc, para)
        table = section.get("table")
        if table:
            headers = table.get("headers") or []
            rows = table.get("rows") or []
            if headers:
                t = doc.add_table(rows=1, cols=len(headers))
                t.style = "Light Grid Accent 1"
                for j, h in enumerate(headers):
                    t.rows[0].cells[j].text = str(h)
                for row in rows:
                    cells = t.add_row().cells
                    for j in range(len(headers)):
                        cells[j].text = str(row[j]) if j < len(row) else ""
    doc.save(str(out))


def build_markdown(md_text: str, out: Path, title: str | None = None) -> None:
    """Render a Markdown manuscript to DOCX, keeping numeric citation markers superscript."""
    doc = Document()
    if title:
        doc.add_heading(title, level=0)
    for line in md_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("### "):
            doc.add_heading(stripped[4:], level=3)
        elif stripped.startswith("## "):
            doc.add_heading(stripped[3:], level=2)
        elif stripped.startswith("# "):
            doc.add_heading(stripped[2:], level=1)
        elif stripped.startswith(("- ", "* ")):
            doc.add_paragraph(stripped[2:], style="List Bullet")
        elif re.match(r"^\d+[.)] ", stripped):
            doc.add_paragraph(re.sub(r"^\d+[.)] ", "", stripped), style="List Number")
        else:
            _add_paragraph(doc, {"runs": _md_runs(stripped)})
    doc.save(str(out))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--markdown", default=None, help="render this Markdown file instead of a spec")
    ap.add_argument("--title", default=None)
    args = ap.parse_args()
    if args.markdown:
        build_markdown(Path(args.markdown).read_text(encoding="utf-8"), Path(args.out), args.title)
    else:
        spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
        build(spec, Path(args.out))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
