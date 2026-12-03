#!/usr/bin/env python3
"""Audit delivery completeness without deleting partial artifacts.

Checks the original output_contract, requested answers, structured parse files,
and (when requested) PPTX/notes/evidence/real-render outputs. The report is part
of the deliverable so missing work is visible rather than silently scored as done.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True


def load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return default


def empty(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def slides_requested(case: dict, task_text: str) -> bool:
    fields = case.get("output_contract") or case.get("output") or {}
    keys = " ".join(fields) if isinstance(fields, dict) else ""
    if re.search(r"pptx?|powerpoint|slides?|deck|presentation|幻灯片|演示文稿|汇报稿", keys, re.I):
        return True
    # Avoid treating the generic conditional "Office/slide outputs ..." as a request.
    return bool(re.search(r"\.pptx\b|幻灯片|演示文稿|制作.{0,12}(PPT|汇报)|生成.{0,12}(PPT|演示)", task_text, re.I))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--result", required=True)
    ap.add_argument("--case", default=None)
    ap.add_argument("--task", default=None)
    ap.add_argument("--output-dir", default=None)
    ap.add_argument("--report", required=True)
    ap.add_argument("--require-slides", action="store_true")
    args = ap.parse_args(argv)

    result_path = Path(args.result).resolve()
    output_dir = Path(args.output_dir).resolve() if args.output_dir else result_path.parent
    result = load(result_path, {})
    case = load(Path(args.case), {}) if args.case else {}
    if not isinstance(case, dict):
        case = {}
    task_text = Path(args.task).read_text(encoding="utf-8-sig") if args.task and Path(args.task).is_file() else ""
    checks = []

    def check(name: str, ok: bool, detail: str, required: bool = True):
        checks.append({"name": name, "status": "pass" if ok else ("fail" if required else "warn"),
                       "required": required, "detail": detail})

    check("case_id", not empty(result.get("case_id")), "case identifier echoed from input")
    check("main_result_object", isinstance(result.get("main_result"), dict), "structured parse result object")
    main_result = result.get("main_result", {}) if isinstance(result.get("main_result"), dict) else {}
    expected_members = ("title", "authors", "abstract", "sections", "tables", "logical_tables",
                        "equations", "references", "figures", "running_heads", "blocks", "markdown")
    absent = [key for key in expected_members if key not in main_result]
    check("structured_members_present", not absent, "missing members: " + (", ".join(absent) or "none"))
    check("body_blocks_nonempty", bool(main_result.get("blocks")), f"blocks={len(main_result.get('blocks', []))}")
    sources = result.get("sources", [])
    source_ids = {s.get("id") for s in sources if isinstance(s, dict)}
    block_ids = {b.get("id") for b in main_result.get("blocks", []) if isinstance(b, dict)}
    check("block_source_coverage", block_ids <= source_ids,
          f"blocks={len(block_ids)} sources={len(source_ids)} missing={sorted(block_ids - source_ids)[:8]}")

    fields = case.get("output_contract") or case.get("output") or {}
    if not isinstance(fields, dict):
        fields = {}
    missing = [key for key in fields if key not in result or empty(result.get(key))]
    check("output_contract_filled", not missing,
          f"filled={len(fields) - len(missing)}/{len(fields)} missing_or_empty={missing}")

    questions = case.get("questions") or case.get("question_list") or []
    if isinstance(questions, dict):
        questions = list(questions.values())
    if isinstance(questions, list) and questions:
        answers = result.get("answers", [])
        check("requested_answers", isinstance(answers, list) and len(answers) >= len(questions),
              f"answers={len(answers) if isinstance(answers, list) else 0} questions={len(questions)}")

    for filename in ("document.json", "document.md", "quality.json"):
        path = output_dir / filename
        check("artifact_" + filename, path.is_file() and path.stat().st_size > 0, filename)
    verification = load(output_dir / "verification.json", {})
    if verification:
        verdict = verification.get("verdict")
        check("source_reread", verdict in ("pass", "pass_ocr_unverified"), f"verdict={verdict}", required=False)

    need_slides = args.require_slides or slides_requested(case, task_text)
    check("slides_requested", need_slides, "whether the case requires an editable presentation", required=False)
    if need_slides:
        pptx = output_dir / "presentation.pptx"
        evidence = load(output_dir / "evidence_map.json", {})
        render = load(output_dir / "preview" / "render_report.json", {})
        check("editable_pptx", pptx.is_file() and pptx.stat().st_size > 0, "presentation.pptx")
        check("slide_evidence_map", bool(evidence.get("evidence")), "claim-to-page evidence records")
        check("native_notes_checked", evidence.get("notes_reopened_and_verified") is True,
              "PPTX notesSlide parts reopened and matched to slides")
        check("real_render", render.get("status") == "success", f"render_status={render.get('status')}")
        pdf = Path(render.get("pdf", "")) if render.get("pdf") else output_dir / "preview" / "presentation.pdf"
        if not pdf.is_absolute():
            pdf = output_dir / pdf
        check("rendered_pdf", pdf.is_file() and pdf.stat().st_size > 0, str(pdf))
        pngs = render.get("pngs", [])
        check("rendered_pngs", bool(pngs) and render.get("pptx_slide_count") == render.get("pdf_page_count"),
              f"pngs={len(pngs)} pptx={render.get('pptx_slide_count')} pdf={render.get('pdf_page_count')}")

    failed = [c for c in checks if c["status"] == "fail"]
    warnings = [c for c in checks if c["status"] == "warn"]
    status = "complete" if not failed else ("failed" if result.get("status") == "failed" else "partial")
    report = {
        "schema": "paper-evidence-slides/delivery-report/1.0",
        "status": status,
        "summary": {"checks": len(checks), "passed": len(checks) - len(failed) - len(warnings),
                    "failed": len(failed), "warnings": len(warnings),
                    "contract_total": len(fields), "contract_missing": missing},
        "checks": checks,
        "limitations": list(result.get("uncertainties", [])),
    }
    report_path = Path(args.report).resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if isinstance(result, dict) and result:
        result["delivery"] = {"status": status, "report": report_path.name,
                              "contract_missing": missing, "failed_checks": [c["name"] for c in failed]}
        if failed and result.get("status") == "success":
            result["status"] = "partial"
        result.setdefault("artifacts", {})["delivery_report"] = report_path.name
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report["summary"] | {"status": status}, ensure_ascii=False, indent=2))
    return 0 if status == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
