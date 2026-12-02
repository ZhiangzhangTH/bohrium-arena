#!/usr/bin/env python3
"""Audit the actual structured-notes contract without upgrading case status."""
from __future__ import annotations

import argparse
import json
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--result", required=True)
    ap.add_argument("--case", default=None)
    ap.add_argument("--task", default=None)
    ap.add_argument("--output-dir", default=None)
    ap.add_argument("--report", required=True)
    args = ap.parse_args(argv)
    result_path = Path(args.result).resolve()
    output_dir = Path(args.output_dir).resolve() if args.output_dir else result_path.parent
    result = load(result_path, {})
    case = load(Path(args.case), {}) if args.case else {}
    if not isinstance(case, dict):
        case = {}
    checks = []

    def check(name: str, ok: bool, detail: str, required: bool = True):
        checks.append({"name": name, "status": "pass" if ok else ("fail" if required else "warn"),
                       "required": required, "detail": detail})

    check("case_id", not empty(result.get("case_id")), "case identifier echoed from input")
    check("status_axes", result.get("status") == result.get("case_status") and
          result.get("case_status") in ("complete", "incomplete", "blocked", "failed") and
          result.get("parse", {}).get("status") in ("ok", "partial", "failed"), "case and parse states are independent")
    main = result.get("main_result", {}) if isinstance(result.get("main_result"), dict) else {}
    check("main_result_object", isinstance(main, dict), "structured notes object")
    check("uncertainty_and_changes", isinstance(result.get("uncertainty"), list) and
          isinstance(result.get("change_records"), list), "required root evidence/boundary fields")

    fields = case.get("output_contract") or case.get("output") or {}
    if isinstance(fields, list):
        fields = {k: "" for k in fields}
    if not isinstance(fields, dict):
        fields = {}
    missing = [k for k in fields if k not in result or empty(result.get(k)) or
               result.get("contract_fields", {}).get(k) != result.get(k)]
    check("output_contract_root_mirror", not missing,
          f"filled_and_mirrored={len(fields) - len(missing)}/{len(fields)} missing_or_not_mirrored={missing}")

    source_sections = main.get("sections") or []
    section_notes = main.get("section_aligned_notes") or []
    expected = [(s.get("id"), s.get("path") or s.get("title")) for s in source_sections if isinstance(s, dict)]
    actual = [(s.get("section_id"), s.get("section")) for s in section_notes if isinstance(s, dict)]
    sec_complete = bool(expected) and actual == expected and len({x[0] for x in actual}) == len(actual) and all(
        any(s.get(k) for k in ("purpose", "method", "result", "conclusion")) and bool(s.get("evidence"))
        for s in section_notes if isinstance(s, dict))
    check("section_one_to_one_in_source_order", sec_complete,
          f"source_sections={len(expected)} notes={len(section_notes)} exact_order={actual == expected}")

    card = main.get("paper_card") or {}
    if not isinstance(card, dict):
        card = {}
    card_missing = [k for k in ("research_question", "data", "method", "conditions", "main_findings", "limitations")
                    if empty(card.get(k))]
    check("paper_card", not card_missing, f"missing_fields={card_missing or 'none'}")

    kps = main.get("knowledge_points") or []
    if not isinstance(kps, list):
        kps = []
    kp_complete = bool(kps) and all(isinstance(k, dict) and k.get("term") and k.get("statement") and k.get("evidence") for k in kps)
    check("knowledge_points_with_anchors", kp_complete, f"points={len(kps)} complete={kp_complete}")

    backlinks = main.get("source_backlinks") or []
    if not isinstance(backlinks, list):
        backlinks = []
    verified = sum(1 for b in backlinks if isinstance(b, dict) and b.get("verified"))
    check("source_backlinks", bool(backlinks) and all(
        isinstance(b, dict) and b.get("note_ref") and b.get("source_id") and b.get("quote") for b in backlinks),
        f"backlinks={len(backlinks)}")
    check("all_quotes_verified", bool(backlinks) and verified == len(backlinks),
          f"verified={verified}/{len(backlinks)}")
    check("sources_nonempty", bool(result.get("sources")), f"sources={len(result.get('sources', []))}")
    check("body_blocks_nonempty", bool(main.get("blocks")), f"blocks={len(main.get('blocks', []))}")

    questions = case.get("questions") or case.get("question_list") or []
    if isinstance(questions, dict):
        questions = list(questions.values())
    if isinstance(questions, list) and questions:
        answers = result.get("answers", [])
        check("requested_answers", isinstance(answers, list) and len(answers) >= len(questions) and
              all(a.get("answer") and a.get("evidence") for a in answers if isinstance(a, dict)),
              f"answers={len(answers) if isinstance(answers, list) else 0} questions={len(questions)}")

    for filename in ("structured_notes.docx", "structured_notes.md", "paper_card.json", "document.json", "document.md"):
        path = output_dir / filename
        check("artifact_" + filename, path.is_file() and path.stat().st_size > 0, filename)
    render = load(output_dir / "preview" / "render_report.json", {})
    if render.get("status") == "success":
        check("real_render", True, f"renderer={render.get('renderer')}")
    else:
        check("real_render", False, f"render_status={render.get('status')} ({render.get('reason', '')})", required=False)

    failed = [c for c in checks if c["status"] == "fail"]
    warnings = [c for c in checks if c["status"] == "warn"]
    status = result.get("case_status", "failed")
    if failed and status == "complete":
        status = "incomplete"
    report = {"schema": "paper-structured-notes/delivery-report/2.0", "status": status,
              "summary": {"checks": len(checks), "passed": len(checks) - len(failed) - len(warnings),
                          "failed": len(failed), "warnings": len(warnings), "contract_total": len(fields),
                          "contract_missing_or_not_mirrored": missing},
              "checks": checks, "limitations": list(result.get("uncertainty", result.get("uncertainties", [])))}
    report_path = Path(args.report).resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if isinstance(result, dict) and result:
        if failed and result.get("case_status") == "complete":
            info = result.setdefault("missing_information", {"count": 0, "items": []})
            info.setdefault("items", []).append({"field": "delivery_audit", "reason": "required delivery checks failed",
                                                 "required": True, "blocking": False,
                                                 "action": "inspect delivery_report.json and repair the failed checks"})
            info["count"] = len(info["items"])
            result["status"] = result["case_status"] = "incomplete"
        result["delivery"] = {"status": result.get("case_status"), "report": report_path.name,
                              "contract_missing": missing, "failed_checks": [c["name"] for c in failed]}
        result.setdefault("artifacts", {})["delivery_report"] = report_path.name
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report["summary"] | {"status": status}, ensure_ascii=False, indent=2))
    return 0 if status == "complete" and not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
