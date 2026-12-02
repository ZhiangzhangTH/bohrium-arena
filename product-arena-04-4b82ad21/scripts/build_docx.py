"""Build an editable DOCX from a small JSON spec.

Spec (see assets/section-template.json):
{
  "title": "…",
  "meta": ["line", "line"],
  "sections": [
    {"heading": "…", "paragraphs": ["p1", "p2"], "table": {"headers": [...], "rows": [[...], ...]}}
  ]
}
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True

from docx import Document


def build(spec: dict, out: Path) -> None:
    doc = Document()
    if spec.get("title"):
        doc.add_heading(spec["title"], level=0)
    for line in spec.get("meta") or []:
        doc.add_paragraph(line)
    for section in spec.get("sections") or []:
        if section.get("heading"):
            doc.add_heading(section["heading"], level=1)
        for para in section.get("paragraphs") or []:
            doc.add_paragraph(str(para))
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8-sig"))
    build(spec, Path(args.out))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
