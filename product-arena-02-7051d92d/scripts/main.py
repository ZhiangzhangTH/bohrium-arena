#!/usr/bin/env python3
"""Contract-first, two-pass academic polishing kernel.

Pass 1 parses TXT/Markdown/JSON/LaTeX and DOCX content units, then writes an
incomplete contract-complete skeleton. The Agent writes answers.json and
contract_values.json. Pass 2 (--reuse) composes artifacts, audits every sentence,
checks semantic conservation, and emits DOCX content-unit differences.

Exit codes: 0 complete or expected first-pass incomplete; 1 fatal failure;
2 blocked required fields or incomplete reuse delivery.
"""
from __future__ import annotations

import argparse
import csv
import difflib
import hashlib
import json
import re
import sys
import traceback
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".json", ".xml", ".csv", ".bib", ".ris", ".tex"}
BINARY_SUFFIXES = {".pdf", ".doc", ".ppt", ".pptx", ".xls", ".xlsx"}
EDIT_TYPES = {"grammar", "terminology", "register", "clarity", "other", "unchanged"}
SKIP_NAMES = {"case.json", "case.yaml", "case.yml", "task.md"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return default


def find_case(input_dir: Path) -> Path | None:
    path = input_dir / "case.json"
    return path if path.is_file() else None


def contract_spec(case: dict) -> tuple[dict, list[str]]:
    raw = case.get("output_contract") or {}
    if isinstance(raw, list):
        return {str(k): {} for k in raw}, [str(k) for k in raw]
    if not isinstance(raw, dict):
        return {}, []
    required = []
    for key, spec in raw.items():
        if not isinstance(spec, dict) or spec.get("required", True) is not False:
            required.append(str(key))
    return {str(k): v for k, v in raw.items()}, required


def missing_value(key: str, reason: str, required: bool = True) -> dict:
    return {
        "status": "blocked" if required else "incomplete",
        "missing_information": {
            "field": key,
            "reason": reason,
            "needed_from": "Agent or source material; do not invent a value",
        },
    }


def is_missing(value) -> bool:
    return isinstance(value, dict) and isinstance(value.get("missing_information"), dict)


def unwrap(value):
    return value.get("value") if isinstance(value, dict) and "value" in value else value


def find_value(values: dict, hints: tuple[str, ...]):
    for key, value in values.items():
        normalized = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", key.lower())
        if any(h in normalized for h in hints):
            return unwrap(value)
    return None


# Protected expressions are compared as ordered token lists, not merely counts.
NUMBER = re.compile(r"(?<![A-Za-z_])[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][-+]?\d+)?")
UNIT = re.compile(
    r"(?<![A-Za-zµμ])(?:%|‰|ppm|ppb|ppt|mg|µg|μg|kg|g|mL|ml|µL|μL|L|mol|mmol|mM|µM|μM|nM|"
    r"°C|℃|kPa|MPa|GPa|Pa|bar|atm|Torr|mmHg|min|hr|Hz|kHz|MHz|GHz|mV|V|mA|A|"
    r"kW|W|kJ|J|keV|MeV|GeV|eV|nm|µm|μm|mm|cm|km|m|s|h|d)\b")
CITATION = re.compile(r"\[(?:\d+(?:\s*[,，、\-–]\s*\d+)*)\]|\([^()]*?\b(?:1[89]\d{2}|20\d{2})[a-z]?\)")
FIGREF = re.compile(r"(?:Fig\.?|Figure|Table|Tab\.?|Eq\.?|Equation|Scheme|Panel|图|表)\s*\d+[a-zA-Z]?(?:\s*\([a-zA-Z0-9]+\))?", re.I)
NEGATION = re.compile(r"\b(?:not|no|never|neither|nor|without|unless|cannot|can't|none)\b|不|无|未|非|除非|并非|没有", re.I)
QUANTIFIER = re.compile(r"\b(?:all|most|some|few|each|every|any|many|several|both|either)\b|全部|所有|多数|部分|少数|任何|每|各|若干", re.I)
MODALITY = re.compile(r"\b(?:may|might|could|should|must|can|will|would|shall)\b|可能|或许|应当|应该|必须|可以|会|须", re.I)
HEDGE = re.compile(r"\b(?:approximately|about|around|roughly|up\s+to|at\s+least|at\s+most|almost|nearly|only|solely|primarily|mainly|mostly|partly|possibly|likely|unlikely|probably|potentially|presumably|suggest(?:s|ed)?|indicate(?:s|d)?|consistent\s+with|associated\s+with|correlat\w*)\b|大约|约|左右|以上|以下|至少|至多|几乎|仅|主要|可能|提示|表明|相关", re.I)
CAUSALITY = re.compile(r"\b(?:cause[sd]?|causing|lead[s]?\s+to|led\s+to|due\s+to|result(?:s|ed)?\s+in|associat\w+|correlat\w+)\b|导致|引起|归因于|由于|相关|关联", re.I)
_ABBR = re.compile(r"\b(?:e\.g\.|i\.e\.|et\s+al\.|vs\.|etc\.|cf\.|fig\.|eq\.|approx\.|ref\.|dr\.)", re.I)


def split_sentences(text: str) -> list[str]:
    text = text.strip()
    if not text:
        return []
    protected = _ABBR.sub(lambda m: m.group(0).replace(".", "\0"), text)
    parts = re.split(r"(?<=[.!?。！？])(?:\s+|(?=[A-Z\u4e00-\u9fff]))", protected)
    return [p.replace("\0", ".").strip() for p in parts if p.replace("\0", ".").strip()]


def protected_tokens(text: str) -> dict[str, list[str]]:
    return {
        "numbers": NUMBER.findall(text),
        "units": UNIT.findall(text),
        "citations": CITATION.findall(text),
        "figure_table_refs": FIGREF.findall(text),
        "negation": NEGATION.findall(text),
        "quantifiers": QUANTIFIER.findall(text),
        "modality": MODALITY.findall(text),
        "hedges_and_limits": HEDGE.findall(text),
        "causality": CAUSALITY.findall(text),
    }


def extract_json_segments(data, prefix: str = "") -> list[tuple[str, str]]:
    segments: list[tuple[str, str]] = []
    if isinstance(data, dict):
        for key, value in data.items():
            label = f"{prefix}.{key}" if prefix else str(key)
            segments.extend(extract_json_segments(value, label))
    elif isinstance(data, list):
        for i, value in enumerate(data):
            segments.extend(extract_json_segments(value, f"{prefix}[{i}]"))
    elif isinstance(data, str) and data.strip():
        segments.append((prefix or "text", data))
    return segments


def iter_docx_blocks(doc):
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            yield "paragraph", Paragraph(child, doc)
        elif isinstance(child, CT_Tbl):
            yield "table", Table(child, doc)


def ingest_docx(path: Path) -> tuple[list[str], list[str]]:
    from docx import Document
    doc = Document(str(path))
    units, labels = [], []
    for kind, block in iter_docx_blocks(doc):
        if kind == "paragraph":
            if block.text.strip():
                units.append(block.text)
                labels.append("paragraph")
        else:
            for ri, row in enumerate(block.rows, 1):
                text = "\t".join(cell.text for cell in row.cells).strip()
                if text:
                    units.append(text)
                    labels.append(f"table_row_{ri}")
    return units, labels


def ingest(path: Path) -> dict:
    rec = {"path": str(path), "name": path.name, "kind": path.suffix.lower().lstrip("."),
           "sha256": sha(path), "parsed": False, "content_units": [], "sentences": [],
           "encoding_issues": "", "error": ""}
    try:
        if path.suffix.lower() == ".docx":
            paragraphs, labels = ingest_docx(path)
        else:
            raw = path.read_text(encoding="utf-8-sig")
            if path.suffix.lower() == ".json":
                data = json.loads(raw)
                pairs = extract_json_segments(data)
                paragraphs = [f"[{label}] {text}" for label, text in pairs]
            else:
                paragraphs = [line.strip() for line in raw.splitlines() if line.strip()]
            labels = ["paragraph"] * len(paragraphs)
        for i, (text, label) in enumerate(zip(paragraphs, labels), 1):
            uid = f"{path.name}#u{i}"
            rec["content_units"].append({"id": uid, "index": i, "kind": label, "text": text})
            for si, sentence in enumerate(split_sentences(text), 1):
                rec["sentences"].append({"id": f"{uid}#s{si}", "unit_id": uid,
                                         "text": sentence, "protected": protected_tokens(sentence)})
        rec["parsed"] = True
        rec["text"] = "\n".join(paragraphs)
    except UnicodeDecodeError as exc:
        rec["error"] = f"UTF-8 decode failed; original encoding requires confirmation: {exc}"
        rec["encoding_issues"] = rec["error"]
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        rec["error"] = f"{type(exc).__name__}: {exc}"
    except Exception as exc:  # python-docx/package failures remain explicit
        rec["error"] = f"{type(exc).__name__}: {exc}"
    return rec


def discover(input_dir: Path) -> tuple[list[dict], list[str]]:
    material, notes = [], []
    for path in sorted(input_dir.rglob("*")):
        if not path.is_file() or path.name.lower() in SKIP_NAMES:
            continue
        suffix = path.suffix.lower()
        if suffix in TEXT_SUFFIXES or suffix == ".docx":
            material.append(ingest(path))
        elif suffix in BINARY_SUFFIXES:
            notes.append(f"unsupported input retained but not parsed: {path.name}")
    return material, notes


def build_sources(material: list[dict]) -> list[dict]:
    sources = []
    for rec in material:
        sources.append({"source_id": f"file:{rec['name']}", "kind": "material",
                        "material": rec["name"], "sha256": rec["sha256"]})
        for sent in rec.get("sentences", []):
            sources.append({"source_id": sent["id"], "kind": "sentence",
                            "material": rec["name"], "unit_id": sent["unit_id"],
                            "quote": sent["text"]})
    return sources


def revision_index(values: dict) -> list[dict]:
    value = find_value(values, ("revision", "修改", "beforeafter", "editlog", "changelog"))
    if isinstance(value, dict):
        value = value.get("records") or value.get("items") or value.get("changes") or []
    return value if isinstance(value, list) else []


def validate_revisions(material: list[dict], values: dict) -> tuple[list[dict], list[dict]]:
    expected = {s["id"]: s for m in material for s in m.get("sentences", [])}
    records = revision_index(values)
    indexed = {}
    problems = []
    for i, row in enumerate(records, 1):
        if not isinstance(row, dict):
            problems.append({"code": "revision_not_object", "record_index": i})
            continue
        sid = str(row.get("source_id") or row.get("sentence_id") or "")
        if sid in indexed:
            problems.append({"code": "duplicate_source_id", "source_id": sid})
        indexed[sid] = row
        for field in ("before", "after", "type", "reason"):
            if field not in row or row[field] is None or (field != "before" and str(row[field]).strip() == ""):
                problems.append({"code": "revision_field_missing", "source_id": sid, "field": field})
        if row.get("type") not in EDIT_TYPES:
            problems.append({"code": "invalid_edit_type", "source_id": sid, "value": row.get("type")})
        if sid in expected and row.get("before") != expected[sid]["text"]:
            problems.append({"code": "before_not_verbatim", "source_id": sid})
    for sid in expected:
        if sid not in indexed:
            problems.append({"code": "sentence_not_accounted", "source_id": sid})
    for sid in indexed:
        if sid not in expected:
            problems.append({"code": "unknown_source_id", "source_id": sid})
    return records, problems


def conservation_audit(material: list[dict], records: list[dict]) -> dict:
    expected = {s["id"]: s for m in material for s in m.get("sentences", [])}
    checks, violations = [], []
    for row in records:
        if not isinstance(row, dict):
            continue
        sid = str(row.get("source_id") or row.get("sentence_id") or "")
        if sid not in expected or "after" not in row:
            continue
        before, after = expected[sid]["text"], str(row["after"])
        b, a = protected_tokens(before), protected_tokens(after)
        differences = []
        for category in b:
            if b[category] != a[category]:
                item = {"source_id": sid, "category": category,
                        "before": b[category], "after": a[category]}
                differences.append(item)
                violations.append(item)
        checks.append({"source_id": sid, "status": "pass" if not differences else "fail",
                       "differences": differences})
    return {"method": "ordered exact protected-token comparison; scope and scientific meaning still require human review",
            "status": "pass" if not violations else "fail", "checks": checks, "violations": violations}


def polished_text_audit(values: dict, records: list[dict]) -> dict:
    polished = find_value(values, ("polish", "润色", "revisedtext", "改写后", "修改后"))
    problems = []
    if not isinstance(polished, str) or not polished.strip():
        return {"status": "fail", "problems": [{"code": "complete_polished_text_missing"}]}
    for row in records:
        if not isinstance(row, dict):
            continue
        sid = str(row.get("source_id") or row.get("sentence_id") or "")
        after = row.get("after")
        if not isinstance(after, str) or not after.strip():
            problems.append({"code": "empty_after", "source_id": sid})
        elif after not in polished:
            problems.append({"code": "after_absent_from_complete_text", "source_id": sid})
    return {"status": "pass" if not problems else "fail", "problems": problems}


def content_diff(material: list[dict], values: dict) -> list[dict]:
    originals = [u for m in material for u in m.get("content_units", [])]
    polished_units = find_value(values, ("polishedunits", "contentunits", "内容单元"))
    by_id = {}
    if isinstance(polished_units, list):
        by_id = {str(x.get("source_id")): str(x.get("text", "")) for x in polished_units if isinstance(x, dict)}
    polished = find_value(values, ("polish", "润色", "revisedtext", "改写后", "修改后"))
    lines = [x.strip() for x in polished.splitlines() if x.strip()] if isinstance(polished, str) else []
    seq = difflib.SequenceMatcher(a=[u["text"] for u in originals], b=lines, autojunk=False)
    aligned: dict[int, str] = {}
    for tag, i1, i2, j1, j2 in seq.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                aligned[i1 + offset] = lines[j1 + offset]
        elif tag == "replace" and i2 - i1 == j2 - j1:
            for offset in range(i2 - i1):
                aligned[i1 + offset] = lines[j1 + offset]
    rev_by_unit = {}
    for row in revision_index(values):
        if isinstance(row, dict):
            sid = str(row.get("source_id") or row.get("sentence_id") or "")
            rev_by_unit.setdefault(sid.rsplit("#s", 1)[0], []).append(row)
    rows = []
    for i, unit in enumerate(originals):
        after = by_id.get(unit["id"], aligned.get(i, ""))
        linked = rev_by_unit.get(unit["id"], [])
        rows.append({"source_id": unit["id"], "unit_kind": unit["kind"],
                     "before": unit["text"], "after": after,
                     "change": "unchanged" if before_eq(unit["text"], after) else ("deleted" if not after else "modified"),
                     "types": [r.get("type", "") for r in linked],
                     "reasons": [r.get("reason", "") for r in linked]})
    return rows


def before_eq(before: str, after: str) -> bool:
    return before == after


def build_artifacts(output_dir: Path, values: dict, result: dict, material: list[dict]) -> dict:
    import build_docx
    artifacts = {}
    polished = find_value(values, ("polish", "润色", "revisedtext", "改写后", "修改后"))
    if isinstance(polished, str) and polished.strip():
        (output_dir / "polished.md").write_text(polished, encoding="utf-8")
        artifacts["polished_markdown"] = "polished.md"
        build_docx.build({"title": "Polished manuscript",
                          "meta": [f"case_id: {result['case_id']}"],
                          "sections": build_polished_sections(polished)}, output_dir / "polished.docx")
        artifacts["polished_docx"] = "polished.docx"
    records = revision_index(values)
    if records:
        rows = [[str(r.get("source_id") or r.get("sentence_id") or ""), str(r.get("before") or ""),
                 str(r.get("after") or ""), str(r.get("type") or ""), str(r.get("reason") or "")]
                for r in records if isinstance(r, dict)]
        with (output_dir / "revision_log.csv").open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(["source_id", "before", "after", "type", "reason"])
            writer.writerows(rows)
        artifacts["revision_log_csv"] = "revision_log.csv"
        build_docx.build({"title": "Sentence-level revision log", "sections": [{"table": {
            "headers": ["source_id", "before", "after", "type", "reason"], "rows": rows}}]},
            output_dir / "revision_log.docx")
        artifacts["revision_log_docx"] = "revision_log.docx"
    diff = content_diff(material, values)
    dump(output_dir / "docx_content_diff.json", {"method": "source content units aligned with polished units; sentence records supply types/reasons", "units": diff})
    with (output_dir / "docx_content_diff.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(["source_id", "unit_kind", "before", "after", "change", "types", "reasons"])
        for row in diff:
            writer.writerow([row["source_id"], row["unit_kind"], row["before"], row["after"], row["change"],
                             ";".join(row["types"]), " | ".join(row["reasons"])])
    artifacts["docx_content_diff_json"] = "docx_content_diff.json"
    artifacts["docx_content_diff_csv"] = "docx_content_diff.csv"
    if any(m["kind"] == "docx" for m in material):
        build_docx.build({"title": "DOCX content-unit diff", "sections": [{"table": {
            "headers": ["source_id", "before", "after", "change"],
            "rows": [[r["source_id"], r["before"], r["after"], r["change"]] for r in diff]}}]},
            output_dir / "docx_content_diff.docx")
        artifacts["docx_content_diff_docx"] = "docx_content_diff.docx"
    return artifacts


def build_polished_sections(text: str) -> list[dict]:
    sections, current = [], None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = re.match(r"^(#{1,4})\s+(.*)$", line)
        if match:
            current = {"heading": match.group(2), "paragraphs": []}
            sections.append(current)
        else:
            if current is None:
                current = {"heading": "", "paragraphs": []}
                sections.append(current)
            current["paragraphs"].append(line)
    return sections


def compose(case: dict, material: list[dict], notes: list[str], answers, values: dict,
            task_text: str, reuse: bool, records: list[dict]) -> dict:
    contract, required = contract_spec(case)
    main = {}
    missing = []
    for key in contract:
        supplied = unwrap(values.get(key)) if reuse else None
        if not reuse or key not in values or supplied is None or supplied == "":
            main[key] = missing_value(key, "awaiting Agent value in first pass" if not reuse else "required contract value was not supplied", key in required)
        else:
            main[key] = supplied
        if is_missing(main[key]):
            missing.append({"field": key, "required": key in required, **main[key]["missing_information"]})
    uncertainties = [f"{m['name']}: {m['error']}" for m in material if m.get("error")] + notes
    agent_uncertainty = values.get("uncertainty") if reuse else []
    if isinstance(agent_uncertainty, str) and agent_uncertainty.strip():
        uncertainties.append(agent_uncertainty.strip())
    elif isinstance(agent_uncertainty, list):
        uncertainties.extend(str(x) for x in agent_uncertainty if x)
    parsed = [m for m in material if m.get("parsed")]
    parse_status = "ok" if parsed and len(parsed) == len(material) else ("partial" if parsed else "failed")
    required_missing = [x["field"] for x in missing if x["required"]]
    if reuse and required_missing:
        case_status = "blocked"
    else:
        case_status = "incomplete"
    result = {
        "case_id": str(case.get("case_id") or case.get("id") or "unknown"),
        "status": case_status,
        "case_status": case_status,
        "parse": {"status": parse_status, "materials_total": len(material), "materials_parsed": len(parsed),
                  "content_units": sum(len(m.get("content_units", [])) for m in material),
                  "sentences": sum(len(m.get("sentences", [])) for m in material), "notes": notes},
        "task": task_text,
        "answers": answers,
        "question_coverage": {"expected": len(case.get("questions") or []) if isinstance(case.get("questions") or [], list) else 1,
                              "answered": len(answers) if isinstance(answers, list) else (1 if answers else 0)},
        "main_result": main,
        "contract_fields": dict(main),
        "missing_information": missing,
        "sources": build_sources(material),
        "uncertainty": list(dict.fromkeys(uncertainties)),
        "uncertainties": list(dict.fromkeys(uncertainties)),
        "artifacts": {},
        "change_records": records,
        "generated_at": now(),
        "preview_status": "not-rendered; use an available real Office renderer and record its actual result",
    }
    for key, value in main.items():
        result[key] = value
    return result


def failed_result(output_dir: Path, case: dict, exc: Exception, records: list[dict]) -> None:
    contract, required = contract_spec(case)
    main = {key: missing_value(key, "fatal exception prevented value production", key in required) for key in contract}
    case_id = str(case.get("case_id") or case.get("id") or "unknown")
    fatal_missing = [{"field": key, "required": key in required, **value["missing_information"]} for key, value in main.items()]
    if not fatal_missing:
        fatal_missing = [{"field": "case_execution", "required": True, "reason": "fatal exception prevented execution; input contract was unavailable"}]
    records.append({"at": now(), "step": "fatal_exception", "status": "failed",
                    "error": {"type": type(exc).__name__, "message": str(exc)}})
    result = {"case_id": case_id or "unknown", "status": "failed", "case_status": "failed",
              "parse": {"status": "failed"}, "main_result": main, "contract_fields": dict(main),
              "sources": [], "uncertainty": [f"{type(exc).__name__}: {str(exc)}"],
              "uncertainties": [f"{type(exc).__name__}: {str(exc)}"],
              "missing_information": fatal_missing,
              "change_records": records, "error": {"type": type(exc).__name__, "message": str(exc)},
              "generated_at": now(), **main}
    dump(output_dir / "result.json", result)
    (output_dir / "fatal_traceback.txt").write_text(traceback.format_exc(), encoding="utf-8")


def audit(result: dict, output_dir: Path) -> dict:
    checks = [
        {"name": "case_id", "status": "pass" if result.get("case_id") not in ("", "unknown") else "fail"},
        {"name": "contract_missing", "status": "pass" if not result.get("missing_information") else "fail"},
        {"name": "sentence_coverage", "status": "pass" if not result.get("revision_validation", {}).get("problems") else "fail"},
        {"name": "semantic_conservation", "status": "pass" if result.get("conservation", {}).get("status") == "pass" else "fail"},
        {"name": "complete_polished_text", "status": "pass" if result.get("polished_text_audit", {}).get("status") == "pass" else "fail"},
        {"name": "artifact_build", "status": "pass" if result.get("artifact_build_status") == "ok" else "fail"},
        {"name": "answers_present", "status": "pass" if isinstance(result.get("answers"), (list, dict)) and result.get("answers") else "warn"},
        {"name": "question_coverage", "status": "pass" if result.get("question_coverage", {}).get("expected", 0) == result.get("question_coverage", {}).get("answered", -1) else "fail"},
        {"name": "sources_present", "status": "pass" if result.get("sources") else "fail"},
    ]
    failed = [c for c in checks if c["status"] == "fail"]
    report = {"schema": "academic-polisher/delivery-report/2.0",
              "status": "complete" if not failed else "incomplete",
              "checks": checks,
              "limitations": result.get("uncertainty", [])}
    dump(output_dir / "delivery_report.json", report)
    return report


def run(args) -> int:
    input_dir, output_dir, work_dir = Path(args.input), Path(args.output), Path(args.work)
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    records = []
    case_path = find_case(input_dir)
    if case_path is None:
        raise FileNotFoundError("no readable /input/case.json; YAML-only input is not supported")
    case = json.loads(case_path.read_text(encoding="utf-8-sig"))
    if not isinstance(case, dict):
        raise ValueError("case.json must contain an object")
    records.append({"at": now(), "step": "case_loaded", "status": "ok", "case_id": case.get("case_id") or case.get("id")})
    task_path = input_dir / "task.md"
    task_text = task_path.read_text(encoding="utf-8-sig") if task_path.is_file() else ""
    cache = work_dir / "parse.json"
    if args.reuse and cache.is_file():
        cached = load_json(cache, {})
        material, notes = cached.get("material", []), cached.get("notes", [])
    else:
        material, notes = discover(input_dir)
        dump(cache, {"case_id": case.get("case_id"), "material": material, "notes": notes})
    records.append({"at": now(), "step": "material_parsed",
                    "status": "ok" if material and all(m.get("parsed", False) for m in material) else ("partial" if any(m.get("parsed", False) for m in material) else "failed"),
                    "materials": len(material), "parse_errors": sum(not m.get("parsed", False) for m in material)})
    answers = load_json(work_dir / "answers.json", []) if args.reuse else []
    values = load_json(work_dir / "contract_values.json", {}) if args.reuse else {}
    if not isinstance(values, dict):
        raise ValueError("contract_values.json must contain an object")
    if args.reuse:
        records.append({"at": now(), "step": "agent_values_loaded", "status": "ok",
                        "contract_values": len(values)})
    result = compose(case, material, notes, answers, values, task_text, args.reuse, records)
    records.append({"at": now(), "step": "skeleton_written" if not args.reuse else "contract_composed",
                    "status": result["case_status"], "missing_fields": [x["field"] for x in result["missing_information"]]})
    dump(output_dir / "result.json", result)
    if not args.reuse:
        dump(output_dir / "delivery_report.json", {"status": "incomplete", "reason": "first-pass skeleton awaiting Agent values"})
        return 0
    revisions, problems = validate_revisions(material, values)
    result["revision_validation"] = {"expected_sentences": sum(len(m.get("sentences", [])) for m in material),
                                     "records": len(revisions), "problems": problems}
    result["conservation"] = conservation_audit(material, revisions)
    result["polished_text_audit"] = polished_text_audit(values, revisions)
    records.append({"at": now(), "step": "sentence_and_conservation_audit",
                    "status": "ok" if not problems and result["conservation"]["status"] == "pass" and result["polished_text_audit"]["status"] == "pass" else "failed",
                    "revision_problems": len(problems), "conservation_violations": len(result["conservation"]["violations"])})
    try:
        result["artifacts"] = build_artifacts(output_dir, values, result, material)
        result["artifact_build_status"] = "ok"
        records.append({"at": now(), "step": "editable_artifacts_built", "status": "ok",
                        "artifacts": sorted(result["artifacts"])})
    except Exception as exc:
        result["artifact_build_status"] = "failed"
        result["uncertainty"].append(f"artifact build failed: {type(exc).__name__}: {exc}")
        result["uncertainties"] = list(result["uncertainty"])
        records.append({"at": now(), "step": "editable_artifacts_built", "status": "failed",
                        "error": {"type": type(exc).__name__, "message": str(exc)}})
    report = audit(result, output_dir)
    if result["case_status"] != "blocked":
        result["case_status"] = result["status"] = "complete" if report["status"] == "complete" and result["parse"]["status"] == "ok" else "incomplete"
    result["delivery"] = {"status": report["status"], "failed_checks": [c["name"] for c in report["checks"] if c["status"] == "fail"]}
    records.append({"at": now(), "step": "delivery_audited", "status": report["status"]})
    dump(output_dir / "document.json", {"material": material})
    dump(output_dir / "result.json", result)
    return 0 if result["case_status"] == "complete" else 2


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    parser.add_argument("--reuse", action="store_true")
    args = parser.parse_args(argv)
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    case = load_json(Path(args.input) / "case.json", {})
    case_id = str(case.get("case_id") or case.get("id") or "unknown") if isinstance(case, dict) else "unknown"
    records = [{"at": now(), "step": "run_started", "status": "ok"}]
    try:
        return run(args)
    except Exception as exc:
        failed_result(output_dir, case if isinstance(case, dict) else {}, exc, records)
        print(f"FAILED: {type(exc).__name__}: {exc}; wrote honest failed result.json", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
