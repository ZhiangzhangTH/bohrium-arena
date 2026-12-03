#!/usr/bin/env python3
"""Contract-first introduction & related-work writing kernel.

Two-pass workflow (same shape as the shared product-arena kernel):

  pass 1:  python scripts/main.py --input /input --output /app/output --work /app/work
           -> discover case.json + task.md + fact notes + literature library,
              ingest them into work/parse.json, run lit_summarize to produce
              grouping candidates, and write a contract-complete skeleton
              result.json (every original output_contract key present with a
              visible <MISSING> placeholder and an honest partial status).

  pass 2:  the Agent reads the fact notes and literature library, performs the
           grouping / gap derivation / contribution mapping, then writes
             work/answers.json
             work/contract_values.json
             work/draft_spec.json
           and reruns:
           python scripts/main.py --input ... --output ... --work ... --reuse
           -> merge agent values, build intro_draft.docx + citation_anchors.csv,
              attempt a real DOCX->PDF preview, and audit delivery into
              delivery_report.json.

The kernel never fabricates scientific content: a field the Agent did not supply
stays visibly <MISSING> and the delivery report marks it missing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import lit_summarize  # noqa: E402
import build_docx  # noqa: E402
import render_docx  # noqa: E402

MISSING = "<MISSING>"
CANONICAL_KEYS = ("background", "related_work", "research_gap", "contributions", "citation_anchors")
SUPPORTED_EXT = {".md", ".txt", ".json", ".csv", ".bib", ".ris", ".xml", ".pdf"}
CASE_KEYS = ("case_id", "id", "caseId", "task_id")
SKIP_NAMES = {"case.json", "case.yaml", "case.yml", "task.md"}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", s)


def sha(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return default


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_missing(value) -> bool:
    return value is None or value == "" or value == [] or value == {} or value == MISSING


def unwrap(value):
    """Accept either a raw JSON value or {'value': ..., 'evidence': [...]}."""
    if isinstance(value, dict) and "value" in value:
        return value["value"]
    return value


def find_case(input_dir: Path) -> Path | None:
    for name in ("case.json", "case.yaml", "case.yml"):
        p = input_dir / name
        if p.is_file():
            return p
    return None


def find_materials(input_dir: Path) -> list[Path]:
    out = []
    for p in sorted(input_dir.rglob("*")):
        if not p.is_file():
            continue
        if p.name.lower() in SKIP_NAMES:
            continue
        # Only inspect path parts below the input directory so that a hidden
        # ancestor (e.g. the user's home ".bohrium") cannot hide every file.
        rel_parts = p.relative_to(input_dir).parts
        if any(part.startswith(".") or part in {"__pycache__", "work", "output"} for part in rel_parts):
            continue
        if p.suffix.lower() in SUPPORTED_EXT:
            out.append(p)
    return out


def classify(name: str, data) -> str:
    n = norm(name)
    lit_hint = any(k in n for k in ("lit", "related", "ref", "bibli", "citation", "相关工作", "文献", "引用"))
    if lit_hint:
        return "literature"
    if isinstance(data, list):
        for item in data[:20]:
            if isinstance(item, dict) and any(k in item for k in
                                              ("title", "authors", "author", "year", "doi",
                                               "abstract", "conclusion", "limitation")):
                return "literature"
    if isinstance(data, dict):
        for k in ("references", "papers", "items", "literature", "related_work", "entries"):
            if isinstance(data.get(k), list):
                return "literature"
    return "fact_notes"


def ingest(path: Path) -> dict:
    ext = path.suffix.lower()
    rec = {"path": str(path), "name": path.name, "kind": ext.lstrip("."),
           "sha256": sha(path), "role": "unknown"}
    try:
        if ext == ".json":
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            rec["data"] = data
            rec["parsed"] = True
            rec["role"] = classify(path.name, data)
        elif ext == ".pdf":
            rec["kind"] = "pdf"
            try:
                import pymupdf  # optional
                doc = pymupdf.open(str(path))
                rec["text"] = "\n".join(page.get_text() for page in doc)
                rec["pages"] = doc.page_count
                rec["parsed"] = True
                rec["role"] = classify(path.name, None)
            except Exception as exc:  # noqa: BLE001
                rec["parsed"] = False
                rec["error"] = f"PDF text extraction unavailable: {exc}"
                rec["role"] = "fact_notes"
        else:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            rec["text"] = text
            rec["paragraphs"] = [s for s in text.split("\n") if s.strip()]
            rec["parsed"] = True
            rec["role"] = classify(path.name, None)
    except Exception as exc:  # noqa: BLE001
        rec["parsed"] = False
        rec["error"] = str(exc)
    return rec


def build_sources(material: list[dict]) -> list[dict]:
    sources = []
    for m in material:
        if m.get("kind") == "json":
            refs = lit_summarize.extract_refs(m)
            if refs:
                for r in refs:
                    sources.append({"source_id": r["ref_id"], "kind": "literature",
                                    "material": m["name"],
                                    "quote": (r.get("conclusion") or r.get("title") or "")[:300]})
            else:
                sources.append({"source_id": m["name"], "kind": "json", "material": m["name"]})
        elif m.get("paragraphs"):
            for i, para in enumerate(m["paragraphs"]):
                sources.append({"source_id": f"{m['name']}#p{i + 1}", "kind": m.get("role", "fact_notes"),
                                "material": m["name"], "quote": para[:300]})
        elif m.get("text"):
            sources.append({"source_id": m["name"], "kind": m.get("role", "text"),
                            "material": m["name"], "quote": m.get("text", "")[:300]})
    return sources


def match_canonical(key: str) -> str | None:
    k = norm(key)
    if not k:
        return None
    if "citation" in k or "引用" in k or ("anchor" in k and "锚" in k):
        return "citation_anchors"
    if "related" in k or "相关工作" in k:
        return "related_work"
    if "gap" in k or "空白" in k or "研究空白" in k:
        return "research_gap"
    if "contribution" in k or "贡献" in k:
        return "contributions"
    if "background" in k or "背景" in k:
        return "background"
    return None


def find_citation_section(spec: dict) -> dict | None:
    for s in spec.get("sections") or []:
        heading = s.get("heading", "")
        if "引用" in heading or "citation" in norm(heading) or "anchor" in norm(heading):
            return s
    return None


def extract_citation_anchors(spec: dict) -> list[dict]:
    sec = find_citation_section(spec)
    if not sec:
        return []
    table = sec.get("table") or {}
    headers = [str(h) for h in (table.get("headers") or [])]
    idx = {norm(h): i for i, h in enumerate(headers)}
    anchors = []
    for row in table.get("rows") or []:
        def cell(*keys):
            for k in keys:
                i = idx.get(norm(k))
                if i is not None and i < len(row):
                    return str(row[i])
            return ""
        anchor_id = cell("anchor_id", "锚点", "id", "锚点id")
        claim = cell("claim", "论断", "论断/claim")
        citations = cell("citations", "引用", "引用id", "citation")
        evidence = cell("evidence", "证据")
        verified = cell("verified", "核对", "核对状态", "状态")
        anchors.append({
            "anchor_id": anchor_id,
            "claim": claim,
            "citations": [c.strip() for c in citations.split(";") if c.strip()],
            "evidence": evidence,
            "verified": verified or ("verified" if evidence else "unverified"),
        })
    return anchors


def text_of(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for k in ("text", "gap", "summary"):
            if value.get(k):
                return str(value[k])
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "\n".join(str(x) for x in value)
    return "" if value is None else str(value)


def spec_from_contract(contract_values: dict, title: str, case_id: str) -> dict:
    """Fallback DOCX spec when the Agent did not write draft_spec.json."""
    bg = unwrap(contract_values.get("background", {}))
    rw = unwrap(contract_values.get("related_work", {}))
    gap = unwrap(contract_values.get("research_gap", {}))
    contrib = unwrap(contract_values.get("contributions", []))
    anchors = unwrap(contract_values.get("citation_anchors", []))
    sections = []
    bg_text = text_of(bg)
    if bg_text and bg_text != MISSING:
        sections.append({"heading": "1 研究背景", "paragraphs": [bg_text]})
    if isinstance(rw, dict) and rw.get("groups"):
        paras = [rw.get("comparison", "")]
        table = {"headers": ["分组", "维度", "文献", "结论", "适用条件", "局限"],
                 "rows": []}
        for g in rw["groups"]:
            for w in g.get("works", []):
                table["rows"].append([g.get("name", ""), g.get("dimension", ""), w.get("ref_id", ""),
                                      w.get("conclusion", ""), w.get("applicability", ""), w.get("limitation", "")])
        sections.append({"heading": "2 相关工作", "paragraphs": [p for p in paras if p], "table": table})
    else:
        sections.append({"heading": "2 相关工作", "paragraphs": [text_of(rw)]})
    if isinstance(gap, dict):
        sections.append({"heading": "3 研究空白", "paragraphs": [
            gap.get("gap", ""),
            "本文如何填补：" + str(gap.get("how_this_work_fills", "")),
            "推导依据：" + json.dumps(gap.get("derivation", []), ensure_ascii=False),
        ]})
    else:
        sections.append({"heading": "3 研究空白", "paragraphs": [text_of(gap)]})
    if isinstance(contrib, list):
        sections.append({"heading": "4 贡献", "paragraphs": [text_of(contrib)],
                         "table": {"headers": ["贡献", "方法证据", "图表/实验证据", "适用范围"],
                                   "rows": [[c.get("claim", ""), c.get("method_evidence", ""),
                                             c.get("figure_evidence", "") + " " + c.get("result_evidence", ""),
                                             c.get("scope", "")] for c in contrib if isinstance(c, dict)]}})
    else:
        sections.append({"heading": "4 贡献", "paragraphs": [text_of(contrib)]})
    if isinstance(anchors, list) and anchors:
        sections.append({"heading": "引用锚点", "paragraphs": ["每条论断的引用与证据，见下表。"],
                         "table": {"headers": ["anchor_id", "论断", "引用", "证据", "核对"],
                                   "rows": [[a.get("anchor_id", ""), a.get("claim", ""),
                                             ";".join(a.get("citations", [])), a.get("evidence", ""),
                                             a.get("verified", "unverified")] for a in anchors]}})
    return {"title": title, "meta": [f"case_id: {case_id}", "本稿由 intro-writer 从契约值自动组装；请复核引用与结论。"],
            "sections": sections}


def compose(case: dict, material: list[dict], answers, contract_values, draft_spec,
            task_text: str, reuse: bool) -> tuple[dict, list[str]]:
    contract = case.get("output_contract") or case.get("output") or {}
    if isinstance(contract, list):
        contract = {k: "" for k in contract}
    if not isinstance(contract, dict):
        contract = {}

    canonical = {k: unwrap(contract_values.get(k, MISSING)) for k in CANONICAL_KEYS}
    # The contract_values copy is authoritative; the draft_spec table is only a
    # fallback for citation_anchors when the agent wrote no structured anchors.
    if is_missing(canonical["citation_anchors"]) and draft_spec:
        anchors = extract_citation_anchors(draft_spec)
        if anchors:
            canonical["citation_anchors"] = anchors

    contract_fields = {}
    for key in contract:
        if key in contract_values:
            contract_fields[key] = unwrap(contract_values[key])
        else:
            ck = match_canonical(key)
            contract_fields[key] = canonical.get(ck, MISSING) if ck else MISSING

    sources = build_sources(material)
    missing = [k for k, v in contract_fields.items() if is_missing(v)]
    main_result = {
        "background": canonical["background"],
        "related_work": canonical["related_work"],
        "research_gap": canonical["research_gap"],
        "contributions": canonical["contributions"],
        "citation_anchors": canonical["citation_anchors"],
    }
    result = {
        "case_id": case.get("case_id") or case.get("id") or "unknown",
        "status": "partial",
        "task": task_text,
        "answers": answers,
        "main_result": main_result,
        "contract_fields": contract_fields,
        "sources": sources,
        "uncertainty": case.get("uncertainty") or [],
        "change_records": [],
        "generated_at": now(),
    }
    for key in contract:
        result[key] = contract_fields[key]
    for ck in CANONICAL_KEYS:
        if ck not in result:
            result[ck] = canonical[ck]
    return result, missing


def audit(result: dict, output_dir: Path, contract_total: int, missing: list[str],
          docx_ok: bool, csv_ok: bool, preview_ok: bool, render_error: str) -> dict:
    checks = []
    checks.append({"name": "case_id", "status": "pass" if result.get("case_id") else "fail"})
    filled = contract_total - len(missing)
    checks.append({"name": "output_contract_filled",
                   "status": "pass" if not missing else "fail",
                   "detail": f"filled={filled}/{contract_total} missing={missing}"})
    anchors = result.get("main_result", {}).get("citation_anchors", [])
    checks.append({"name": "citation_anchors_present",
                   "status": "pass" if isinstance(anchors, list) and anchors else "warn",
                   "detail": f"anchors={len(anchors) if isinstance(anchors, list) else 0}"})
    answers = result.get("answers")
    checks.append({"name": "answers_object", "status": "pass" if isinstance(answers, (list, dict)) else "warn"})
    checks.append({"name": "sources_nonempty", "status": "pass" if result.get("sources") else "warn"})
    checks.append({"name": "artifact_intro_draft.docx", "status": "pass" if docx_ok else "fail",
                   "detail": "intro_draft.docx"})
    checks.append({"name": "artifact_citation_anchors.csv", "status": "pass" if csv_ok else "warn",
                   "detail": "citation_anchors.csv"})
    checks.append({"name": "real_preview", "status": "pass" if preview_ok else "warn",
                   "detail": render_error or "preview.pdf"})
    failed = [c for c in checks if c["status"] == "fail"]
    warnings = [c for c in checks if c["status"] == "warn"]
    report = {
        "schema": "intro-writer/delivery-report/1.0",
        "status": "complete" if not failed else "partial",
        "summary": {"checks": len(checks), "passed": len(checks) - len(failed) - len(warnings),
                    "failed": len(failed), "warnings": len(warnings),
                    "contract_total": contract_total, "contract_missing": missing},
        "checks": checks,
        "limitations": (["fields left <MISSING> were not supplied by the agent"] if missing else [])
                       + ([render_error] if render_error and not preview_ok else []),
    }
    (output_dir / "delivery_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--reuse", action="store_true")
    args = ap.parse_args()

    input_dir = Path(args.input)
    output_dir = Path(args.output)
    work_dir = Path(args.work)
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    case_path = find_case(input_dir)
    if case_path is None:
        result = {"case_id": "unknown", "status": "failed",
                  "error": "no case.json/yaml under the input directory"}
        (output_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"FAILED: no case under {input_dir}; wrote result.json", file=sys.stderr)
        return 1
    case = read_json(case_path, {})
    if not isinstance(case, dict):
        case = {}
    task_path = input_dir / "task.md"
    task_text = task_path.read_text(encoding="utf-8-sig") if task_path.is_file() else ""

    parse_cache = work_dir / "parse.json"
    if args.reuse and parse_cache.is_file():
        cached = read_json(parse_cache, {})
        material = cached.get("material", [])
    else:
        material = [ingest(p) for p in find_materials(input_dir)]
        (work_dir / "parse.json").write_text(
            json.dumps({"case_id": case.get("case_id") or case.get("id"), "case": case,
                        "material": material}, ensure_ascii=False, indent=2), encoding="utf-8")

    answers = read_json(work_dir / "answers.json", [])
    if isinstance(answers, dict):
        answers = answers.get("answers", [])
    if not isinstance(answers, list):
        answers = []
    contract_values = read_json(work_dir / "contract_values.json", {})
    if not isinstance(contract_values, dict):
        contract_values = {}

    if not args.reuse:
        lit_summarize.main(["--parse", str(parse_cache), "--out", str(work_dir / "related_work_candidates.json")])

    draft_spec_path = work_dir / "draft_spec.json"
    draft_spec = read_json(draft_spec_path, None)
    if not isinstance(draft_spec, dict) or not draft_spec.get("sections"):
        draft_spec = None

    result, missing = compose(case, material, answers, contract_values, draft_spec, task_text, args.reuse)

    # Build the editable DOCX from the agent's draft spec, falling back to the contract values.
    docx_ok = False
    docx_path = output_dir / "intro_draft.docx"
    try:
        spec = draft_spec
        if spec is None:
            spec = spec_from_contract(contract_values,
                                      case.get("title") or case.get("paper_title") or "引言与相关工作草稿",
                                      str(result["case_id"]))
        (work_dir / "docx_spec.used.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
        build_docx.build(spec, docx_path)
        docx_ok = docx_path.is_file() and docx_path.stat().st_size > 0
    except Exception as exc:  # noqa: BLE001
        result.setdefault("uncertainty", []).append(f"DOCX build failed: {type(exc).__name__}: {exc}")

    # Citation anchor CSV for programmatic checking.
    csv_ok = False
    csv_path = output_dir / "citation_anchors.csv"
    anchors = result.get("main_result", {}).get("citation_anchors", [])
    try:
        if isinstance(anchors, list) and anchors:
            import csv
            with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["anchor_id", "claim", "citations", "evidence", "verified"])
                for a in anchors:
                    w.writerow([a.get("anchor_id", ""), a.get("claim", ""),
                                ";".join(a.get("citations", [])), a.get("evidence", ""),
                                a.get("verified", "unverified")])
            csv_ok = csv_path.is_file() and csv_path.stat().st_size > 0
    except Exception as exc:  # noqa: BLE001
        result.setdefault("uncertainty", []).append(f"citation CSV build failed: {type(exc).__name__}: {exc}")

    # Real preview attempt; never fake a success.
    preview_ok, render_error = False, ""
    if docx_ok:
        try:
            preview_dir = output_dir / "preview"
            preview_dir.mkdir(parents=True, exist_ok=True)
            render_docx.main(["--docx", str(docx_path), "--out-dir", str(preview_dir)])
            report = read_json(preview_dir / "render_report.json", {})
            preview_ok = report.get("status") == "success"
            render_error = report.get("error", "")
            if not preview_ok:
                result.setdefault("uncertainty", []).append(
                    f"DOCX built but no real PDF preview in this runtime: {render_error or 'renderer unavailable'}")
        except Exception as exc:  # noqa: BLE001
            render_error = f"render step failed: {type(exc).__name__}: {exc}"
            result.setdefault("uncertainty", []).append(render_error)

    artifacts = {"result": "result.json", "delivery_report": "delivery_report.json"}
    if docx_ok:
        artifacts["intro_draft.docx"] = "intro_draft.docx"
    if csv_ok:
        artifacts["citation_anchors.csv"] = "citation_anchors.csv"
    if preview_ok:
        artifacts["preview"] = "preview/"
    result["artifacts"] = artifacts

    contract_total = len(contract := case.get("output_contract") or case.get("output") or {})
    if isinstance(contract, list):
        contract_total = len(contract)
    if missing:
        result["status"] = "partial"
        result.setdefault("uncertainty", []).append(
            "output_contract fields still need values: " + ", ".join(missing))
    elif not docx_ok:
        result["status"] = "partial"
    else:
        result["status"] = "success"

    result["change_records"] = [{
        "at": result["generated_at"],
        "pass": "reuse" if args.reuse else "first-pass",
        "note": "intro-writer local composition",
    }]
    (output_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "quality.json").write_text(json.dumps({
        "materials": len(material), "sources": len(result["sources"]),
        "contract_total": contract_total, "contract_filled": contract_total - len(missing),
        "citation_anchors": len(anchors) if isinstance(anchors, list) else 0,
        "docx_generated": docx_ok, "preview_rendered": preview_ok},
        ensure_ascii=False, indent=2), encoding="utf-8")

    report = audit(result, output_dir, contract_total, missing, docx_ok, csv_ok, preview_ok, render_error)
    result["delivery"] = {"status": report["status"], "report": "delivery_report.json",
                          "contract_missing": missing}
    (output_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"wrote {output_dir / 'result.json'} · status={result['status']} · "
          f"contract={contract_total - len(missing)}/{contract_total} · anchors={len(anchors) if isinstance(anchors, list) else 0} · "
          f"docx={docx_ok} · preview={preview_ok} · delivery={report['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
