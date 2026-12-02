#!/usr/bin/env python3
"""Offline deterministic citation manager with a contract-first two-pass workflow.

Pass 1 writes an incomplete skeleton and normalized material caches. The Agent
places claim-level citations using stable [@entry_id] tokens and writes contract
values. Pass 2 performs strong-match deduplication, first-appearance renumbering,
GB/T 7714 field/punctuation checks, bidirectional consistency checks, and artifact
creation. No network request or external metadata verification is made.

Exit codes: 0 complete or expected first-pass incomplete; 1 fatal failure;
2 blocked required fields or incomplete reuse delivery.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
import subprocess
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bibparse  # noqa: E402
import build_docx  # noqa: E402
import cite_extract  # noqa: E402
import refops  # noqa: E402

LIBRARY_SUFFIXES = {".bib", ".bibtex", ".ris", ".endnote"}
MANUSCRIPT_SUFFIXES = {".md", ".markdown", ".txt", ".text"}
SKIP_NAMES = {"case.json", "case.yaml", "case.yml", "task.md", "result.json", "answers.json", "contract_values.json"}
OFFLINE_NOTE = "Offline internal checks only: no network request was made; DOI, title, authors, and publication metadata were not externally verified."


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
    required = [str(k) for k, spec in raw.items() if not isinstance(spec, dict) or spec.get("required", True) is not False]
    return {str(k): v for k, v in raw.items()}, required


def missing_value(key: str, reason: str, required: bool) -> dict:
    return {"status": "blocked" if required else "incomplete",
            "missing_information": {"field": key, "reason": reason,
                                    "needed_from": "Agent or supplied source material; never invent metadata"}}


def unwrap(value):
    return value.get("value") if isinstance(value, dict) and "value" in value else value


def key_hint(key: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", key.lower())


def find_key(values: dict, hints: tuple[str, ...]) -> str | None:
    for key in values:
        hint = key_hint(key)
        if any(item in hint for item in hints):
            return key
    return None


def as_text(value) -> str | None:
    value = unwrap(value)
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("markdown", "text", "content", "正文"):
            if isinstance(value.get(key), str):
                return value[key]
    return None


def json_is_library(data) -> bool:
    if isinstance(data, list):
        return any(isinstance(x, dict) and bibparse.looks_like_record(x) for x in data[:10])
    if isinstance(data, dict):
        return any(isinstance(data.get(k), list) for k in ("entries", "references", "records", "items", "bibliography")) or bibparse.looks_like_record(data)
    return False


def material_record(path: Path) -> dict:
    rec = {"path": str(path), "name": path.name, "kind": path.suffix.lower().lstrip("."), "sha256": sha(path)}
    try:
        if path.suffix.lower() in MANUSCRIPT_SUFFIXES | LIBRARY_SUFFIXES:
            rec["text"] = path.read_text(encoding="utf-8-sig")
            rec["status"] = "ok"
        elif path.suffix.lower() == ".json":
            rec["data"] = load_json(path, None)
            rec["status"] = "ok" if rec["data"] is not None else "failed"
        else:
            rec["status"] = "unsupported"
    except Exception as exc:
        rec["status"] = "failed"
        rec["error"] = f"{type(exc).__name__}: {exc}"
    return rec


def find_material(input_dir: Path) -> tuple[list[Path], list[Path], list[str]]:
    libraries, manuscripts, notes = [], [], []
    for path in sorted(input_dir.rglob("*")):
        if not path.is_file() or path.name.lower() in SKIP_NAMES:
            continue
        suffix = path.suffix.lower()
        if suffix in LIBRARY_SUFFIXES:
            libraries.append(path)
        elif suffix in MANUSCRIPT_SUFFIXES:
            manuscripts.append(path)
        elif suffix == ".json":
            data = load_json(path, None)
            if data is None:
                notes.append(f"invalid JSON material: {path.name}")
                manuscripts.append(path)
            else:
                (libraries if json_is_library(data) else manuscripts).append(path)
        else:
            notes.append(f"unsupported material retained but not parsed: {path.name}")
    return libraries, manuscripts, notes


def discover(input_dir: Path, work_dir: Path) -> dict:
    libraries, manuscripts, notes = find_material(input_dir)
    refs_path, cites_path = work_dir / "references_normalized.json", work_dir / "citation_sites.json"
    if libraries:
        bibparse.main(["--input"] + [str(p) for p in libraries] + ["--out", str(refs_path)])
    else:
        dump(refs_path, {"status": "failed", "entries": [], "count": 0, "warnings": ["no reference library found"], "files": [], "dedup_hints": []})
    if manuscripts:
        cite_extract.main(["--input"] + [str(p) for p in manuscripts] + ["--out", str(cites_path)])
    else:
        dump(cites_path, {"status": "failed", "style": "unknown", "paragraphs": [], "sentences": [], "markers": [],
                          "counts": {"paragraphs": 0, "sentences": 0, "markers": 0}, "warnings": ["no manuscript found"]})
    return {"libraries": [material_record(p) for p in libraries],
            "manuscripts": [material_record(p) for p in manuscripts], "notes": notes,
            "references_normalized": str(refs_path), "citation_sites": str(cites_path)}


def build_sources(material: dict, references: dict, cites: dict) -> list[dict]:
    sources = []
    for kind, records in (("reference_library", material.get("libraries", [])), ("manuscript", material.get("manuscripts", []))):
        for rec in records:
            sources.append({"source_id": f"{kind}:{rec['name']}", "kind": kind, "material": rec["name"],
                            "sha256": rec["sha256"], "parse_status": rec.get("status")})
    for entry in references.get("entries", []):
        sources.append({"source_id": entry.get("id", ""), "kind": "reference_entry",
                        "material": entry.get("source_locator", ""), "title": entry.get("title", ""),
                        "doi": entry.get("doi", ""), "year": entry.get("year", "")})
    for marker in cites.get("markers", []):
        sources.append({"source_id": marker.get("id", ""), "kind": "citation_marker",
                        "material": marker.get("file", ""), "sentence": marker.get("sentence", ""),
                        "refs": marker.get("refs", []), "quote": marker.get("sentence_text", "")})
    return sources


def apply_operations(values: dict, references: dict, original_text: str) -> tuple[dict, dict]:
    """Apply deterministic operations and replace relevant contract values."""
    updated = dict(values)
    manuscript_key = find_key(updated, ("manuscript", "corrected", "稿件", "正文"))
    supplied_text = as_text(updated.get(manuscript_key)) if manuscript_key else None
    text_for_analysis = supplied_text if supplied_text is not None else original_text
    operations = refops.process(references.get("entries", []), text_for_analysis)
    if manuscript_key and supplied_text is not None:
        raw = updated[manuscript_key]
        unwrapped = unwrap(raw)
        new_text = operations["renumber"]["text"]
        if isinstance(unwrapped, dict) and "markdown" in unwrapped:
            replacement = dict(unwrapped)
            replacement["markdown"] = new_text
        else:
            replacement = new_text
        updated[manuscript_key] = {"value": replacement, "operation": "deterministic_first_appearance_renumbering"} if isinstance(raw, dict) and "value" in raw else replacement
    bibliography_key = find_key(updated, ("bibliograph", "参考文献", "文献表", "referencelist", "references"))
    if bibliography_key:
        updated[bibliography_key] = operations["bibliography"]
    dedup_key = find_key(updated, ("dedup", "去重", "归并"))
    if dedup_key:
        updated[dedup_key] = {"records": operations["dedup"]["dedup_records"],
                              "rejected_candidates": operations["dedup"]["rejected_candidates"],
                              "alias": operations["dedup"]["alias"],
                              "counts": operations["dedup"]["counts"]}
    consistency_key = find_key(updated, ("consistenc", "一致性", "核验", "verification"))
    if consistency_key:
        updated[consistency_key] = {**operations["consistency"],
                                    "number_map": operations["renumber"]["number_map"],
                                    "unresolved_citations": operations["renumber"]["unresolved"],
                                    "gbt7714_field_and_punctuation_checks": operations["bibliography"]["entries"],
                                    "external_verification": "not_performed_offline"}
    return updated, operations


def compose(case: dict, material: dict, references: dict, cites: dict, answers, values: dict,
            task_text: str, reuse: bool, records: list[dict], operations: dict | None) -> dict:
    contract, required = contract_spec(case)
    main, missing = {}, []
    for key in contract:
        value = unwrap(values.get(key)) if reuse and key in values else None
        if value is None or value == "":
            reason = "first-pass skeleton awaiting Agent values" if not reuse else "required output_contract value was not supplied"
            main[key] = missing_value(key, reason, key in required)
            missing.append({"field": key, "required": key in required, **main[key]["missing_information"]})
        else:
            main[key] = value
    ref_status = references.get("status", "failed")
    cite_status = cites.get("status", "ok" if cites.get("sentences") else "failed")
    parse_status = "ok" if ref_status == "ok" and cite_status == "ok" else ("partial" if ref_status != "failed" or cite_status != "failed" else "failed")
    uncertainties = [OFFLINE_NOTE] + material.get("notes", []) + references.get("warnings", []) + cites.get("warnings", [])
    agent_uncertainty = values.get("uncertainty") if reuse else []
    if isinstance(agent_uncertainty, str) and agent_uncertainty.strip():
        uncertainties.append(agent_uncertainty.strip())
    elif isinstance(agent_uncertainty, list):
        uncertainties.extend(str(x) for x in agent_uncertainty if x)
    case_status = "blocked" if reuse and any(x["required"] for x in missing) else "incomplete"
    result = {
        "case_id": str(case.get("case_id") or case.get("id") or "unknown"),
        "status": case_status, "case_status": case_status,
        "parse": {"status": parse_status, "references_status": ref_status, "manuscript_status": cite_status,
                  "reference_entries": references.get("count", 0), "citation_markers": cites.get("counts", {}).get("markers", 0),
                  "sentences": cites.get("counts", {}).get("sentences", 0)},
        "task": task_text, "answers": answers,
        "question_coverage": {"expected": len(case.get("questions") or []) if isinstance(case.get("questions") or [], list) else 1,
                              "answered": len(answers) if isinstance(answers, list) else (1 if answers else 0)},
        "main_result": main, "contract_fields": dict(main),
        "missing_information": missing, "sources": build_sources(material, references, cites),
        "uncertainty": list(dict.fromkeys(str(x) for x in uncertainties if x)),
        "uncertainties": list(dict.fromkeys(str(x) for x in uncertainties if x)),
        "verification": {"mode": "offline_internal_only", "external_metadata_verified": False,
                         "claim_level_human_review_required": True},
        "artifacts": {}, "change_records": records, "generated_at": now(),
    }
    if operations:
        result["offline_operations"] = {"dedup_counts": operations["dedup"]["counts"],
                                        "number_map": operations["renumber"]["number_map"],
                                        "consistency": operations["consistency"],
                                        "gbt7714_missing_information": operations["bibliography"]["missing_information"]}
    for key, value in main.items():
        result[key] = value
    return result


def entries_to_bibtex(entries: list[dict]) -> str:
    lines = []
    for index, entry in enumerate(entries, 1):
        key = re.sub(r"[^A-Za-z0-9_.:/-]", "", str(entry.get("input_key") or f"ref{index}")) or f"ref{index}"
        bibtype = {"conference": "inproceedings", "thesis": "phdthesis", "report": "techreport"}.get(entry.get("entry_type"), entry.get("entry_type") or "misc")
        lines.append(f"@{bibtype}{{{key},")
        authors = " and ".join(p.get("full", "") for p in entry.get("authors", []) if isinstance(p, dict))
        fields = {"author": authors, "title": entry.get("title"), "journal": entry.get("journal"),
                  "year": entry.get("year"), "volume": entry.get("volume"), "number": entry.get("issue"),
                  "pages": entry.get("pages"), "doi": entry.get("doi"), "url": entry.get("url")}
        for name, value in fields.items():
            if value:
                lines.append(f"  {name} = {{{value}}},")
        lines.extend(["}", ""])
    return "\n".join(lines)


def write_csv(path: Path, headers: list[str], rows: list[list]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)


def build_artifacts(output_dir: Path, values: dict, operations: dict, case_id: str) -> dict:
    artifacts = {}
    manuscript_key = find_key(values, ("manuscript", "corrected", "稿件", "正文"))
    manuscript = as_text(values.get(manuscript_key)) if manuscript_key else None
    if manuscript is not None:
        (output_dir / "corrected_manuscript.md").write_text(manuscript, encoding="utf-8")
        build_docx.build_markdown(manuscript, output_dir / "corrected_manuscript.docx")
        artifacts["corrected_manuscript"] = ["corrected_manuscript.md", "corrected_manuscript.docx"]
    entries = operations["bibliography"]["entries"]
    dump(output_dir / "bibliography.json", operations["bibliography"])
    (output_dir / "bibliography.bib").write_text(entries_to_bibtex(entries), encoding="utf-8")
    (output_dir / "bibliography.txt").write_text("\n".join(e["formatted"] for e in entries), encoding="utf-8")
    build_docx.build({"title": "GB/T 7714—2015 参考文献", "meta": [f"case_id: {case_id}", OFFLINE_NOTE],
                      "sections": [{"paragraphs": [e["formatted"] for e in entries]}]}, output_dir / "bibliography.docx")
    artifacts["bibliography"] = ["bibliography.json", "bibliography.bib", "bibliography.txt", "bibliography.docx"]
    dedup_records = operations["dedup"]["dedup_records"]
    write_csv(output_dir / "dedup_records.csv", ["kept_id", "merged_ids", "criterion", "evidence", "reason"],
              [[r["kept_id"], ";".join(r["merged_ids"]), r["basis"]["criterion"], r["basis"].get("evidence", ""), r["reason"]] for r in dedup_records])
    dump(output_dir / "dedup_records.json", operations["dedup"])
    artifacts["dedup_records"] = ["dedup_records.csv", "dedup_records.json"]
    report = operations["consistency"]
    dump(output_dir / "consistency_report.json", report)
    build_docx.build({"title": "正文—参考文献双向一致性报告", "meta": [OFFLINE_NOTE],
                      "sections": [{"heading": "结论", "paragraphs": [report["verdict"], report["scope"]]},
                                   {"heading": "问题", "paragraphs": [json.dumps(x, ensure_ascii=False) for x in report["issues"]] or ["无编号一致性问题"]},
                                   {"heading": "未引用文献", "paragraphs": report["uncited_library_entries"] or ["无"]}]},
                     output_dir / "consistency_report.docx")
    artifacts["consistency_report"] = ["consistency_report.json", "consistency_report.docx"]
    field_rows = []
    for entry in entries:
        for check in entry["field_checks"]:
            field_rows.append([entry["id"], entry.get("number") or "", "field", check["field"], check["status"], check.get("value", "")])
        for check in entry["punctuation_checks"]:
            field_rows.append([entry["id"], entry.get("number") or "", "punctuation", check["check"], check["status"], check.get("expected", "")])
    write_csv(output_dir / "gbt7714_checks.csv", ["entry_id", "number", "check_kind", "check", "status", "value_or_expected"], field_rows)
    write_csv(output_dir / "numbering_map.csv", ["entry_id", "new_number"], [[k, v] for k, v in operations["renumber"]["number_map"].items()])
    artifacts["format_and_numbering_checks"] = ["gbt7714_checks.csv", "numbering_map.csv"]
    return artifacts


def render_previews(output_dir: Path) -> dict:
    binary = shutil.which("soffice") or shutil.which("libreoffice")
    if not binary:
        return {"status": "not-rendered", "reason": "LibreOffice not available; no preview claimed", "pdfs": []}
    preview = output_dir / "preview"
    preview.mkdir(exist_ok=True)
    pdfs, errors = [], []
    for docx in sorted(output_dir.glob("*.docx")):
        try:
            proc = subprocess.run([binary, "--headless", "--convert-to", "pdf", "--outdir", str(preview), str(docx)], capture_output=True, text=True, timeout=90)
            pdf = preview / (docx.stem + ".pdf")
            if proc.returncode == 0 and pdf.is_file() and pdf.stat().st_size:
                pdfs.append(pdf.name)
            else:
                errors.append(f"{docx.name}: exit={proc.returncode}; {proc.stderr.strip()}")
        except Exception as exc:
            errors.append(f"{docx.name}: {type(exc).__name__}: {exc}")
    return {"status": "rendered" if pdfs and not errors else ("partial" if pdfs else "failed"), "pdfs": pdfs, "errors": errors}


def audit(result: dict, operations: dict | None) -> dict:
    missing = result.get("missing_information", [])
    checks = [{"name": "case_id", "status": "pass" if result["case_id"] != "unknown" else "fail"},
              {"name": "output_contract_filled", "status": "pass" if not missing else "fail", "missing": [x["field"] for x in missing]},
              {"name": "parse", "status": "pass" if result["parse"]["status"] == "ok" else "fail"},
              {"name": "bidirectional_consistency", "status": "pass" if operations and operations["consistency"]["verdict"] == "pass" else "fail"},
              {"name": "answers_present", "status": "pass" if result.get("answers") else "warn"},
              {"name": "question_coverage", "status": "pass" if result.get("question_coverage", {}).get("expected", 0) == result.get("question_coverage", {}).get("answered", -1) else "fail"},
              {"name": "artifact_build", "status": "pass" if result.get("artifact_build_status") == "ok" else "fail"},
              {"name": "gbt7714_required_fields", "status": "pass" if operations and not operations["bibliography"]["missing_information"] else "fail"},
              {"name": "gbt7714_punctuation", "status": "pass" if operations and all(check["status"] == "pass" for entry in operations["bibliography"]["entries"] for check in entry["punctuation_checks"]) else "fail"},
              {"name": "sources_present", "status": "pass" if result.get("sources") else "fail"},
              {"name": "offline_verification_disclosure", "status": "pass" if result.get("verification", {}).get("external_metadata_verified") is False else "fail"}]
    failed = [c for c in checks if c["status"] == "fail"]
    return {"schema": "citation-manager/delivery-report/2.0", "status": "complete" if not failed else "incomplete", "checks": checks,
            "source_metadata_missing": operations["bibliography"]["missing_information"] if operations else []}


def failed_result(output_dir: Path, case: dict, exc: Exception, records: list[dict]) -> None:
    contract, required = contract_spec(case)
    main = {key: missing_value(key, "fatal exception prevented value production", key in required) for key in contract}
    fatal_missing = [{"field": key, "required": key in required, **value["missing_information"]} for key, value in main.items()]
    if not fatal_missing:
        fatal_missing = [{"field": "case_execution", "required": True, "reason": "fatal exception prevented execution; input contract was unavailable"}]
    records.append({"at": now(), "step": "fatal_exception", "status": "failed", "error": {"type": type(exc).__name__, "message": str(exc)}})
    result = {"case_id": str(case.get("case_id") or case.get("id") or "unknown"), "status": "failed", "case_status": "failed",
              "parse": {"status": "failed"}, "main_result": main, "contract_fields": dict(main),
              "missing_information": fatal_missing,
              "sources": [], "uncertainty": [OFFLINE_NOTE, f"{type(exc).__name__}: {exc}"], "uncertainties": [OFFLINE_NOTE, str(exc)],
              "verification": {"mode": "offline_internal_only", "external_metadata_verified": False},
              "change_records": records, "error": {"type": type(exc).__name__, "message": str(exc)}, "generated_at": now(), **main}
    dump(output_dir / "result.json", result)
    (output_dir / "fatal_traceback.txt").write_text(traceback.format_exc(), encoding="utf-8")


def run(args) -> int:
    input_dir, output_dir, work_dir = Path(args.input), Path(args.output), Path(args.work)
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    case_path = find_case(input_dir)
    if case_path is None:
        raise FileNotFoundError("no readable /input/case.json; YAML-only input is not supported")
    case = json.loads(case_path.read_text(encoding="utf-8-sig"))
    if not isinstance(case, dict):
        raise ValueError("case.json must contain an object")
    records = [{"at": now(), "step": "case_loaded", "status": "ok", "case_id": case.get("case_id") or case.get("id")}]
    task_path = input_dir / "task.md"
    task_text = task_path.read_text(encoding="utf-8-sig") if task_path.is_file() else ""
    cache = work_dir / "parse.json"
    if args.reuse and cache.is_file():
        cached = load_json(cache, {})
        material = cached.get("material", {})
    else:
        material = discover(input_dir, work_dir)
        dump(cache, {"case_id": case.get("case_id"), "material": material})
    references = load_json(Path(material["references_normalized"]), {"status": "failed", "entries": [], "warnings": ["normalized reference cache unreadable"]})
    cites = load_json(Path(material["citation_sites"]), {"status": "failed", "sentences": [], "markers": [], "counts": {}, "warnings": ["citation cache unreadable"]})
    parse_step_status = "ok" if references.get("status") == "ok" and cites.get("sentences") else ("partial" if references.get("entries") or cites.get("sentences") else "failed")
    records.append({"at": now(), "step": "inputs_parsed", "status": parse_step_status, "references": references.get("count", 0),
                    "citation_markers": cites.get("counts", {}).get("markers", 0)})
    answers = load_json(work_dir / "answers.json", []) if args.reuse else []
    values = load_json(work_dir / "contract_values.json", {}) if args.reuse else {}
    if not isinstance(values, dict):
        raise ValueError("contract_values.json must contain an object")
    operations = None
    if args.reuse:
        for key in contract_spec(case)[0]:
            values.setdefault(key, None)
        original_text = "\n\n".join(rec.get("text", "") for rec in material.get("manuscripts", []) if rec.get("text"))
        values, operations = apply_operations(values, references, original_text)
        for group in (operations["dedup"]["change_records"], operations["renumber"]["change_records"],
                      operations["bibliography"]["change_records"], operations["consistency"]["change_records"]):
            records.extend({"at": now(), "step": "offline_reference_operation", "status": "ok", **item} for item in group)
        citation_changes = load_json(work_dir / "citation_changes.json", [])
        if isinstance(citation_changes, list):
            records.extend({"at": now(), "step": "agent_claim_level_citation_placement", "status": "ok", **change} for change in citation_changes if isinstance(change, dict))
    result = compose(case, material, references, cites, answers, values, task_text, args.reuse, records, operations)
    records.append({"at": now(), "step": "skeleton_written" if not args.reuse else "contract_composed", "status": result["case_status"],
                    "missing_fields": [x["field"] for x in result["missing_information"]]})
    dump(output_dir / "result.json", result)
    if not args.reuse:
        dump(output_dir / "delivery_report.json", {"status": "incomplete", "reason": "first-pass skeleton awaiting Agent values"})
        return 0
    try:
        result["artifacts"] = build_artifacts(output_dir, values, operations, result["case_id"])
        result["artifact_build_status"] = "ok"
        records.append({"at": now(), "step": "editable_artifacts_built", "status": "ok", "artifacts": sorted(result["artifacts"])})
    except Exception as exc:
        result["artifact_build_status"] = "failed"
        result["uncertainty"].append(f"artifact build failed: {type(exc).__name__}: {exc}")
        records.append({"at": now(), "step": "editable_artifacts_built", "status": "failed", "error": str(exc)})
    preview = render_previews(output_dir)
    records.append({"at": now(), "step": "preview_rendering", **preview})
    if preview["status"] in {"rendered", "partial"}:
        result["artifacts"]["preview"] = {"pdfs": preview["pdfs"]}
    result["preview_status"] = preview
    report = audit(result, operations)
    if result["case_status"] != "blocked":
        result["case_status"] = result["status"] = "complete" if report["status"] == "complete" else "incomplete"
    result["delivery"] = {"status": report["status"], "failed_checks": [c["name"] for c in report["checks"] if c["status"] == "fail"]}
    records.append({"at": now(), "step": "delivery_audited", "status": report["status"]})
    result["uncertainties"] = list(result["uncertainty"])
    dump(output_dir / "delivery_report.json", report)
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
    if not isinstance(case, dict):
        case = {}
    records = [{"at": now(), "step": "run_started", "status": "ok"}]
    try:
        return run(args)
    except Exception as exc:
        failed_result(output_dir, case, exc, records)
        print(f"FAILED: {type(exc).__name__}: {exc}; wrote honest failed result.json", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
