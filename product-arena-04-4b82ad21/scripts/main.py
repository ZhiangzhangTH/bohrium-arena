#!/usr/bin/env python3
"""Two-pass, contract-first introduction and related-work delivery kernel.

Pass 1 caches the actual inputs and writes an incomplete result skeleton before
any semantic work. The Agent then writes answers.json, contract_values.json and
optionally draft_spec.json/literature_overrides.json. Pass 2 (--reuse) verifies
claim/evidence links, mirrors every output_contract key at result.json's root,
and builds editable artifacts. Required omissions become explicit
missing_information objects and a reused case is blocked until they are resolved.
"""
from __future__ import annotations

import argparse
import csv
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

import build_docx  # noqa: E402
import lit_summarize  # noqa: E402
import render_docx  # noqa: E402

CANONICAL = ("background", "related_work", "research_gap", "contributions", "citation_anchors")
SUPPORTED = {".md", ".txt", ".json", ".csv", ".bib", ".ris", ".xml", ".pdf"}
SKIP = {"case.json", "task.md"}
RESERVED = {"case_id", "status", "case_status", "parse", "sources", "uncertainty", "change_records"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def norm(value) -> str:
    value = unicodedata.normalize("NFKC", str(value or "")).lower()
    return re.sub(r"\s+", " ", value).strip()


def key_norm(value) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", norm(value))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path: Path, default=None, strict: bool = False):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        if strict:
            raise
        return default


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def missing(field: str, reason: str) -> dict:
    return {"missing_information": {
        "field": field,
        "reason": reason,
        "required_action": "Supply a source-backed value or record explicit human confirmation.",
        "status": "needs_human_confirmation",
    }}


def is_missing(value) -> bool:
    return value is None or value == "" or value == [] or value == {} or (
        isinstance(value, dict) and set(value) == {"missing_information"})


def unwrap(value):
    return value.get("value") if isinstance(value, dict) and "value" in value else value


def contract_of(case: dict) -> dict:
    contract = case.get("output_contract") or case.get("output") or {}
    if isinstance(contract, list):
        contract = {str(key): "" for key in contract}
    return contract if isinstance(contract, dict) else {}


def match_canonical(key: str) -> str | None:
    normalized = key_norm(key)
    if "citation" in normalized or "引用" in normalized or "anchor" in normalized or "锚点" in normalized:
        return "citation_anchors"
    if "related" in normalized or "相关工作" in normalized:
        return "related_work"
    if "gap" in normalized or "空白" in normalized:
        return "research_gap"
    if "contribution" in normalized or "贡献" in normalized:
        return "contributions"
    if "background" in normalized or "背景" in normalized:
        return "background"
    return None


def find_materials(input_dir: Path) -> list[Path]:
    paths = []
    for path in sorted(input_dir.rglob("*")):
        if not path.is_file() or path.name.lower() in SKIP:
            continue
        relative = path.relative_to(input_dir)
        if any(part.startswith(".") or part in {"__pycache__", "work", "output"} for part in relative.parts):
            continue
        if path.suffix.lower() in SUPPORTED:
            paths.append(path)
    return paths


def classify(name: str, data) -> str:
    normalized = key_norm(name)
    if any(token in normalized for token in ("literature", "related", "refs", "bibliography", "citation", "相关工作", "文献", "引用")):
        return "literature"
    if isinstance(data, dict) and any(isinstance(data.get(key), list) for key in ("references", "papers", "literature", "entries")):
        return "literature"
    if isinstance(data, list) and any(isinstance(item, dict) and ("title" in item or "doi" in item) for item in data[:20]):
        return "literature"
    return "fact_notes"


def ingest(path: Path, input_dir: Path) -> dict:
    extension = path.suffix.lower()
    relative = str(path.relative_to(input_dir)).replace("\\", "/")
    record = {"name": relative, "kind": extension.lstrip("."), "sha256": sha(path), "parsed": False, "role": "unknown"}
    try:
        if extension == ".json":
            raw = path.read_text(encoding="utf-8-sig")
            record["data"] = json.loads(raw)
            record["text"] = raw
            record["role"] = classify(path.name, record["data"])
        elif extension == ".pdf":
            import pymupdf
            document = pymupdf.open(str(path))
            pages = [page.get_text() for page in document]
            record["pages"] = pages
            record["text"] = "\n".join(pages)
            record["role"] = classify(path.name, None)
        else:
            record["text"] = path.read_text(encoding="utf-8-sig", errors="strict")
            record["role"] = classify(path.name, record["data"] if "data" in record else None)
        record["parsed"] = True
    except Exception as exc:  # input-specific parse failure is data, not a top-level crash
        record["error"] = f"{type(exc).__name__}: {exc}"
    return record


def build_sources(materials: list[dict], refs: list[dict]) -> list[dict]:
    sources = []
    for material in materials:
        name = material["name"]
        base = {"material": name, "kind": material.get("role", material.get("kind", "unknown")), "sha256": material.get("sha256", "")}
        if material.get("pages"):
            for index, page in enumerate(material["pages"]):
                sources.append({**base, "source_id": f"{name}#page{index + 1}", "locator": f"page {index + 1}", "quote": page})
        else:
            for index, line in enumerate(material.get("text", "").splitlines()):
                if line.strip():
                    sources.append({**base, "source_id": f"{name}#L{index + 1}", "locator": f"line {index + 1}", "quote": line})
        if not material.get("parsed"):
            sources.append({**base, "source_id": name, "locator": "file", "quote": "", "parse_error": material.get("error", "unparsed")})
    for ref in refs:
        sources.append({"source_id": ref["source_id"], "material": ref["source_material"], "kind": "literature_record",
                        "locator": ref["ref_id"], "quote": ref.get("raw", "")})
    return sources


def parse_summary(materials: list[dict]) -> dict:
    errors = [{"material": item["name"], "error": item.get("error", "unparsed")} for item in materials if not item.get("parsed")]
    parsed = len(materials) - len(errors)
    status = "failed" if not materials or parsed == 0 else ("partial" if errors else "ok")
    return {"status": status, "materials_total": len(materials), "materials_parsed": parsed, "errors": errors}


def questions_of(case: dict) -> list[str]:
    output = []
    for question in case.get("questions") or []:
        if isinstance(question, str):
            output.append(question)
        elif isinstance(question, dict):
            output.append(str(question.get("question") or question.get("prompt") or question.get("text") or ""))
    return [question for question in output if question]


def load_refs(work_dir: Path, materials: list[dict]) -> list[dict]:
    refs = []
    for material in materials:
        if material.get("parsed") and (material.get("role") == "literature" or material.get("kind") in ("bib", "ris")):
            refs.extend(lit_summarize.extract_refs(material))
    overrides = read_json(work_dir / "literature_overrides.json", [])
    if isinstance(overrides, dict):
        overrides = overrides.get("refs", [])
    if isinstance(overrides, list):
        by_id = {ref.get("ref_id"): ref for ref in refs}
        for override in overrides:
            if not isinstance(override, dict) or not override.get("ref_id"):
                continue
            current = by_id.get(override["ref_id"])
            if current:
                current.update(override)
            else:
                refs.append(override)
                by_id[override["ref_id"]] = override
    return refs


def compose(case: dict, materials: list[dict], refs: list[dict], answers: list, values: dict) -> tuple[dict, list[dict]]:
    contract = contract_of(case)
    canonical = {}
    omissions = []
    for key in CANONICAL:
        canonical[key] = unwrap(values.get(key)) if key in values else missing(key, "The Agent has not supplied this required writing component.")
        if is_missing(canonical[key]):
            item = canonical[key] if isinstance(canonical[key], dict) and "missing_information" in canonical[key] else missing(key, "Required component is empty.")
            canonical[key] = item
            omissions.append(item["missing_information"])
    fields = {}
    for key in contract:
        if key in values:
            value = unwrap(values[key])
        else:
            matched = match_canonical(key)
            value = canonical.get(matched) if matched else missing(key, "No source-backed value was supplied for this output_contract field.")
        if is_missing(value):
            value = value if isinstance(value, dict) and "missing_information" in value else missing(key, "Required output_contract field is empty.")
            omissions.append(value["missing_information"])
        fields[key] = value
    answered = {answer.get("question") for answer in answers if isinstance(answer, dict)} if isinstance(answers, list) else set()
    for question in questions_of(case):
        if question not in answered:
            item = missing(f"question:{question}", "This required question has no exact question/answer entry.")
            omissions.append(item["missing_information"])
    result = {
        "case_id": str(case.get("case_id") or case.get("id") or case.get("caseId") or "unknown"),
        "status": "incomplete",
        "case_status": "incomplete",
        "parse": parse_summary(materials),
        "task": case.get("task", ""),
        "answers": answers,
        "main_result": canonical,
        "contract_fields": fields,
        "literature_records": refs,
        "sources": build_sources(materials, refs),
        "uncertainty": [],
        "missing_information": omissions,
        "change_records": [],
        "generated_at": now(),
    }
    # Root mirroring is intentional; original keys are never hidden only in a nested object.
    for key, value in fields.items():
        if key in RESERVED:
            result["uncertainty"].append({"kind": "contract_key_collision", "field": key,
                                          "detail": "Reserved root key retained in contract_fields; it cannot overwrite runtime status/provenance."})
        else:
            result[key] = value
    for key, value in canonical.items():
        if key not in result:
            result[key] = value
    return result, omissions


def evidence_error(evidence, source_map: dict, material_text: dict, field: str) -> str | None:
    if not isinstance(evidence, list) or not evidence:
        return f"{field}: evidence must be a non-empty array of source_id/quote objects"
    for item in evidence:
        if not isinstance(item, dict) or not item.get("source_id") or not item.get("quote"):
            return f"{field}: every evidence item needs source_id and an exact quote"
        source_id = item["source_id"]
        source = source_map.get(source_id)
        if source is None:
            return f"{field}: unknown source_id {source_id}"
        if norm(item["quote"]) not in norm(source.get("quote", "")):
            return f"{field}: quote not found at {source_id}"
    return None


def validate_semantics(result: dict, refs: list[dict], omissions: list[dict]) -> list[dict]:
    errors = []

    def add_missing(field, reason):
        item = missing(field, reason)["missing_information"]
        if not any(old.get("field") == field for old in omissions):
            omissions.append(item)

    def error(field, detail):
        errors.append({"field": field, "detail": detail})

    main = result["main_result"]
    source_map = {source["source_id"]: source for source in result["sources"]}
    material_text = {material.get("name"): material.get("text", "") for material in MATERIAL_CONTEXT}
    ref_map = {str(ref.get("ref_id")): ref for ref in refs}

    background = unwrap(main.get("background"))
    if not is_missing(background) and not (isinstance(background, dict) and background.get("text")) and not isinstance(background, str):
        error("background", "Use a text string or an object with text and claims.")

    related = unwrap(main.get("related_work"))
    if not is_missing(related):
        groups = related.get("groups") if isinstance(related, dict) else None
        if not isinstance(groups, list) or not groups:
            add_missing("related_work.groups", "At least one route/problem/evaluation group with a comparison is required.")
        else:
            for index, group in enumerate(groups):
                if not isinstance(group, dict) or not group.get("comparison") or not group.get("works"):
                    add_missing(f"related_work.groups[{index}]", "Each group needs works and a same-dimension comparison.")

    gap = unwrap(main.get("research_gap"))
    if not is_missing(gap):
        if not isinstance(gap, dict) or not gap.get("gap") or not gap.get("how_this_work_fills"):
            add_missing("research_gap", "State the derived gap and exactly how this work addresses it.")
        derivation = gap.get("derivation") if isinstance(gap, dict) else None
        if not isinstance(derivation, list) or not derivation:
            add_missing("research_gap.derivation", "A research gap needs cited limitations or conflicting findings; author preference alone is insufficient.")
        else:
            for index, item in enumerate(derivation):
                field = f"research_gap.derivation[{index}]"
                cited = item.get("from_ref") if isinstance(item, dict) else None
                cited = cited if isinstance(cited, list) else [cited]
                if not cited or any(str(ref) not in ref_map for ref in cited):
                    error(field, "from_ref must identify supplied literature records")
                if not isinstance(item, dict) or not item.get("cited_limitation") or not item.get("gap_point"):
                    add_missing(field, "Provide cited_limitation and gap_point.")
                problem = evidence_error(item.get("evidence") if isinstance(item, dict) else None, source_map, material_text, field)
                if problem:
                    add_missing(field, problem)

    contributions = unwrap(main.get("contributions"))
    if not is_missing(contributions):
        if not isinstance(contributions, list) or not contributions:
            add_missing("contributions", "At least one evidence-aligned contribution is required.")
        else:
            for index, item in enumerate(contributions):
                field = f"contributions[{index}]"
                if not isinstance(item, dict) or not all(item.get(key) for key in ("claim", "method_evidence", "scope")) or not (item.get("figure_evidence") or item.get("result_evidence")):
                    add_missing(field, "A contribution needs claim, method evidence, figure/table or result evidence, and bounded scope.")
                problem = evidence_error(item.get("evidence") if isinstance(item, dict) else None, source_map, material_text, field)
                if problem:
                    add_missing(field, problem)

    anchors = unwrap(main.get("citation_anchors"))
    if not is_missing(anchors):
        if not isinstance(anchors, list) or not anchors:
            add_missing("citation_anchors", "At least one claim-level citation anchor is required.")
        else:
            cited_refs = set()
            for index, anchor in enumerate(anchors):
                field = f"citation_anchors[{index}]"
                if not isinstance(anchor, dict) or not anchor.get("anchor_id") or not anchor.get("claim"):
                    add_missing(field, "anchor_id and the exact claim text are required.")
                    continue
                state = anchor.get("verified")
                if state not in ("verified", "unverified", "author_judgment"):
                    error(field, "verified must be verified, unverified, or author_judgment")
                citations = anchor.get("citations") or []
                if state == "verified":
                    if not citations:
                        add_missing(field, "A verified literature claim needs citations.")
                    problem = evidence_error(anchor.get("evidence"), source_map, material_text, field)
                    if problem:
                        add_missing(field, problem)
                elif state == "author_judgment" and citations:
                    error(field, "Author judgments must not be presented as cited literature findings")
                if state == "unverified":
                    error(field, "Unverified claims cannot be delivered as complete; verify, qualify, or remove them")
                for ref_id in citations:
                    if str(ref_id) not in ref_map:
                        error(field, f"Unknown ref_id: {ref_id}")
                    else:
                        cited_refs.add(str(ref_id))
            for ref_id in sorted(cited_refs):
                ref = ref_map[ref_id]
                for metadata_key in ("title", "authors", "year", "venue"):
                    if ref.get(metadata_key) in (None, "", [], {}):
                        add_missing(f"literature_metadata:{ref_id}:{metadata_key}", "Cited references require source-backed title, authors, year and venue; DOI is optional.")
                if ref.get("metadata_verification") == "externally_verified" and not ref.get("metadata_sources"):
                    add_missing(f"literature_metadata:{ref_id}:verification", "External verification requires actual metadata source URLs.")
    return errors


def text_of(value) -> str:
    value = unwrap(value)
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and "missing_information" in value:
        info = value["missing_information"]
        return f"【待人工确认】{info['field']}：{info['reason']}"
    if isinstance(value, dict):
        return str(value.get("text") or value.get("gap") or value.get("summary") or "")
    if isinstance(value, list):
        return "\n".join(text_of(item) for item in value)
    return "" if value is None else str(value)


def spec_from_values(values: dict, title: str, case_id: str, refs: list[dict]) -> dict:
    background = unwrap(values.get("background"))
    related = unwrap(values.get("related_work"))
    gap = unwrap(values.get("research_gap"))
    contributions = unwrap(values.get("contributions"))
    anchors = unwrap(values.get("citation_anchors"))
    sections = [{"heading": "1 研究背景", "paragraphs": [text_of(background) or "【待人工确认】研究背景尚未提供。"]}]
    paragraphs, rows = [], []
    if isinstance(related, dict):
        paragraphs.append("分组维度：" + "、".join(related.get("grouping_dimensions") or []))
        for group in related.get("groups") or []:
            paragraphs.append(f"{group.get('name', '')}（{group.get('dimension', '')}）：{group.get('comparison', '')}")
            for work in group.get("works") or []:
                rows.append([group.get("name", ""), work.get("ref_id", ""), work.get("conclusion", ""), work.get("applicability", ""), work.get("limitation", "")])
    else:
        paragraphs.append(text_of(related) or "【待人工确认】相关工作尚未提供。")
    sections.append({"heading": "2 相关工作", "paragraphs": paragraphs,
                     "table": {"headers": ["路线/分组", "文献", "结论", "适用条件", "局限"], "rows": rows}})
    if isinstance(gap, dict) and "missing_information" not in gap:
        gap_paras = [gap.get("gap", ""), "本文对应关系：" + str(gap.get("how_this_work_fills", ""))]
        for item in gap.get("derivation") or []:
            gap_paras.append(f"推导：{item.get('from_ref', '')} 的 {item.get('cited_limitation', '')} → {item.get('gap_point', '')}")
        for judgment in gap.get("author_judgment") or []:
            gap_paras.append("作者判断（非文献事实）：" + str(judgment))
    else:
        gap_paras = [text_of(gap) or "【待人工确认】研究空白尚未提供。"]
    sections.append({"heading": "3 研究空白", "paragraphs": gap_paras})
    contribution_paras, contribution_rows = [], []
    if isinstance(contributions, list):
        for index, item in enumerate(contributions):
            if isinstance(item, dict):
                contribution_paras.append(f"（{index + 1}）{item.get('claim', '')} 适用范围：{item.get('scope', '')}")
                contribution_rows.append([item.get("claim", ""), item.get("method_evidence", ""),
                                          "；".join(str(item.get(key, "")) for key in ("figure_evidence", "result_evidence") if item.get(key)), item.get("scope", "")])
    else:
        contribution_paras = [text_of(contributions) or "【待人工确认】贡献尚未提供。"]
    sections.append({"heading": "4 贡献", "paragraphs": contribution_paras,
                     "table": {"headers": ["贡献", "方法证据", "图表/结果证据", "适用范围"], "rows": contribution_rows}})
    anchor_rows = []
    if isinstance(anchors, list):
        for anchor in anchors:
            if isinstance(anchor, dict):
                evidence = anchor.get("evidence") or []
                anchor_rows.append([anchor.get("anchor_id", ""), anchor.get("claim", ""), ";".join(anchor.get("citations") or []),
                                    " | ".join(f"{item.get('source_id', '')}: {item.get('quote', '')}" for item in evidence if isinstance(item, dict)), anchor.get("verified", "")])
    sections.append({"heading": "引用锚点", "paragraphs": ["逐论断核对；author_judgment 不代表文献事实。"],
                     "table": {"headers": ["anchor_id", "论断", "引用", "证据", "状态"], "rows": anchor_rows}})
    ref_rows = [[ref.get("ref_id", ""), ref.get("authors", ""), ref.get("year", ""), ref.get("title", ""),
                 ref.get("venue", ""), ref.get("doi", "") or ref.get("url", ""), ref.get("metadata_verification", "")] for ref in refs]
    sections.append({"heading": "参考文献元数据", "paragraphs": ["仅列出输入材料或显式外部核验记录中的元数据。"],
                     "table": {"headers": ["ref_id", "作者", "年份", "题名", "来源", "DOI/URL", "核验"], "rows": ref_rows}})
    return {"title": title, "meta": [f"case_id: {case_id}", "证据型引言与相关工作；待确认项不得当作事实。"], "sections": sections}


def write_anchor_csv(path: Path, anchors) -> bool:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["anchor_id", "claim", "citations", "source_ids", "quotes", "verified"])
        if isinstance(anchors, list):
            for anchor in anchors:
                if not isinstance(anchor, dict):
                    continue
                evidence = anchor.get("evidence") or []
                writer.writerow([anchor.get("anchor_id", ""), anchor.get("claim", ""), ";".join(anchor.get("citations") or []),
                                 ";".join(str(item.get("source_id", "")) for item in evidence if isinstance(item, dict)),
                                 " | ".join(str(item.get("quote", "")) for item in evidence if isinstance(item, dict)), anchor.get("verified", "")])
    return path.is_file() and path.stat().st_size > 0


def write_audit(output_dir: Path, result: dict, docx_ok: bool, csv_ok: bool, preview_status: str) -> dict:
    checks = [
        {"name": "case_id", "status": "pass" if result.get("case_id") not in ("", "unknown") else "fail"},
        {"name": "output_contract_root_mirror", "status": "pass" if all(key in result or key in RESERVED for key in result.get("contract_fields", {})) else "fail"},
        {"name": "required_information", "status": "pass" if not result.get("missing_information") else "blocked"},
        {"name": "claim_evidence_validation", "status": "pass" if not result.get("validation_errors") else "fail"},
        {"name": "editable_docx", "status": "pass" if docx_ok else "fail"},
        {"name": "citation_csv", "status": "pass" if csv_ok else "fail"},
        {"name": "real_preview", "status": "pass" if preview_status == "rendered" else "warn", "detail": preview_status},
    ]
    report = {"schema": "intro-related-work-writer/delivery-report/2.0", "case_status": result["case_status"], "checks": checks,
              "summary": {"missing": len(result.get("missing_information") or []), "validation_errors": len(result.get("validation_errors") or [])},
              "limitations": result.get("uncertainty", [])}
    write_json(output_dir / "delivery_report.json", report)
    return report


MATERIAL_CONTEXT: list[dict] = []


def run(args) -> int:
    global MATERIAL_CONTEXT
    input_dir, output_dir, work_dir = Path(args.input).resolve(), Path(args.output).resolve(), Path(args.work).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    case_path = input_dir / "case.json"
    if not case_path.is_file():
        raise ValueError("case.json is required under the input directory")
    case = read_json(case_path, strict=True)
    if not isinstance(case, dict):
        raise ValueError("case.json must contain an object")
    parse_path = work_dir / "parse.json"
    if args.reuse:
        cached = read_json(parse_path, strict=True)
        materials = cached.get("material")
        if not isinstance(materials, list):
            raise ValueError("reuse requires a valid work/parse.json")
    else:
        materials = [ingest(path, input_dir) for path in find_materials(input_dir)]
        write_json(parse_path, {"case_id": case.get("case_id") or case.get("id"), "case": case, "material": materials})
        lit_summarize.main(["--parse", str(parse_path), "--out", str(work_dir / "related_work_candidates.json")])
    MATERIAL_CONTEXT = materials
    refs = load_refs(work_dir, materials)
    answers = read_json(work_dir / "answers.json", [])
    if isinstance(answers, dict):
        answers = answers.get("answers", [])
    if not isinstance(answers, list):
        answers = []
    values = read_json(work_dir / "contract_values.json", {})
    if not isinstance(values, dict):
        raise ValueError("contract_values.json must contain an object")
    result, omissions = compose(case, materials, refs, answers, values)
    task_path = input_dir / "task.md"
    result["task"] = task_path.read_text(encoding="utf-8-sig") if task_path.is_file() else str(case.get("task", ""))
    result["change_records"].append({"at": now(), "pass": "reuse" if args.reuse else "first_pass",
                                     "action": "Cached actual materials and mirrored output_contract without inventing content."})
    # Save an honest deliverable before semantic validation or rendering.
    write_json(output_dir / "result.json", result)
    result["validation_errors"] = validate_semantics(result, refs, omissions) if args.reuse else []
    for problem in result["parse"]["errors"]:
        result["uncertainty"].append({"kind": "material_parse", **problem})
    if args.reuse:
        if omissions:
            result["case_status"] = result["status"] = "blocked"
        elif result["validation_errors"]:
            result["case_status"] = result["status"] = "incomplete"
    result["missing_information"] = omissions

    draft_spec = read_json(work_dir / "draft_spec.json")
    if not isinstance(draft_spec, dict) or not isinstance(draft_spec.get("sections"), list):
        draft_spec = spec_from_values(values, str(case.get("title") or case.get("paper_title") or "引言与相关工作"), result["case_id"], refs)
    write_json(work_dir / "docx_spec.used.json", draft_spec)
    docx_ok = False
    try:
        build_docx.build(draft_spec, output_dir / "intro_draft.docx")
        docx_ok = (output_dir / "intro_draft.docx").stat().st_size > 0
    except Exception as exc:
        result["uncertainty"].append({"kind": "docx_build", "detail": f"{type(exc).__name__}: {exc}"})
    csv_ok = write_anchor_csv(output_dir / "citation_anchors.csv", unwrap(result["main_result"].get("citation_anchors")))

    preview_status = "unavailable"
    if docx_ok:
        render_docx.main(["--docx", str(output_dir / "intro_draft.docx"), "--out-dir", str(output_dir / "preview")])
        render_report = read_json(output_dir / "preview" / "render_report.json", {})
        preview_status = "rendered" if render_report.get("status") == "rendered" else "unavailable"
        if preview_status != "rendered":
            result["uncertainty"].append({"kind": "preview", "detail": render_report.get("error", "No real renderer available."),
                                          "required_action": "Inspect the editable DOCX or render it with an available office renderer."})
    if args.reuse and not omissions and not result["validation_errors"] and docx_ok and csv_ok:
        result["case_status"] = result["status"] = "complete"
    result["artifacts"] = {"result": "result.json", "delivery_report": "delivery_report.json",
                           "intro_draft.docx": "intro_draft.docx" if docx_ok else None,
                           "citation_anchors.csv": "citation_anchors.csv" if csv_ok else None,
                           "preview": "preview/" if preview_status == "rendered" else None}
    result["artifacts"] = {key: value for key, value in result["artifacts"].items() if value}
    result["change_records"].append({"at": now(), "pass": "reuse" if args.reuse else "first_pass",
                                     "action": "Built editable artifacts and recorded validation/rendering outcomes.",
                                     "docx": docx_ok, "citation_csv": csv_ok, "preview": preview_status})
    write_json(output_dir / "quality.json", {"case_status": result["case_status"], "parse": result["parse"],
               "contract_fields": len(result["contract_fields"]), "missing_information": len(omissions),
               "citation_anchors": len(unwrap(result["main_result"].get("citation_anchors")) or []) if isinstance(unwrap(result["main_result"].get("citation_anchors")), list) else 0,
               "docx_editable": docx_ok, "preview": preview_status})
    report = write_audit(output_dir, result, docx_ok, csv_ok, preview_status)
    result["delivery"] = {"case_status": result["case_status"], "report": "delivery_report.json"}
    write_json(output_dir / "result.json", result)
    print(f"wrote result.json · case_status={result['case_status']} · parse={result['parse']['status']} · missing={len(omissions)} · docx={docx_ok} · preview={preview_status}")
    return 0


def failure_result(case: dict, exc: Exception) -> dict:
    contract = contract_of(case)
    fields = {key: missing(key, "Execution failed before this field could be supplied.") for key in contract}
    result = {"case_id": str(case.get("case_id") or case.get("id") or "unknown"), "status": "failed", "case_status": "failed",
              "parse": {"status": "failed", "materials_total": 0, "materials_parsed": 0,
                        "errors": [{"error": f"{type(exc).__name__}: {exc}"}]},
              "main_result": {key: missing(key, "Execution failed.") for key in CANONICAL}, "contract_fields": fields,
              "sources": [], "uncertainty": [{"kind": "execution_failure", "detail": f"{type(exc).__name__}: {exc}"}],
              "missing_information": [value["missing_information"] for value in fields.values()],
              "change_records": [{"at": now(), "action": "Top-level failure captured honestly; no scientific content generated."}],
              "error": {"type": type(exc).__name__, "message": str(exc)}, "generated_at": now()}
    for key, value in fields.items():
        if key not in RESERVED:
            result[key] = value
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    parser.add_argument("--reuse", action="store_true")
    args = parser.parse_args()
    try:
        return run(args)
    except Exception as exc:  # ensure a truthful machine-readable failure at the top level
        case = read_json(Path(args.input) / "case.json", {})
        if not isinstance(case, dict):
            case = {}
        result = failure_result(case, exc)
        try:
            write_json(Path(args.output) / "result.json", result)
        except Exception as write_exc:
            print(f"FAILED: {exc}; additionally could not write result.json: {write_exc}", file=sys.stderr)
            return 2
        print(f"FAILED: {type(exc).__name__}: {exc}; wrote honest failed result.json", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
