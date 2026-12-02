"""End-to-end document pipeline: PDF -> structured JSON + Markdown + quality."""
from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path

import pymupdf

from . import ocr as ocr_mod
from . import tables as tables_mod
from .extract import Block, Line, body_font_size, detect_running_heads, extract_page
from .layout import build_ordered_blocks, detect_layout, median_line_pitch
from .structure import (
    assign_sections,
    mark_equations,
    split_references,
    title_and_authors,
)
from .symbols import FidelityReport, join_lines

SCHEMA = "pdf-literature-doc/1.0"


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def open_document(path: str) -> tuple[pymupdf.Document, dict]:
    doc = pymupdf.open(path)
    info = {
        "needs_password": bool(doc.needs_pass),
        "encrypted": bool(doc.is_encrypted),
        "page_count": doc.page_count,
    }
    if doc.needs_pass:
        if not doc.authenticate(""):
            raise PermissionError("PDF is password protected; text cannot be read without a password")
    return doc, info


def _lines_inside(lines, bbox: list[float]):
    inside = []
    for l in lines:
        cx = (l.bbox[0] + l.bbox[2]) / 2
        cy = (l.bbox[1] + l.bbox[3]) / 2
        if bbox[0] - 2 <= cx <= bbox[2] + 2 and bbox[1] - 2 <= cy <= bbox[3] + 2:
            inside.append(l)
    return inside


def parse(path: str, ocr_mode: str = "auto", max_pages: int | None = None):
    t0 = time.time()
    doc, info = open_document(path)
    uncertainties: list[str] = []
    rep = FidelityReport()

    pages_blocks: list[list[Block]] = []
    pages_tables: list[list] = []
    page_sizes: list[tuple[float, float]] = []
    ocr_pages: list[dict] = []
    tables: list[tables_mod.ExtractedTable] = []
    figures: list[dict] = []
    per_page_stats: list[dict] = []

    n_pages = doc.page_count if max_pages is None else min(doc.page_count, max_pages)
    for i in range(n_pages):
        page = doc[i]
        w, h = page.rect.width, page.rect.height
        page_sizes.append((w, h))
        page_text = page.get_text("text")
        digital_chars = len(re.sub(r"\s", "", page_text))
        blocks: list[Block] = []
        used_ocr = False
        scanned = ocr_mod.is_scanned(page)
        if (scanned or ocr_mode == "force") and ocr_mode != "never":
            res = ocr_mod.ocr_page(page)
            if res is not None:
                blocks = res.blocks
                used_ocr = True
                ocr_pages.append({"page": i + 1, "engine": res.engine, "confidence": round(res.confidence, 3)})
                if res.confidence < 0.75:
                    uncertainties.append(f"p{i + 1}: OCR mean confidence {res.confidence:.2f}; characters may be wrong")
            else:
                uncertainties.append(
                    f"p{i + 1}: no text layer and no OCR engine available "
                    "(install rapidocr-onnxruntime or tesseract); page text not recovered"
                )
        else:
            blocks = extract_page(page, i + 1, rep)

        # tables are detected on the page geometry; their text is removed from
        # the body flow later, after running heads have been resolved
        page_lines = [l for b in blocks if b.lines for l in b.lines]
        page_tables = tables_mod.extract_tables(page, page_text, page_lines)
        tables.extend(page_tables)

        for b in blocks:
            if b.role == "image":
                figures.append({"page": i + 1, "bbox": list(b.bbox), "caption": "", "caption_bbox": None})
        blocks = [b for b in blocks if b.lines]

        pages_blocks.append(blocks)
        pages_tables.append(page_tables)
        per_page_stats.append(
            {
                "page": i + 1,
                "width": round(w, 1),
                "height": round(h, 1),
                "digital_chars": digital_chars,
                "blocks": len(blocks),
                "ocr": used_ocr,
                "tables": len(page_tables),
                "table_text_blocks_absorbed": 0,
                "scanned": scanned,
            }
        )

    body_size = body_font_size(pages_blocks)
    drop, reasons = detect_running_heads(pages_blocks, [h for _, h in page_sizes], body_size)
    running_heads: list[dict] = []
    for blocks in pages_blocks:
        kept = []
        for b in blocks:
            key = (b.page, b.index)
            if key in drop:
                running_heads.append(
                    {
                        "text": " ".join(b.text.split()),
                        "page": b.page,
                        "bbox": list(b.bbox),
                        "reason": reasons.get(key, "repeated"),
                    }
                )
            else:
                kept.append(b)
        blocks[:] = kept

    # flatten to lines and drop the lines that belong to table cells
    pages_lines: list[list[Line]] = []
    for idx, blocks in enumerate(pages_blocks):
        lines = [l for b in blocks for l in b.lines]
        absorbed = 0
        for t in pages_tables[idx]:
            victims = _lines_inside(lines, t.bbox)
            absorbed += len(victims)
            lines = [l for l in lines if l not in victims]
        per_page_stats[idx]["table_text_blocks_absorbed"] = absorbed
        per_page_stats[idx]["blocks"] = len(lines)
        pages_lines.append(lines)

    # layout + reading order
    ordered: list[Block] = []
    layouts: list[dict] = []
    for lines, (w, h) in zip(pages_lines, page_sizes):
        if not lines:
            layouts.append({"page": len(layouts) + 1, "n_cols": 0, "method": "empty"})
            continue
        page_no = len(layouts) + 1
        layout = detect_layout(lines, w)
        # A one-column figure/table must not cut the other column into a later
        # reading region.  Only genuinely cross-gutter objects form XY bands.
        bands = [
            (t.bbox[1] - 28, t.bbox[3] + 3)
            for t in pages_tables[page_no - 1]
            if any(t.bbox[0] < g - 2 and t.bbox[2] > g + 2 for g in layout.gutters)
        ]
        for f in figures:
            if f["page"] == page_no and any(
                f["bbox"][0] < g - 2 and f["bbox"][2] > g + 2 for g in layout.gutters
            ):
                bands.append((f["bbox"][1] - 4, f["bbox"][3] + 44))
        page_ordered = build_ordered_blocks(lines, layout, page_no, h, bands)
        _mark_footnotes(page_ordered, h, body_size)
        # footnotes sit at the foot of a column; read them after the page body
        page_ordered = [b for b in page_ordered if b.kind != "footnote"] + [
            b for b in page_ordered if b.kind == "footnote"
        ]
        ordered.extend(page_ordered)
        layouts.append(
            {
                "page": len(layouts) + 1,
                "n_cols": layout.n_cols,
                "gutters": [round(g, 1) for g in layout.gutters],
                "method": layout.method,
                "blocks": len(page_ordered),
            }
        )

    pitch = median_line_pitch(ordered)
    ordered = _split_captions(ordered)

    meta, authors = title_and_authors(ordered, page_sizes[0][1] if page_sizes else 800, body_size)
    equations = mark_equations(ordered, body_size)
    _attach_equation_numbers(ordered, equations)
    ordered = [b for b in ordered if b.kind != "equation_number"]
    sections = assign_sections(ordered, body_size)
    references = []

    # figure captions
    for fig in figures:
        best, best_d = None, 1e9
        for b in ordered:
            if b.page != fig["page"] or not b.lines:
                continue
            txt = b.text.strip()
            if not re.match(r"^(figure|fig\.?|图)\s*\d+", txt, re.I):
                continue
            if b.y1 <= fig["bbox"][1] + 4:
                d = fig["bbox"][1] - b.y1
            elif b.y0 >= fig["bbox"][3] - 4:
                d = b.y0 - fig["bbox"][3]
            else:
                d = 0
            if d < best_d and d < 80:
                best, best_d = b, d
        if best is not None:
            fig["caption"] = " ".join(best.text.split())
            fig["caption_bbox"] = list(best.bbox)
            best.kind = "caption"
            best.role = "figure_caption"

    # cross-page continuation markers
    for a, b in zip(ordered, ordered[1:]):
        if (
            b.page == a.page + 1
            and a.kind == "body"
            and b.kind == "body"
            and a.text
            and not a.text.rstrip().endswith((".", "!", "?", "。", "！", "？"))
            and b.text[:1].islower()
        ):
            a.flags.append("continues_next_page")
            b.flags.append("continued_from_previous_page")

    # identifiers + evidence anchors
    per_page_counter: dict[int, int] = {}
    for b in ordered:
        per_page_counter[b.page] = per_page_counter.get(b.page, 0) + 1
        b.block_id = f"p{b.page}-b{per_page_counter[b.page]}"
        b.markup = "\n".join(l.markup for l in b.lines)
        joined, notes = join_lines([l.text for l in b.lines])
        if notes:
            b.flags.append("hyphenated_line_break")

    # Reference splitting comes after IDs are assigned so every continuation
    # segment has a stable, collision-free source anchor.
    references = split_references(ordered)

    for i, t in enumerate(tables, 1):
        t.id = f"p{t.page}-t{i}"
    tables_mod.attach_captions(tables, ordered)
    logical_tables = tables_mod.link_continuations(tables, page_sizes[0][1] if page_sizes else 800)

    # ---------- quality ----------
    extracted_chars = (
        sum(len(re.sub(r"\s", "", b.text)) for b in ordered)
        + sum(len(re.sub(r"\s", "", c.text)) for t in tables for c in t.cells)
        + sum(len(re.sub(r"\s", "", h["text"])) for h in running_heads)
    )
    digital_total = sum(s["digital_chars"] for s in per_page_stats)
    coverage = round(min(1.0, extracted_chars / digital_total), 4) if digital_total else 0.0
    order_violations = 0
    column_zigzag = 0
    violation_examples: list[str] = []
    for page in range(1, n_pages + 1):
        # Footnotes are deliberately emitted after both columns; their return
        # to column zero is not a reading-order violation.
        seq = [b for b in ordered if b.page == page and b.column >= 0 and b.kind != "footnote"]
        for a, b in zip(seq, seq[1:]):
            if a.column == b.column and b.y0 < a.y0 - 2:
                order_violations += 1
                if len(violation_examples) < 5:
                    violation_examples.append(
                        f"p{page}: {a.block_id or a.index} -> {b.block_id or b.index} (same column, y decreases)"
                    )
            if b.column < a.column:
                column_zigzag += 1
                if len(violation_examples) < 5:
                    violation_examples.append(
                        f"p{page}: {a.block_id or a.index}(c{a.column}) -> {b.block_id or b.index}(c{b.column}) zigzag"
                    )
    empty_pages = [s["page"] for s in per_page_stats if s["digital_chars"] < 40 and not s["ocr"]]
    merged_cells = sum(1 for t in tables for c in t.cells if c.rowspan > 1 or c.colspan > 1)
    quality = {
        "pages": n_pages,
        "digital_chars": digital_total,
        "extracted_chars": extracted_chars,
        "char_coverage": coverage,
        "running_heads_removed": len(running_heads),
        "order_violations": order_violations + column_zigzag,
        "order_violation_examples": violation_examples,
        "tables": len(tables),
        "table_cells": sum(len(t.cells) for t in tables),
        "merged_cells": merged_cells,
        "tables_with_caption": sum(1 for t in tables if t.caption),
        "equations": len(equations),
        "numbered_equations": sum(1 for e in equations if e["number"]),
        "sections": len(sections),
        "references": len(references),
        "figures": len(figures),
        "ocr_pages": len(ocr_pages),
        "pages_without_text": empty_pages,
        "glyph_report": rep.as_dict(),
        "column_layouts": layouts,
    }
    if coverage < 0.9 and digital_total > 0:
        uncertainties.append(f"character coverage {coverage:.2%} of the digital text layer; possible missed blocks")
    if digital_total == 0 and ocr_pages:
        quality["char_coverage"] = None
        low = [p for p in ocr_pages if p["confidence"] < 0.85]
        uncertainties.append(
            "text layer absent: all text comes from OCR ("
            + ", ".join(sorted({p["engine"] for p in ocr_pages}))
            + "); word spacing and symbols can be wrong, verify against the page image"
        )
        if low:
            uncertainties.append(f"low OCR confidence on pages {[p['page'] for p in low]}")
        uncertainties.append("table structure is not reconstructed on image-only pages; rows must be read visually")
    if empty_pages:
        uncertainties.append(f"pages without recoverable text: {empty_pages}")
    if not tables and figures:
        uncertainties.append("no ruled table detected; image-based tables need visual inspection")

    status = "success"
    if empty_pages or (digital_total > 0 and coverage < 0.85):
        status = "partial"
    if digital_total == 0 and ocr_pages and min(p["confidence"] for p in ocr_pages) < 0.8:
        status = "partial"
    if not ordered:
        status = "failed"

    doc_dict = {
        "schema": SCHEMA,
        "status": status,
        "input": {
            "path": os.path.abspath(path),
            "sha256": sha256(path),
            "pages": doc.page_count,
            "parsed_pages": n_pages,
            **info,
            "producer": (doc.metadata or {}).get("producer", ""),
        },
        "metadata": {
            "title": meta.get("title") or (doc.metadata or {}).get("title", ""),
            "title_source": "layout" if meta.get("title") else "pdf_metadata",
            "authors": authors,
            "pdf_metadata": {k: v for k, v in (doc.metadata or {}).items() if v},
            "page_size": {
                "width": page_sizes[0][0] if page_sizes else 0,
                "height": page_sizes[0][1] if page_sizes else 0,
            },
            "body_font_size": body_size,
            "median_line_pitch": round(pitch, 2),
        },
        "running_heads": running_heads,
        "sections": [s.as_dict() for s in sections],
        "blocks": [
            {
                "id": b.block_id,
                "page": b.page,
                "bbox": [round(v, 1) for v in b.bbox],
                "type": b.kind,
                "role": b.role,
                "column": b.column,
                "columns_on_page": b.column_count,
                "section": b.section,
                "text": b.text,
                "raw": b.raw,
                "markup": b.markup,
                "continuation": [f for f in b.flags if "page" in f],
                "flags": b.flags,
            }
            for b in ordered
        ],
        "tables": [t.as_dict() for t in tables],
        "logical_tables": logical_tables,
        "equations": equations,
        "figures": figures,
        "references": references,
        "quality": quality,
        "uncertainties": uncertainties,
        "ocr_pages": ocr_pages,
    }
    doc.close()
    doc_dict["runtime_seconds"] = round(time.time() - t0, 2)
    return doc_dict


def _attach_equation_numbers(blocks: list[Block], equations: list[dict]) -> None:
    """Merge a standalone '(12)' line into the equation block it belongs to."""
    if not equations:
        return
    by_block = {e["page"]: e for e in equations}
    for i, b in enumerate(blocks):
        if b.kind == "equation" or len(b.lines) != 1:
            continue
        txt = b.text.strip()
        m = re.fullmatch(r"\((\d{1,3}[a-z]?)\)", txt)
        if not m:
            continue
        prev = blocks[i - 1] if i else None
        if prev is None or prev.kind != "equation" or prev.page != b.page:
            continue
        if abs((prev.y0 + prev.y1) / 2 - (b.y0 + b.y1) / 2) > max(prev.height, b.height):
            continue
        eq = next((e for e in equations if e["bbox"] == [round(v, 1) for v in prev.bbox] or e["block"] == prev.index), None)
        if eq is None:
            continue
        eq["number"] = m.group(1)
        eq["text"] = (eq["text"] + " (" + m.group(1) + ")").strip()
        b.kind = "equation_number"
        b.role = "equation_number"
        prev.lines.extend(b.lines)
        prev.bbox = (min(prev.x0, b.x0), min(prev.y0, b.y0), max(prev.x1, b.x1), max(prev.y1, b.y1))
        b.flags.append("absorbed_into:" + prev.block_id if prev.block_id else "absorbed_into_equation")


def _split_captions(blocks: list[Block]) -> list[Block]:
    """Detach caption lines that a paragraph reconstruction merged in.

    Captions are typographically part of the flow (same size, tight spacing),
    so a figure caption can end up inside a body block.  Cutting at the caption
    line keeps the caption addressable and stops it polluting the paragraph.
    """
    from .structure import CAPTION_RE

    out: list[Block] = []
    for b in blocks:
        if b.kind != "body" or len(b.lines) < 2:
            out.append(b)
            continue
        cuts = [i for i, l in enumerate(b.lines) if CAPTION_RE.match(l.text.strip())]
        if not cuts:
            out.append(b)
            continue
        bounds = [0] + cuts + [len(b.lines)]
        for start, end in zip(bounds, bounds[1:]):
            if end <= start:
                continue
            piece = Block(page=b.page, index=b.index, bbox=b.bbox, lines=b.lines[start:end],
                          column=b.column, column_count=b.column_count)
            piece.lines = sorted(piece.lines, key=lambda l: (l.bbox[1], l.bbox[0]))
            piece.bbox = (
                min(l.bbox[0] for l in piece.lines),
                min(l.bbox[1] for l in piece.lines),
                max(l.bbox[2] for l in piece.lines),
                max(l.bbox[3] for l in piece.lines),
            )
            out.append(piece)
    return out


def _mark_footnotes(blocks: list[Block], page_h: float, body_size: float) -> None:
    for b in blocks:
        if b.y0 < page_h * 0.68 or not b.lines:
            continue
        if b.size >= body_size * 0.92:
            continue
        txt = b.text.strip()
        if re.match(r"^([\*\u2020\u2021\u00a7]|\d{1,2}\s)", txt) and len(txt) < 400:
            b.kind = "footnote"
            b.role = "footnote"


def render_markdown(d: dict, anchors: bool = True) -> str:
    meta = d["metadata"]
    q = d["quality"]
    out: list[str] = [f"# {meta.get('title') or Path(d['input']['path']).stem}", ""]
    if meta.get("authors"):
        out.append(", ".join(a["name"] for a in meta["authors"]))
        out.append("")
    cov = q.get("char_coverage")
    cov_txt = f"{cov:.1%}" if isinstance(cov, (int, float)) else "n/a (OCR)"
    out.append(
        f"> Parsed by pdf-literature-parser · {q['pages']} pages · "
        f"coverage {cov_txt} · {q['tables']} tables · "
        f"{q['equations']} equations · {q['references']} references"
    )
    out.append("")

    def anchor(b):
        return f"`[p{b['page']}·{b['id'].split('-')[-1]}]`" if anchors else ""

    if d.get("running_heads"):
        heads = sorted({h["text"] for h in d["running_heads"]})
        out.append("**Running heads / footers removed:** " + "; ".join(f"`{h}`" for h in heads[:6]))
        out.append("")

    out.append("## Contents")
    for s in d["sections"]:
        out.append(f"- {'  ' * (max(s['level'], 1) - 1)}{s['title']} (p.{s['page']})")
    out.append("")

    emitted_tables: set[str] = set()
    for b in d["blocks"]:
        if b["role"].startswith("heading_h") or b["role"] == "heading_references":
            lvl = int(b["role"][-1]) if b["role"].startswith("heading_h") else 1
            out.append("")
            out.append("#" * min(lvl + 1, 6) + " " + b["text"].replace("\n", " ") + " " + anchor(b))
            out.append("")
            continue
        if b["role"] in ("title", "authors"):
            continue
        if b["type"] == "caption" and b["role"] == "table_caption":
            t = None
            for cand in d["tables"]:
                if cand.get("caption_bbox") and abs(cand["caption_bbox"][1] - b["bbox"][1]) < 3:
                    t = cand
                    break
            if t:
                out.append("")
                out.append(f"**{t['caption']}** {anchor(b)}")
                out.append("")
                out.append(t["html"])
                out.append("")
                emitted_tables.add(t["id"])
            continue
        if b["type"] == "caption":
            out.append("")
            out.append(f"*{b['text'].replace(chr(10), ' ')}* {anchor(b)}")
            out.append("")
            continue
        if b["type"] == "equation":
            out.append("")
            num = next(
                (e["number"] for e in d["equations"] if e["page"] == b["page"] and e["bbox"] == b["bbox"]),
                "",
            )
            out.append(f"$$ {b['markup']} $$" + (f"  ({num})" if num else "") + f" {anchor(b)}")
            out.append("")
            continue
        if b["type"] == "footnote":
            out.append("")
            out.append(f"> {b['text']} {anchor(b)}")
            out.append("")
            continue
        if b["type"] == "reference":
            continue
        txt = b["text"].replace("\n", " ")
        out.append(txt + " " + anchor(b))
        out.append("")

    leftover = [t for t in d["tables"] if t["id"] not in emitted_tables]
    if leftover:
        out.append("## Tables without a linked caption line")
        out.append("")
        for t in leftover:
            out.append(f"**Table on p.{t['page']}** `[{t['id']}]`")
            out.append("")
            out.append(t["html"])
            out.append("")

    if d["figures"]:
        out.append("## Figures")
        out.append("")
        for f in d["figures"]:
            cap = f.get("caption") or "(caption not recovered)"
            out.append(f"- p.{f['page']} bbox {f['bbox']} — {cap}")
        out.append("")

    if d["references"]:
        out.append("## References")
        out.append("")
        for r in d["references"]:
            out.append(f"{r['index'] or ''}. {r['text']} `[p{r['page']}]`")
        out.append("")

    if d["uncertainties"]:
        out.append("## Uncertainties")
        out.append("")
        for u in d["uncertainties"]:
            out.append(f"- {u}")
    return "\n".join(out).strip() + "\n"


def build_result(d: dict, case_id: str, contract: dict | None = None) -> dict:
    """Assemble the platform-facing result object.

    Contract fields that cannot be mapped are reported as null with a note,
    never filled with guessed content.
    """
    sources = []
    for b in d["blocks"]:
        sources.append(
            {
                "id": b["id"],
                "page": b["page"],
                "bbox": b["bbox"],
                "kind": b["type"],
                "section": b["section"],
                "text": b["text"][:400],
            }
        )
    for t in d["tables"]:
        sources.append(
            {
                "id": t["id"],
                "page": t["page"],
                "bbox": t["bbox"],
                "kind": "table",
                "section": "",
                "text": t.get("caption", ""),
            }
        )
    from compose_result import parse_status
    p_status = parse_status(d.get("status", "failed"))
    case_status = "failed" if p_status == "failed" else "incomplete"
    result = {
        "case_id": case_id,
        "status": case_status,
        "case_status": case_status,
        "parse": {"status": p_status, "document_status": d.get("status", "failed")},
        "schema": SCHEMA,
        "input_hash": d["input"]["sha256"],
        "document": {
            "title": d["metadata"].get("title", ""),
            "authors": [a["name"] for a in d["metadata"].get("authors", [])],
            "pages": d["quality"]["pages"],
            "sections": d["sections"],
            "tables": d["tables"],
            "logical_tables": d["logical_tables"],
            "equations": d["equations"],
            "figures": d["figures"],
            "references": d["references"],
            "blocks": d["blocks"],
        },
        "markdown": render_markdown(d),
        "sources": sources,
        "quality": d["quality"],
        "uncertainties": d["uncertainties"],
        "uncertainty": d["uncertainties"],
        "missing_information": [],
        "change_records": [{"event": "parse_result_built", "parse_status": p_status}],
        "runtime_seconds": d.get("runtime_seconds"),
        "artifacts": {
            "document_json": "document.json",
            "document_markdown": "document.md",
            "quality_json": "quality.json",
        },
    }
    if contract:
        fields = contract.get("output_contract") or contract.get("output") or {}
        if isinstance(fields, dict):
            filled, unmapped = {}, []
            for key in fields:
                lk = key.lower()
                if "title" in lk:
                    filled[key] = d["metadata"].get("title", "")
                elif "section" in lk:
                    filled[key] = d["sections"]
                elif "table" in lk:
                    filled[key] = d["tables"]
                elif "equation" in lk or "formula" in lk:
                    filled[key] = d["equations"]
                elif "reference" in lk:
                    filled[key] = d["references"]
                elif "figure" in lk:
                    filled[key] = d["figures"]
                elif any(k in lk for k in ("page", "block", "text", "markdown")):
                    filled[key] = d["blocks"]
                else:
                    filled[key] = None
                    unmapped.append(key)
            result["contract_fields"] = filled
            for key, value in filled.items():
                if key not in {"case_id", "status", "case_status", "parse", "uncertainty", "uncertainties",
                               "missing_information", "change_records"}:
                    result[key] = value
            from compose_result import missing_information
            result["missing_information"] = missing_information(fields, result)
            if result["missing_information"] and result["case_status"] != "failed":
                result["case_status"] = result["status"] = "blocked"
            if unmapped:
                result["uncertainties"].append(
                    "output_contract fields without a parser mapping: " + ", ".join(unmapped)
                )
                result["uncertainty"] = result["uncertainties"]
    return result
