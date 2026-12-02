#!/usr/bin/env python3
"""Build an editable 16:9 PPTX and a verified evidence map from a slide plan.

Example:
    python build_slides.py --plan plan.json --document document.json \
        --out deck.pptx --evidence-out evidence_map.json [--pdf paper.pdf]

Each claim uses evidence_ids to reference document block/table IDs and an
``evidence`` array of ``{"evidence_id": ..., "quote": ...}`` objects. The two
lists must contain exactly the same IDs. Validation is fail-fast and happens
before any final output is written. ``verified`` means that the quote and all
claim numeric/unit tokens were found in document.json; when --pdf is supplied,
the quote must also occur on the cited physical PDF page.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.util import Inches, Pt


class ValidationError(ValueError):
    """An input or generated artifact failed a required check."""


ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
NUMBER_PATTERN = r"[+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"
NUMBER_RE = re.compile(rf"(?<![A-Za-z0-9_.])({NUMBER_PATTERN})(?![\d.])")

# Unit matching is deliberately case-sensitive (m and M are not interchangeable).
# Single-letter units are accepted only next to a number; longer units and
# unambiguous symbols are also recognized as stand-alone tokens.
UNIT_NAMES = [
    "%", "‰", "°C", "°F", "μs", "ns", "ps", "ms", "min", "kHz", "MHz", "GHz",
    "Hz", "sec", "seconds", "second", "milliseconds", "millisecond", "minutes", "minute",
    "hours", "hour", "days", "day", "weeks", "week", "years", "year", "kg", "mg", "μg",
    "ng", "km", "cm", "mm", "μm", "nm", "mL", "μL", "nL", "mmol", "μmol", "nmol",
    "mol", "mM", "μM", "nM", "kPa", "MPa", "GPa", "Pa", "mbar", "bar", "mV", "kV",
    "mA", "kA", "kW", "MW", "kJ", "MJ", "keV", "MeV", "GeV", "eV", "dB", "dpi",
    "px", "bpp", "KiB", "MiB", "GiB", "TiB", "KB", "MB", "GB", "TB", "bits", "bit",
    "bytes", "byte", "fold", "samples", "sample", "participants", "participant", "倍",
    "K", "s", "h", "m", "g", "L", "M", "V", "A", "W", "J", "x",
]
UNIT_PATTERN = "(?:" + "|".join(re.escape(u) for u in sorted(UNIT_NAMES, key=len, reverse=True)) + ")"
MEASUREMENT_RE = re.compile(
    rf"(?<![A-Za-z0-9_.])(?P<number>{NUMBER_PATTERN})\s*(?P<unit>{UNIT_PATTERN})(?![A-Za-z])"
)
STANDALONE_UNIT_NAMES = [u for u in UNIT_NAMES if len(u) > 1 or not u.isascii() or not u.isalpha()]
STANDALONE_UNIT_PATTERN = "(?:" + "|".join(
    re.escape(u) for u in sorted(STANDALONE_UNIT_NAMES, key=len, reverse=True)
) + ")"
STANDALONE_UNIT_RE = re.compile(rf"(?<![A-Za-z])(?P<unit>{STANDALONE_UNIT_PATTERN})(?![A-Za-z])")


def normalize_text(value: str) -> str:
    """Normalize typography and whitespace without discarding numbers or units."""
    value = unicodedata.normalize("NFKC", value or "")
    replacements = {
        "\u00ad": "",  # soft hyphen
        "\u200b": "",  # zero-width space
        "\u2212": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
    }
    for old, new in replacements.items():
        value = value.replace(old, new)
    # Rejoin words split by a line-end hyphen in either the quote or source.
    value = re.sub(r"(?<=[A-Za-z])-\s+(?=[A-Za-z])", "", value)
    return re.sub(r"\s+", " ", value).strip().casefold()


def canonical_number(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).replace(",", "").lower()
    return value[1:] if value.startswith("+") else value


def number_tokens(value: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", value or "").replace("\u2212", "-")
    return [canonical_number(match.group(1)) for match in NUMBER_RE.finditer(normalized)]


def unit_tokens(value: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", value or "").replace("µ", "μ")
    tokens = [match.group("unit") for match in MEASUREMENT_RE.finditer(normalized)]
    tokens.extend(match.group("unit") for match in STANDALONE_UNIT_RE.finditer(normalized))
    return tokens


def load_json(path: Path, label: str):
    if not path.is_file():
        raise ValidationError(f"{label} does not exist or is not a file: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValidationError(f"cannot read {label} {path}: {exc}") from exc


def require_object(value, path: str) -> dict:
    if not isinstance(value, dict):
        raise ValidationError(f"{path} must be a JSON object")
    return value


def require_array(value, path: str, *, nonempty: bool = False) -> list:
    if not isinstance(value, list):
        raise ValidationError(f"{path} must be a JSON array")
    if nonempty and not value:
        raise ValidationError(f"{path} must contain at least one item")
    return value


def require_string(value, path: str, *, nonempty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{path} must be a string")
    if nonempty and not value.strip():
        raise ValidationError(f"{path} must not be empty")
    return value


def check_keys(obj: dict, required: set[str], optional: set[str], path: str) -> None:
    missing = sorted(required - set(obj))
    unknown = sorted(set(obj) - required - optional)
    if missing:
        raise ValidationError(f"{path} is missing required field(s): {', '.join(missing)}")
    if unknown:
        raise ValidationError(f"{path} has unknown field(s): {', '.join(unknown)}")


def validate_plan_structure(plan: dict) -> None:
    require_object(plan, "plan")
    check_keys(plan, {"deck", "slides"}, set(), "plan")
    deck = require_object(plan["deck"], "plan.deck")
    check_keys(deck, {"title", "subtitle"}, set(), "plan.deck")
    require_string(deck["title"], "plan.deck.title", nonempty=True)
    require_string(deck["subtitle"], "plan.deck.subtitle")

    slides = require_array(plan["slides"], "plan.slides", nonempty=True)
    for slide_index, slide_value in enumerate(slides):
        slide_path = f"plan.slides[{slide_index}]"
        slide = require_object(slide_value, slide_path)
        check_keys(slide, {"id", "title", "claims"}, set(), slide_path)
        slide_id = require_string(slide["id"], f"{slide_path}.id", nonempty=True)
        if not ID_RE.fullmatch(slide_id):
            raise ValidationError(f"{slide_path}.id has invalid characters: {slide_id!r}")
        require_string(slide["title"], f"{slide_path}.title", nonempty=True)
        claims = require_array(slide["claims"], f"{slide_path}.claims", nonempty=True)
        for claim_index, claim_value in enumerate(claims):
            claim_path = f"{slide_path}.claims[{claim_index}]"
            claim = require_object(claim_value, claim_path)
            check_keys(
                claim,
                {"id", "text", "evidence_ids", "evidence"},
                {"speaker_notes"},
                claim_path,
            )
            claim_id = require_string(claim["id"], f"{claim_path}.id", nonempty=True)
            if not ID_RE.fullmatch(claim_id):
                raise ValidationError(f"{claim_path}.id has invalid characters: {claim_id!r}")
            require_string(claim["text"], f"{claim_path}.text", nonempty=True)
            if "speaker_notes" in claim:
                require_string(claim["speaker_notes"], f"{claim_path}.speaker_notes")
            evidence_ids = require_array(
                claim["evidence_ids"], f"{claim_path}.evidence_ids", nonempty=True
            )
            for evidence_index, evidence_id in enumerate(evidence_ids):
                require_string(
                    evidence_id,
                    f"{claim_path}.evidence_ids[{evidence_index}]",
                    nonempty=True,
                )
            evidence = require_array(claim["evidence"], f"{claim_path}.evidence", nonempty=True)
            for evidence_index, evidence_value in enumerate(evidence):
                evidence_path = f"{claim_path}.evidence[{evidence_index}]"
                item = require_object(evidence_value, evidence_path)
                check_keys(item, {"evidence_id", "quote"}, set(), evidence_path)
                require_string(item["evidence_id"], f"{evidence_path}.evidence_id", nonempty=True)
                require_string(item["quote"], f"{evidence_path}.quote", nonempty=True)


def source_text(item: dict, kind: str) -> str:
    if kind == "block":
        value = item.get("text", item.get("raw", ""))
        if not isinstance(value, str):
            raise ValidationError(f"source {item.get('id')!r} text/raw must be a string")
        return value
    parts: list[str] = []
    for field in ("text", "caption", "markdown"):
        value = item.get(field, "")
        if not isinstance(value, str):
            raise ValidationError(f"source {item.get('id')!r} field {field} must be a string")
        if value:
            parts.append(value)
    cells = item.get("cells", [])
    if not isinstance(cells, list):
        raise ValidationError(f"source {item.get('id')!r} cells must be an array")
    for cell_index, cell in enumerate(cells):
        if not isinstance(cell, dict) or not isinstance(cell.get("text", ""), str):
            raise ValidationError(f"source {item.get('id')!r} cells[{cell_index}].text must be a string")
        if cell.get("text"):
            parts.append(cell["text"])
    return "\n".join(parts)


def load_sources(document: dict) -> dict[str, dict]:
    require_object(document, "document")
    sources: dict[str, dict] = {}
    for field, kind in (("blocks", "block"), ("tables", "table")):
        items = require_array(document.get(field, []), f"document.{field}")
        for index, value in enumerate(items):
            path = f"document.{field}[{index}]"
            item = require_object(value, path)
            source_id = require_string(item.get("id"), f"{path}.id", nonempty=True)
            if source_id in sources:
                raise ValidationError(f"duplicate source ID {source_id!r} in document blocks/tables")
            page = item.get("page")
            if type(page) is not int or page < 1:
                raise ValidationError(f"source {source_id!r} page must be a physical page integer >= 1")
            bbox = item.get("bbox")
            if not isinstance(bbox, list) or len(bbox) != 4:
                raise ValidationError(f"source {source_id!r} bbox must contain four numbers")
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in bbox):
                raise ValidationError(f"source {source_id!r} bbox must contain four finite numbers")
            if bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
                raise ValidationError(f"source {source_id!r} bbox must have positive width and height")
            text = source_text(item, kind)
            sources[source_id] = {
                "id": source_id,
                "kind": kind,
                "page": page,
                "bbox": [float(v) for v in bbox],
                "text": text,
            }
    return sources


def validate_claim_numbers(claim: dict, evidence_ids: list[str], sources: dict[str, dict]) -> None:
    claim_id = claim["id"]
    combined_text = "\n".join(sources[source_id]["text"] for source_id in evidence_ids)
    available_numbers = set(number_tokens(combined_text))
    for token in number_tokens(claim["text"]):
        if token not in available_numbers:
            raise ValidationError(
                f"claim {claim_id!r} numeric token {token!r} was not found in evidence source(s): "
                + ", ".join(evidence_ids)
            )
    available_units = set(unit_tokens(combined_text))
    for token in unit_tokens(claim["text"]):
        if token not in available_units:
            raise ValidationError(
                f"claim {claim_id!r} unit token {token!r} was not found in evidence source(s): "
                + ", ".join(evidence_ids)
            )


def validate_semantics(plan: dict, sources: dict[str, dict]) -> list[dict]:
    slide_ids: set[str] = set()
    claim_ids: set[str] = set()
    validated_slides: list[dict] = []

    for slide in plan["slides"]:
        slide_id = slide["id"]
        if slide_id in slide_ids:
            raise ValidationError(f"duplicate slide ID {slide_id!r}")
        slide_ids.add(slide_id)
        validated_claims: list[dict] = []
        for claim in slide["claims"]:
            claim_id = claim["id"]
            if claim_id in claim_ids:
                raise ValidationError(f"duplicate claim ID {claim_id!r} (claim IDs must be globally unique)")
            claim_ids.add(claim_id)
            evidence_ids = claim["evidence_ids"]
            if len(set(evidence_ids)) != len(evidence_ids):
                raise ValidationError(f"claim {claim_id!r} contains duplicate evidence_ids")
            evidence_items = claim["evidence"]
            quoted_ids = [item["evidence_id"] for item in evidence_items]
            if len(set(quoted_ids)) != len(quoted_ids):
                raise ValidationError(f"claim {claim_id!r} contains duplicate evidence quote objects")
            if set(quoted_ids) != set(evidence_ids):
                raise ValidationError(
                    f"claim {claim_id!r} evidence_ids and evidence.evidence_id sets differ; "
                    "each referenced source needs exactly one quote"
                )
            records: list[dict] = []
            for evidence_item in evidence_items:
                source_id = evidence_item["evidence_id"]
                if source_id not in sources:
                    raise ValidationError(
                        f"claim {claim_id!r} references missing source ID {source_id!r}"
                    )
                source = sources[source_id]
                quote = evidence_item["quote"]
                if not normalize_text(source["text"]):
                    raise ValidationError(f"source {source_id!r} has no usable text for quote verification")
                if normalize_text(quote) not in normalize_text(source["text"]):
                    raise ValidationError(
                        f"claim {claim_id!r} quote does not match source {source_id!r} after normalization: "
                        + repr(quote[:160])
                    )
                records.append({
                    "slide_id": slide_id,
                    "claim_id": claim_id,
                    "evidence_id": source_id,
                    "page": source["page"],
                    "bbox": source["bbox"],
                    "quote": quote,
                    "verified": True,
                    "pdf_verified": None,
                })
            validate_claim_numbers(claim, evidence_ids, sources)
            validated_claims.append({"claim": claim, "records": records})
        validated_slides.append({"slide": slide, "claims": validated_claims})
    return validated_slides


def verify_against_pdf(pdf_path: Path, validated_slides: list[dict]) -> None:
    if not pdf_path.is_file():
        raise ValidationError(f"PDF does not exist or is not a file: {pdf_path}")
    try:
        import pymupdf
    except ImportError as exc:
        raise ValidationError("--pdf verification requires PyMuPDF (import pymupdf)") from exc
    try:
        document = pymupdf.open(pdf_path)
    except Exception as exc:
        raise ValidationError(f"cannot open PDF {pdf_path}: {exc}") from exc
    try:
        for validated_slide in validated_slides:
            for validated_claim in validated_slide["claims"]:
                for record in validated_claim["records"]:
                    page_number = record["page"]
                    if page_number > document.page_count:
                        raise ValidationError(
                            f"source {record['evidence_id']!r} cites physical page {page_number}, "
                            f"but PDF has {document.page_count} page(s)"
                        )
                    page = document[page_number - 1]
                    try:
                        rect = pymupdf.Rect(record["bbox"])
                    except Exception as exc:
                        raise ValidationError(
                            f"source {record['evidence_id']!r} has an invalid PDF bbox"
                        ) from exc
                    if not page.rect.contains(rect):
                        raise ValidationError(
                            f"source {record['evidence_id']!r} bbox is outside physical PDF page {page_number}"
                        )
                    page_text = page.get_text("text")
                    if normalize_text(record["quote"]) not in normalize_text(page_text):
                        raise ValidationError(
                            f"quote for source {record['evidence_id']!r} was not found on physical PDF page "
                            f"{page_number}"
                        )
                    record["pdf_verified"] = True
    finally:
        document.close()


def add_textbox(slide, x, y, width, height, text, *, size, color, bold=False, align=PP_ALIGN.LEFT):
    shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(width), Inches(height))
    frame = shape.text_frame
    frame.clear()
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.margin_left = frame.margin_right = Inches(0)
    frame.margin_top = frame.margin_bottom = Inches(0)
    paragraph = frame.paragraphs[0]
    paragraph.alignment = align
    paragraph.space_before = paragraph.space_after = Pt(0)
    run = paragraph.add_run()
    run.text = text
    run.font.name = "Microsoft YaHei"
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor(*color)
    return shape


def short_quote(quote: str, limit: int = 180) -> str:
    compact = re.sub(r"\s+", " ", quote).strip()
    return compact if len(compact) <= limit else compact[: limit - 1].rstrip() + "…"


def make_notes(validated_slide: dict) -> str:
    slide = validated_slide["slide"]
    lines = [f"[slide_id={slide['id']}]", f"Title: {slide['title']}", "", "Speaker notes:"]
    for validated_claim in validated_slide["claims"]:
        claim = validated_claim["claim"]
        notes = claim.get("speaker_notes", "").strip() or claim["text"]
        lines.append(f"- {claim['id']}: {notes}")
    lines.extend(["", "Evidence (source ID, physical page, short quote):"])
    evidence_number = 1
    for validated_claim in validated_slide["claims"]:
        for record in validated_claim["records"]:
            lines.append(
                f"[{evidence_number}] claim_id={record['claim_id']} | "
                f"source_id={record['evidence_id']} | physical_page={record['page']} | "
                f"quote=\"{short_quote(record['quote'])}\""
            )
            evidence_number += 1
    return "\n".join(lines)


def render_editable_deck(plan: dict, validated_slides: list[dict], output_path: Path) -> list[str]:
    presentation = Presentation()
    presentation.slide_width = Inches(40 / 3)
    presentation.slide_height = Inches(7.5)
    presentation.core_properties.title = plan["deck"]["title"]
    presentation.core_properties.subject = plan["deck"]["subtitle"]
    presentation.core_properties.comments = "Native editable slide objects generated by build_slides.py"
    navy = (20, 38, 63)
    teal = (0, 126, 138)
    muted = (82, 99, 116)
    pale = (241, 246, 248)
    white = (255, 255, 255)
    expected_notes: list[str] = []
    slide_count = len(validated_slides)

    for slide_index, validated_slide in enumerate(validated_slides):
        slide_data = validated_slide["slide"]
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = RGBColor(*white)
        accent = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, presentation.slide_width, Inches(0.10))
        accent.fill.solid()
        accent.fill.fore_color.rgb = RGBColor(*teal)
        accent.line.fill.background()

        add_textbox(
            slide, 0.58, 0.30, 12.15, 0.28, plan["deck"]["title"],
            size=10, color=teal, bold=True,
        )
        title = slide_data["title"]
        title_size = 28 if len(title) <= 55 else 24 if len(title) <= 90 else 20
        add_textbox(slide, 0.58, 0.72, 12.15, 0.68, title, size=title_size, color=navy, bold=True)
        content_top = 1.62
        if slide_index == 0 and plan["deck"]["subtitle"]:
            add_textbox(slide, 0.60, 1.38, 12.10, 0.36, plan["deck"]["subtitle"], size=12, color=muted)
            content_top = 1.92

        claims = validated_slide["claims"]
        content_bottom = 6.82
        gap = 0.12
        card_height = (content_bottom - content_top - gap * (len(claims) - 1)) / len(claims)
        if card_height < 0.55:
            raise ValidationError(
                f"slide {slide_data['id']!r} has too many claims for the native slide layout; "
                "split them across slides"
            )
        for claim_index, validated_claim in enumerate(claims):
            claim = validated_claim["claim"]
            y = content_top + claim_index * (card_height + gap)
            card = slide.shapes.add_shape(
                MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.58), Inches(y), Inches(12.15), Inches(card_height)
            )
            card.fill.solid()
            card.fill.fore_color.rgb = RGBColor(*pale)
            card.line.color.rgb = RGBColor(218, 229, 234)
            card.line.width = Pt(0.8)
            card.text_frame.vertical_anchor = MSO_ANCHOR.TOP
            add_textbox(slide, 0.82, y + 0.13, 1.25, 0.20, claim["id"], size=9, color=teal, bold=True)
            claim_size = 22 if len(claims) == 1 else 20 if len(claims) == 2 else 18 if len(claims) == 3 else 16
            if len(claim["text"]) > 170:
                claim_size = max(12, claim_size - 2)
            if len(claim["text"]) > 320:
                claim_size = 12
            add_textbox(
                slide, 0.82, y + 0.40, 11.60, max(0.20, card_height - 0.72), claim["text"],
                size=claim_size, color=navy,
            )
            evidence_label = "Evidence: " + ", ".join(claim["evidence_ids"])
            add_textbox(slide, 0.82, y + card_height - 0.25, 11.60, 0.16, evidence_label, size=8, color=muted)

        footer = f"{plan['deck']['title']}  |  {slide_data['id']}  |  {slide_index + 1}/{slide_count}"
        add_textbox(slide, 0.58, 7.08, 12.15, 0.20, footer, size=8, color=muted, align=PP_ALIGN.RIGHT)
        notes = make_notes(validated_slide)
        notes_frame = slide.notes_slide.notes_text_frame
        if notes_frame is None:
            raise ValidationError(f"could not create native notesSlide for slide {slide_data['id']!r}")
        notes_frame.text = notes
        expected_notes.append(notes)

    try:
        presentation.save(output_path)
    except Exception as exc:
        raise ValidationError(f"failed to save PPTX {output_path}: {exc}") from exc
    return expected_notes


def verify_saved_pptx(pptx_path: Path, expected_notes: list[str]) -> None:
    try:
        presentation = Presentation(pptx_path)
    except Exception as exc:
        raise ValidationError(f"generated PPTX cannot be reopened: {pptx_path}: {exc}") from exc
    if len(presentation.slides) != len(expected_notes):
        raise ValidationError(
            f"generated PPTX slide count {len(presentation.slides)} != expected {len(expected_notes)}"
        )
    if presentation.slide_width * 9 != presentation.slide_height * 16:
        raise ValidationError("generated PPTX is not 16:9")
    for index, (slide, expected) in enumerate(zip(presentation.slides, expected_notes), start=1):
        if not slide.has_notes_slide:
            raise ValidationError(f"generated PPTX slide {index} has no native notesSlide")
        notes_frame = slide.notes_slide.notes_text_frame
        if notes_frame is None:
            raise ValidationError(f"generated PPTX slide {index} has no notes text frame")
        actual = notes_frame.text.replace("\r\n", "\n").replace("\r", "\n")
        wanted = expected.replace("\r\n", "\n").replace("\r", "\n")
        if actual != wanted:
            raise ValidationError(
                f"generated PPTX notes do not match slide {index}; notes may be misaligned with slide IDs"
            )
        expected_marker = f"[slide_id={expected.splitlines()[0].split('=', 1)[1].rstrip(']')}]"
        if expected_marker not in actual:
            raise ValidationError(f"generated PPTX slide {index} notes marker is missing")


def write_outputs(
    plan: dict,
    validated_slides: list[dict],
    out_path: Path,
    evidence_path: Path,
    pdf_path: Path | None,
) -> dict:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    pptx_temp = None
    evidence_temp = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=".build-slides-", suffix=".pptx", dir=out_path.parent, delete=False
        ) as handle:
            pptx_temp = Path(handle.name)
        expected_notes = render_editable_deck(plan, validated_slides, pptx_temp)
        verify_saved_pptx(pptx_temp, expected_notes)

        records = [
            record
            for validated_slide in validated_slides
            for validated_claim in validated_slide["claims"]
            for record in validated_claim["records"]
        ]
        evidence_map = {
            "schema": "paper-evidence-slides/evidence-map/1.0",
            "verification_scope": "document+pdf" if pdf_path else "document",
            "notes_reopened_and_verified": True,
            "evidence": records,
        }
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", prefix=".evidence-map-", suffix=".json",
            dir=evidence_path.parent, delete=False,
        ) as handle:
            evidence_temp = Path(handle.name)
            json.dump(evidence_map, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(pptx_temp, out_path)
        pptx_temp = None
        os.replace(evidence_temp, evidence_path)
        evidence_temp = None
        return {
            "status": "success",
            "pptx": str(out_path),
            "evidence_map": str(evidence_path),
            "slides": len(validated_slides),
            "claims": sum(len(item["claims"]) for item in validated_slides),
            "evidence_records": len(records),
            "verification_scope": evidence_map["verification_scope"],
            "notes_reopened_and_verified": True,
        }
    finally:
        for temporary in (pptx_temp, evidence_temp):
            if temporary is not None and temporary.exists():
                temporary.unlink()


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, help="slide plan JSON (see assets/slide-plan.schema.json)")
    parser.add_argument("--document", required=True, help="parser document.json")
    parser.add_argument("--out", required=True, help="output editable .pptx")
    parser.add_argument("--evidence-out", required=True, help="output evidence_map.json")
    parser.add_argument("--pdf", help="optional source PDF for physical-page quote verification")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        plan_path = Path(args.plan).expanduser().resolve()
        document_path = Path(args.document).expanduser().resolve()
        out_path = Path(args.out).expanduser().resolve()
        evidence_path = Path(args.evidence_out).expanduser().resolve()
        pdf_path = Path(args.pdf).expanduser().resolve() if args.pdf else None
        if out_path.suffix.lower() != ".pptx":
            raise ValidationError("--out must have a .pptx extension")
        if evidence_path.suffix.lower() != ".json":
            raise ValidationError("--evidence-out must have a .json extension")
        if out_path == evidence_path:
            raise ValidationError("--out and --evidence-out must be different paths")
        if out_path in {plan_path, document_path, pdf_path} or evidence_path in {plan_path, document_path, pdf_path}:
            raise ValidationError("output paths must not overwrite --plan, --document, or --pdf")

        plan = load_json(plan_path, "plan")
        document = load_json(document_path, "document")
        validate_plan_structure(plan)
        sources = load_sources(document)
        validated_slides = validate_semantics(plan, sources)
        if pdf_path:
            verify_against_pdf(pdf_path, validated_slides)
        summary = write_outputs(plan, validated_slides, out_path, evidence_path, pdf_path)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    except ValidationError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"ERROR: file operation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
