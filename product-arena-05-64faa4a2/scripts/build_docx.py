"""Build an editable method/experiment DOCX from a JSON section specification."""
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
        doc.add_heading(str(spec["title"]), level=0)
    for line in spec.get("meta") or []:
        doc.add_paragraph(str(line))
    for section in spec.get("sections") or []:
        if section.get("heading"):
            doc.add_heading(str(section["heading"]), level=1)
        for paragraph in section.get("paragraphs") or []:
            doc.add_paragraph(str(paragraph))
        table = section.get("table") or {}
        headers, rows = table.get("headers") or [], table.get("rows") or []
        if headers:
            editable = doc.add_table(rows=1, cols=len(headers))
            editable.style = "Light Grid Accent 1"
            for index, header in enumerate(headers):
                editable.rows[0].cells[index].text = str(header)
            for row in rows:
                cells = editable.add_row().cells
                for index in range(len(headers)):
                    cells[index].text = str(row[index]) if index < len(row) else ""
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8-sig"))
    build(spec, Path(args.out))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
