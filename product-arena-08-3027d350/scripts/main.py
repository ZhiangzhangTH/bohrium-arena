#!/usr/bin/env python3
"""Complete delivery workflow: discover -> parse -> verify -> compose -> optional slides -> audit.

Default harness:
    python /skills/weekly-skill/scripts/main.py
Second pass after the Agent writes answers/contract values/slide plan:
    python /skills/weekly-skill/scripts/main.py --reuse-parse

A contract-shaped incomplete result is written before parsing. Handled failures keep
all useful artifacts and an honest case status instead of discarding partial work.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import compose_result  # noqa: E402
import parse_pdf  # noqa: E402
import verify  # noqa: E402

PDF_KEYS = ("pdf", "pdf_path", "file", "path", "input", "material", "materials", "document")
CASE_KEYS = ("case_id", "id", "caseId", "task_id")


def load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {} if default is None else default


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def pdf_candidate(raw, base: Path) -> Path | None:
    if isinstance(raw, str) and raw.lower().endswith(".pdf"):
        p = Path(raw)
        return p if p.is_absolute() else base / raw
    if isinstance(raw, list):
        for item in raw:
            p = pdf_candidate(item, base)
            if p:
                return p
    if isinstance(raw, dict):
        for key in PDF_KEYS:
            if key in raw:
                p = pdf_candidate(raw[key], base)
                if p:
                    return p
    return None


def discover(input_dir: Path) -> tuple[dict, Path | None, Path | None, list[str]]:
    notes: list[str] = []
    case_path = next((input_dir / name for name in ("case.json", "input/case.json", "task.json")
                      if (input_dir / name).is_file()), None)
    if case_path is None:
        for p in sorted(input_dir.rglob("*.json")):
            data = load_json(p, {})
            if isinstance(data, dict) and any(k in data for k in CASE_KEYS):
                case_path = p
                notes.append(f"case file inferred: {p.name}")
                break
    case = load_json(case_path, {}) if case_path else {}
    if not isinstance(case, dict):
        case = {}
    chosen = None
    for key in PDF_KEYS:
        if key in case:
            p = pdf_candidate(case[key], input_dir)
            if p and p.is_file():
                chosen = p
                break
    pdfs = sorted(input_dir.rglob("*.pdf"))
    if chosen is None and pdfs:
        primary = [p for p in pdfs if not any(x in p.stem.lower() for x in ("supp", "appendix", "supporting"))]
        chosen = max(primary or pdfs, key=lambda p: p.stat().st_size)
    if chosen and len(pdfs) > 1:
        notes.append(f"{len(pdfs)} PDFs found; parsed {chosen.name}; other PDFs were not merged")
    return case, chosen, case_path, notes


def safe_write(path: Path, payload: dict) -> bool:
    if "case_status" in payload:
        payload["status"] = payload["case_status"]
    if "uncertainties" in payload:
        payload["uncertainty"] = payload["uncertainties"]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        return True
    except OSError as exc:
        print(f"WARN: cannot write {path}: {exc}", file=sys.stderr)
        return False


def partial_result(out: Path, case_id: str, case: dict) -> None:
    fields = case.get("output_contract") or case.get("output") or {}
    if not isinstance(fields, dict):
        fields = {}
    payload = {
        "case_id": case_id,
        "status": "incomplete",
        "case_status": "incomplete",
        "parse": {"status": "partial", "phase": "initialized"},
        "task": case.get("task") or case.get("instruction") or "document parsing",
        "answers": [],
        "main_result": {"title": "", "authors": [], "abstract": "", "sections": [], "tables": [],
                        "logical_tables": [], "equations": [], "references": [], "figures": [],
                        "running_heads": [], "blocks": [], "markdown": ""},
        "quality": {"pages": 0, "order_violations": 0},
        "sources": [], "uncertainties": ["processing in progress; this incomplete file will be replaced"],
        "uncertainty": ["processing in progress; this incomplete file will be replaced"],
        "missing_information": [],
        "artifacts": {}, "runtime_seconds": 0.0,
        "change_records": [{"event": "partial_result_initialized", "at": now()}],
    }
    for key, descriptor in fields.items():
        if key not in payload:
            payload[key] = compose_result.empty_value(descriptor)
    safe_write(out, payload)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def update_result(path: Path, **updates) -> dict:
    payload = load_json(path, {})
    if not isinstance(payload, dict):
        payload = {}
    payload.update(updates)
    safe_write(path, payload)
    return payload


def add_event(payload: dict, event: str, **detail) -> None:
    payload.setdefault("change_records", []).append({"event": event, "at": now(), **detail})


def run(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--pdf", default=None)
    ap.add_argument("--ocr", choices=["auto", "never", "force"], default="auto")
    ap.add_argument("--pages", type=int, default=None)
    ap.add_argument("--overlay", action="store_true")
    ap.add_argument("--reuse-parse", action="store_true", help="reuse work/parse only when the PDF hash matches")
    ap.add_argument("--slide-plan", default=None, help="default: WORK/slide_plan.json when present")
    ap.add_argument("--require-slides", action="store_true")
    args = ap.parse_args(argv)

    t0 = time.time()
    input_dir, out_dir, work_dir = Path(args.input).resolve(), Path(args.output).resolve(), Path(args.work).resolve()
    out_file = out_dir / "result.json"
    case, pdf, case_path, notes = discover(input_dir)
    if args.pdf:
        pdf = Path(args.pdf).resolve()
    case_id = next((str(case[k]) for k in CASE_KEYS if case.get(k)), "") or (pdf.stem if pdf else "unknown")
    partial_result(out_file, case_id, case)
    if pdf is None or not pdf.is_file():
        payload = load_json(out_file, {})
        payload.update(status="failed", case_status="failed",
                       parse={"status": "failed", "phase": "input_discovery"},
                       error="no PDF found under the input directory",
                       uncertainties=[f"no .pdf under {input_dir}"] + notes,
                       missing_information=[{"field": "input_pdf", "reason": "no readable PDF was supplied",
                                             "needed": "a PDF path in case.json or the input directory",
                                             "action": "provide the source PDF and rerun"}])
        add_event(payload, "input_discovery_failed", exit_code=1)
        safe_write(out_file, payload)
        print(f"FAILED: no PDF under {input_dir}; wrote {out_file}")
        return 1

    case_arg = case_path or input_dir / "case.json"
    task_arg = input_dir / "task.md"
    parse_dir = work_dir / "parse"
    parse_dir.mkdir(parents=True, exist_ok=True)
    reused = False
    if args.reuse_parse and (parse_dir / "document.json").is_file():
        old = load_json(parse_dir / "document.json", {})
        try:
            reused = old.get("input", {}).get("sha256") == sha256(pdf)
        except OSError:
            reused = False
        if not reused:
            notes.append("reuse requested but the PDF hash differs or is unreadable; parsed again")

    rc = 0
    if not reused:
        cmd = ["--input", str(pdf), "--out", str(parse_dir), "--case-id", case_id, "--ocr", args.ocr]
        if case_arg.is_file():
            cmd += ["--contract", str(case_arg)]
        if args.pages:
            cmd += ["--pages", str(args.pages)]
        if args.overlay:
            cmd += ["--overlay"]
        try:
            rc = parse_pdf.main(cmd)
        except Exception:
            rc = 1
            notes.append("parser raised: " + traceback.format_exc(limit=2).replace("\n", " "))

    verification_rc = None
    if (parse_dir / "document.json").is_file():
        try:
            verification_rc = verify.main(["--pdf", str(pdf), "--document", str(parse_dir / "document.json"),
                                           "--out", str(parse_dir / "verification.json")])
            if verification_rc:
                notes.append("source re-read requires review; see verification.json and delivery_report.json")
        except Exception as exc:
            verification_rc = 1
            notes.append(f"verification could not run: {type(exc).__name__}: {exc}")
            safe_write(parse_dir / "verification.json", {
                "verdict": "review", "error": f"{type(exc).__name__}: {exc}",
                "problems": ["source re-read did not complete"],
            })

    answers = next((p for p in (work_dir / "answers.json", work_dir / "work" / "answers.json",
                                input_dir / "answers.json") if p.is_file()), None)
    contract_values = next((p for p in (work_dir / "contract_values.json", input_dir / "contract_values.json")
                            if p.is_file()), None)
    compose_rc = None
    compose_error = None
    if rc == 0 and (parse_dir / "document.json").is_file():
        cmd = ["--parse", str(parse_dir), "--out", str(out_file), "--case-id", case_id]
        if case_arg.is_file():
            cmd += ["--case", str(case_arg)]
        if task_arg.is_file():
            cmd += ["--task", str(task_arg)]
        if answers:
            cmd += ["--answers", str(answers)]
        if contract_values:
            cmd += ["--contract-values", str(contract_values)]
        try:
            compose_rc = compose_result.main(cmd)
        except Exception:
            compose_rc = 1
            compose_error = traceback.format_exc(limit=2).replace("\n", " ")
            notes.append("compose raised: " + compose_error)

    payload = load_json(out_file, {})
    if compose_rc or not (parse_dir / "document.json").exists() or not payload:
        payload = payload or {}
        payload.setdefault("case_id", case_id)
        payload.setdefault("main_result", {})
        payload.setdefault("sources", [])
        payload.setdefault("quality", {})
        parsed_document = load_json(parse_dir / "document.json", {})
        payload["case_status"] = payload["status"] = "failed"
        payload["parse"] = {"status": compose_result.parse_status(parsed_document.get("status", "failed")),
                            "phase": "composition" if compose_rc else "parsing"}
        payload["missing_information"] = payload.get("missing_information") or [
            {"field": "result_composition", "reason": compose_error or "parsing or composition did not produce a document",
             "needed": "a readable PDF and a successful structured composition",
             "action": "inspect the recorded error and rerun without discarding existing artifacts"}
        ]
        parse_res = load_json(parse_dir / "result.json", {})
        for key in ("error", "reason"):
            if parse_res.get(key):
                payload[key] = parse_res[key]
        payload["uncertainties"] = [u for u in payload.get("uncertainties", [])
                                    if "processing in progress" not in u] + (notes or ["parsing produced no document"])
        add_event(payload, "parse_failed")
        safe_write(out_file, payload)
        print(f"failed · {out_file}")
        return 1

    payload = load_json(out_file, {})
    payload["uncertainties"] = [u for u in payload.get("uncertainties", []) if "processing in progress" not in u]
    for note in notes:
        if note not in payload["uncertainties"]:
            payload["uncertainties"].append(note)
    parsed_document = load_json(parse_dir / "document.json", {})
    p_status = compose_result.parse_status(parsed_document.get("status", "failed"))
    if verification_rc and p_status == "ok":
        p_status = "partial"
    payload["parse"] = {"status": p_status,
                        "document_status": parsed_document.get("status", "failed"),
                        "verification_exit": verification_rc}
    if reused:
        add_event(payload, "parse_reused", pdf_sha256=sha256(pdf))
    else:
        add_event(payload, "pdf_parsed", parser_exit=rc)
    add_event(payload, "source_verification_finished", exit_code=verification_rc)
    if args.overlay and (parse_dir / "overlay").is_dir():
        shutil.copytree(parse_dir / "overlay", out_dir / "overlay", dirs_exist_ok=True)
        payload.setdefault("artifacts", {})["overlays"] = "overlay/"

    plan = Path(args.slide_plan).resolve() if args.slide_plan else work_dir / "slide_plan.json"
    slide_failed = False
    import audit_delivery
    slide_task_text = task_arg.read_text(encoding="utf-8-sig") if task_arg.is_file() else str(case.get("task", ""))
    slides_wanted = args.require_slides or audit_delivery.slides_requested(case, slide_task_text)
    if plan.is_file() and not slides_wanted:
        add_event(payload, "slides_skipped_not_requested", plan=str(plan))
    if slides_wanted and not plan.is_file():
        slide_failed = True
        payload["uncertainties"].append(f"editable slides were requested but slide plan is missing: {plan}")
        add_event(payload, "slide_plan_missing")
    if plan.is_file() and slides_wanted:
        try:
            import build_slides
            import render_slides
            pptx_path = out_dir / "presentation.pptx"
            evidence_path = out_dir / "evidence_map.json"
            build_rc = build_slides.main(["--plan", str(plan), "--document", str(parse_dir / "document.json"),
                                          "--out", str(pptx_path), "--evidence-out", str(evidence_path),
                                          "--pdf", str(pdf)])
            add_event(payload, "slides_built", exit_code=build_rc, plan=str(plan))
            if build_rc == 0:
                render_rc = render_slides.main(["--pptx", str(pptx_path), "--out-dir", str(out_dir / "preview")])
                add_event(payload, "slides_rendered", exit_code=render_rc)
                payload.setdefault("artifacts", {}).update(presentation="presentation.pptx",
                                                           evidence_map="evidence_map.json",
                                                           preview="preview/")
                if render_rc:
                    slide_failed = True
                    payload["uncertainties"].append("PPTX exists but real rendering failed; see preview/render_report.json")
            else:
                payload["uncertainties"].append("slide plan failed validation; correct it and rerun with --reuse-parse")
            if build_rc:
                slide_failed = True
                payload["case_status"] = payload["status"] = "incomplete"
        except Exception as exc:
            slide_failed = True
            payload["case_status"] = payload["status"] = "incomplete"
            payload["uncertainties"].append(f"slide workflow failed: {type(exc).__name__}: {exc}")
            add_event(payload, "slide_workflow_failed", error=str(exc))

    # Fill file-valued contract entries only after the files genuinely exist.
    fields = case.get("output_contract") or case.get("output") or {}
    if not isinstance(fields, dict):
        fields = {}
    render_report = load_json(out_dir / "preview" / "render_report.json", {})
    for key in fields:
        normalized = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", key.lower())
        value = None
        if re.search(r"pptx?|powerpoint|presentation|slides?|deck|幻灯片|演示", normalized) and \
                (out_dir / "presentation.pptx").is_file():
            value = "presentation.pptx"
        elif ("evidencemap" in normalized or "证据映射" in normalized) and (out_dir / "evidence_map.json").is_file():
            value = "evidence_map.json"
        elif ("preview" in normalized or "render" in normalized or "预览" in normalized) and \
                render_report.get("status") == "success":
            value = "preview/"
        if value is not None:
            payload[key] = value
            payload.setdefault("contract_fields", {})[key] = value
    missing_info = compose_result.missing_information(fields, payload)
    if slides_wanted and not (out_dir / "presentation.pptx").is_file():
        missing_info.append({"field": "presentation.pptx", "reason": "editable slides were requested but not built",
                             "needed": "a valid slide_plan.json and successful PPTX build",
                             "action": "provide evidence-backed slide claims and rerun --reuse-parse --require-slides"})
    if slides_wanted and render_report.get("status") != "success":
        missing_info.append({"field": "preview", "reason": "the final PPTX has no verified real rendering",
                             "needed": "LibreOffice or PowerPoint rendering to PDF and decodable PNGs",
                             "action": "install/expose a renderer and rerun; never substitute a design image"})
    payload["missing_information"] = missing_info
    payload["uncertainties"] = [u for u in payload.get("uncertainties", [])
                                if not u.startswith("output_contract fields still need task-specific values:")]
    if missing_info and p_status != "failed":
        payload["case_status"] = payload["status"] = "blocked"
    elif p_status == "failed":
        payload["case_status"] = payload["status"] = "failed"
    elif verification_rc or parsed_document.get("status") != "success" or slide_failed:
        payload["case_status"] = payload["status"] = "incomplete"
    else:
        payload["case_status"] = payload["status"] = "complete"

    payload["runtime_seconds"] = round(time.time() - t0, 2)
    payload["entry"] = "scripts/main.py"
    add_event(payload, "composition_finished")
    safe_write(out_file, payload)

    try:
        import audit_delivery
        audit_cmd = ["--result", str(out_file), "--output-dir", str(out_dir), "--report", str(out_dir / "delivery_report.json")]
        if case_arg.is_file():
            audit_cmd += ["--case", str(case_arg)]
        if task_arg.is_file():
            audit_cmd += ["--task", str(task_arg)]
        if args.require_slides:
            audit_cmd += ["--require-slides"]
        audit_rc = audit_delivery.main(audit_cmd)
        payload = load_json(out_file, payload)
        add_event(payload, "delivery_audited", exit_code=audit_rc)
        safe_write(out_file, payload)
    except Exception as exc:
        payload = load_json(out_file, payload)
        payload["case_status"] = payload["status"] = "incomplete"
        payload.setdefault("uncertainties", []).append(f"delivery audit failed: {type(exc).__name__}: {exc}")
        safe_write(out_file, payload)

    print(f"{payload.get('case_status')} · {out_file} · {payload.get('runtime_seconds', 0)}s · "
          f"blocks={len(payload.get('main_result', {}).get('blocks', []))} · "
          f"artifacts={len(payload.get('artifacts', {}))}")
    final_status = payload.get("case_status", "failed")
    return 0 if final_status == "complete" else (2 if final_status in ("incomplete", "blocked") else 1)


def main(argv: list[str] | None = None) -> int:
    """Last-resort failure boundary: always leave an honest result.json."""
    try:
        return run(argv)
    except Exception as exc:
        raw_argv = list(argv) if argv is not None else sys.argv[1:]

        def option(name: str, default: str) -> str:
            return raw_argv[raw_argv.index(name) + 1] if name in raw_argv and raw_argv.index(name) + 1 < len(raw_argv) else default

        input_dir = Path(option("--input", "/input")).resolve()
        out_file = Path(option("--output", "/app/output")).resolve() / "result.json"
        try:
            case, pdf, _, notes = discover(input_dir)
            case_id = next((str(case[k]) for k in CASE_KEYS if case.get(k)), "") or (pdf.stem if pdf else "unknown")
        except Exception:
            case, case_id, notes = {}, "unknown", []
        partial_result(out_file, case_id, case)
        payload = load_json(out_file, {})
        payload.update(
            status="failed",
            case_status="failed",
            parse={"status": "failed", "phase": "top_level_exception"},
            error=f"{type(exc).__name__}: {exc}",
            uncertainties=[u for u in payload.get("uncertainties", []) if "processing in progress" not in u]
                           + notes + [f"top-level exception: {type(exc).__name__}: {exc}"],
            missing_information=[{
                "field": "runtime", "reason": "an unhandled top-level exception stopped the workflow",
                "needed": "correct the recorded exception and rerun",
                "action": "inspect change_records and stderr; existing partial artifacts were not presented as complete",
            }],
        )
        add_event(payload, "top_level_exception", error=traceback.format_exc(limit=8))
        safe_write(out_file, payload)
        print(f"FAILED: top-level exception; wrote {out_file}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
