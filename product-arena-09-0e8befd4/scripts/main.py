#!/usr/bin/env python3
"""Contract-first, two-pass nanopublication workflow.

Pass 1 parses real material and writes an *incomplete* contract-mirrored skeleton.
The agent then writes work/answers.json and work/contract_values.json. Pass 2
(--reuse) verifies every evidence quote against its declared source, runs quality
checks, exports normalized JSON + TriG, and writes an honest case status.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
import export_nanopub  # noqa: E402

CASE_KEYS = ("case_id", "id", "caseId", "task_id")
MATERIAL_EXTS = {".pdf", ".json", ".md", ".txt", ".xml", ".csv", ".bib", ".ris"}
SKIP_INPUT_FILES = {"case.json", "case.yaml", "case.yml", "task.md"}
STRONG_PREDICATES = {
    "causes", "prevents", "improves", "reduces", "increases", "outperforms",
    "beats", "inhibits", "activates", "eliminates", "is_superior_to",
    "导致", "预防", "改善", "降低", "提高", "抑制", "激活", "优于",
}
GENERIC_SUBJECTS = {"it", "this", "the", "we", "they", "该", "其", "这", "此"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {} if default is None else default


def safe_write(path: Path, payload) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n" if isinstance(payload, (dict, list)) else str(payload)
        path.write_text(text, encoding="utf-8")
        return True
    except OSError as exc:
        print(f"WARN: cannot write {path}: {exc}", file=sys.stderr)
        return False


def contract_of(case: dict) -> dict:
    contract = case.get("output_contract") or case.get("output") or {}
    if isinstance(contract, list):
        return {key: {} for key in contract}
    return contract if isinstance(contract, dict) else {}


def is_required(spec: object) -> bool:
    return not (isinstance(spec, dict) and spec.get("required") is False)


def missing_value(value: object) -> bool:
    return value is None or value == "" or value == [] or value == {}


def missing_object(field: str, phase: str, reason: str) -> dict:
    return {"field": field, "required": True, "phase": phase,
            "reason": reason, "action": "read the cited source and supply this exact output_contract key"}


def base_result(case: dict, task_text: str = "") -> dict:
    contract = contract_of(case)
    case_id = str(case.get("case_id") or case.get("id") or case.get("caseId") or "unknown")
    result = {
        "case_id": case_id, "status": "incomplete", "case_status": "incomplete",
        "parse": {"status": "failed", "materials": 0, "parsed_materials": 0, "details": []},
        "task": task_text, "answers": [], "main_result": {}, "contract_fields": {},
        "sources": [], "uncertainty": [], "missing_information": [],
        "artifacts": {}, "change_records": [], "generated_at": now(), "delivery": {},
    }
    for key in contract:
        result["contract_fields"][key] = None
        result[key] = None
    return result


def failed_result(case: dict, task_text: str, message: str, trace: str = "") -> dict:
    result = base_result(case, task_text)
    result.update({"status": "failed", "case_status": "failed", "error": message,
                   "uncertainty": [message], "change_records": [{"at": now(), "event": "fatal_error"}]})
    if trace:
        result["traceback"] = trace
    for key in contract_of(case):
        obj = missing_object(key, "failed", "processing failed before a value could be supplied")
        result["missing_information"].append(obj)
        result["contract_fields"][key] = None
        result[key] = None
    result["main_result"] = {"assertions": [], "evidence_bindings": [], "provenance": {},
                             "quality_checks": [], "machine_readable_export": {}}
    return result


def find_case(input_dir: Path) -> Path | None:
    for name in ("case.json", "case.yaml", "case.yml"):
        path = input_dir / name
        if path.is_file():
            return path
    for path in sorted(input_dir.rglob("*.json")):
        data = load_json(path, {})
        if isinstance(data, dict) and any(key in data for key in CASE_KEYS):
            return path
    return None


def find_material(input_dir: Path) -> list[Path]:
    return [path for path in sorted(input_dir.rglob("*"))
            if path.is_file() and path.name.lower() not in SKIP_INPUT_FILES
            and path.suffix.lower() in MATERIAL_EXTS]


def ingest(path: Path, ocr_mode: str = "never") -> dict:
    ext = path.suffix.lower()
    record = {"path": str(path), "name": path.name, "kind": ext.lstrip("."), "sha256": sha256(path)}
    if ext == ".pdf":
        record["kind"] = "pdf"
        try:
            from pdfdoc import pipeline
            doc = pipeline.parse(str(path), ocr_mode=ocr_mode, max_pages=None)
            record.update({"blocks": doc.get("blocks", []), "metadata": doc.get("metadata", {}),
                           "quality": doc.get("quality", {}), "uncertainties": doc.get("uncertainties", []),
                           "parsed": bool(doc.get("blocks")) and doc.get("status") != "failed",
                           "parse_status": doc.get("status", "failed"), "parser": "pdfdoc"})
        except Exception as exc:  # noqa: BLE001
            record.update({"parsed": False, "parse_status": "failed", "blocks": [],
                           "error": f"{type(exc).__name__}: {exc}"})
    elif ext == ".json":
        try:
            record["data"] = json.loads(path.read_text(encoding="utf-8-sig"))
            record.update({"parsed": True, "parse_status": "ok"})
        except Exception as exc:  # noqa: BLE001
            record.update({"parsed": False, "parse_status": "failed", "error": f"{type(exc).__name__}: {exc}"})
    else:
        try:
            text = path.read_text(encoding="utf-8", errors="strict")
            record["paragraphs"] = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
            record.update({"parsed": True, "parse_status": "ok" if record["paragraphs"] else "partial"})
        except (OSError, UnicodeError) as exc:
            record.update({"parsed": False, "parse_status": "failed", "error": f"{type(exc).__name__}: {exc}"})
    return record


def _json_paragraphs(node, source_id: str, path: str = "") -> list[dict]:
    """Keep structured paragraph ids and text instead of serializing a whole paper."""
    found = []
    if isinstance(node, dict):
        text = node.get("text") or node.get("content") or node.get("body")
        if isinstance(text, str) and text.strip():
            pid = node.get("paragraph_id") or node.get("source_id") or node.get("id")
            if pid and node.get("paragraph_id"):
                anchor = f"{source_id}:{pid}"
            else:
                anchor = f"{source_id}#{path or 'text'}"
            found.append({"source_id": anchor, "material": source_id, "text": text.strip(),
                          "paragraph_id": str(pid or ""), "section": node.get("section") or ""})
        for key, value in node.items():
            if key not in ("text", "content", "body") and isinstance(value, (dict, list)):
                found.extend(_json_paragraphs(value, source_id, f"{path}.{key}" if path else key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(_json_paragraphs(value, source_id, f"{path}[{index}]"))
    return found


def paragraphs_from_material(material: list[dict]) -> list[dict]:
    paragraphs = []
    for record in material:
        if not record.get("parsed"):
            continue
        if record.get("kind") == "pdf":
            for block in record.get("blocks", []):
                text = (block.get("text") or "").strip()
                if text:
                    paragraphs.append({"source_id": block.get("id"), "material": record["name"],
                                       "page": block.get("page"), "bbox": block.get("bbox"),
                                       "section": block.get("section"), "type": block.get("type"),
                                       "role": block.get("role"), "text": text})
        elif record.get("kind") == "json":
            paragraphs.extend(_json_paragraphs(record.get("data"), record["name"]))
        else:
            for index, text in enumerate(record.get("paragraphs", []), 1):
                paragraphs.append({"source_id": f"{record['name']}#p{index}",
                                   "material": record["name"], "text": text})
    return paragraphs


def compact_sources(sources: list[dict]) -> list[dict]:
    """Keep delivery JSON bounded; full text remains in work/sources.jsonl."""
    compact = []
    for source in sources:
        item = {key: value for key, value in source.items() if key != "text"}
        item["quote"] = str(source.get("text") or "")[:300]
        compact.append(item)
    return compact


def write_source_indexes(work_dir: Path, sources: list[dict]) -> None:
    index = [{key: value for key, value in source.items() if key != "text"}
             | {"char_count": len(str(source.get("text") or ""))} for source in sources]
    safe_write(work_dir / "source_index.json", index)
    with (work_dir / "sources.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for source in sources:
            handle.write(json.dumps(source, ensure_ascii=False) + "\n")


def auto_provenance(material: list[dict]) -> dict:
    prov = {"title": "", "authors": [], "year": "", "version": "", "source_type": "",
            "doi": "", "url": "", "identifier": "", "input_path": "", "source_sha256": "", "license": ""}
    for record in material:
        if not record.get("parsed"):
            continue
        prov.update({"source_type": record.get("kind", ""), "input_path": record.get("path", ""),
                     "source_sha256": record.get("sha256", ""),
                     "identifier": "sha256:" + str(record.get("sha256", ""))})
        if record.get("kind") == "pdf":
            meta = record.get("metadata") or {}
            pdf_meta = meta.get("pdf_metadata") or {}
            prov["title"] = meta.get("title") or pdf_meta.get("title") or ""
            prov["authors"] = [a.get("name", "") for a in (meta.get("authors") or []) if a.get("name")]
            prov["version"] = pdf_meta.get("version") or ""
            match = re.search(r"(19|20)\d{2}", record.get("name", ""))
            prov["year"] = match.group(0) if match else ""
        break
    return prov


def merge_provenance(auto: dict, agent: object) -> dict:
    merged = dict(auto)
    if isinstance(agent, dict):
        for key, value in agent.items():
            if value not in (None, "", [], {}):
                merged[key] = value
    return merged


def _norm(value: object) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", str(value or "").lower()).strip()


def _pred_key(value: object) -> str:
    return re.sub(r"\s+", "_", str(value or "").strip().lower())


def verify_quote(binding: dict, sources: list[dict]) -> dict:
    """Resolve a quote only inside its declared source; never relocate silently."""
    result = dict(binding)
    quote = str(result.get("quote") or "")
    source_id = str(result.get("source_id") or result.get("evidence_id") or "")
    candidates = [s for s in sources if not source_id or str(s.get("source_id")) == source_id]
    exact_quote = quote.strip()
    normalized_quote = re.sub(r"\s+", " ", exact_quote)
    for source in candidates:
        text = str(source.get("text") or "")
        start = text.find(exact_quote) if exact_quote else -1
        method = "exact"
        if start < 0:
            normalized_text = re.sub(r"\s+", " ", text)
            start = normalized_text.find(normalized_quote) if normalized_quote else -1
            method = "normalized_whitespace"
        if start >= 0:
            length = len(exact_quote) if method == "exact" else len(normalized_quote)
            result["verified"] = True
            result["verification"] = {"status": "ok", "method": method,
                                      "matched_source_id": source.get("source_id"),
                                      "char_start": start, "char_end": start + length,
                                      "offset_basis": "original" if method == "exact" else method}
            position = dict(result.get("position") or {})
            position.setdefault("source_id", source.get("source_id"))
            if source.get("page") is not None:
                position.setdefault("page", source.get("page"))
            if source.get("bbox") is not None:
                position.setdefault("bbox", source.get("bbox"))
            position["char_start"] = start
            position["char_end"] = start + length
            position["offset_basis"] = result["verification"]["offset_basis"]
            result["position"] = position
            return result
    result["verified"] = False
    result["verification"] = {"status": "failed", "method": "declared_source_substring",
                              "reason": "quote absent, empty, or not present in the declared source_id"}
    return result


def verify_answers(answers, sources: list[dict]) -> list[dict]:
    raw = answers.get("answers", []) if isinstance(answers, dict) else answers
    output = []
    for answer in raw if isinstance(raw, list) else []:
        if not isinstance(answer, dict):
            continue
        result = dict(answer)
        result["evidence"] = [verify_quote(dict(evidence), sources)
                              for evidence in (answer.get("evidence") or []) if isinstance(evidence, dict)]
        output.append(result)
    return output


def auto_quality_checks(assertions: list, bindings: list, relation_vocab: dict | None = None) -> list[dict]:
    checks = []
    assertions = assertions if isinstance(assertions, list) else []
    bindings = bindings if isinstance(bindings, list) else []
    allowed = {_pred_key(key) for key in ((relation_vocab or {}).get("relations") or {})}
    bound: dict[str, list[dict]] = {}
    for binding in bindings:
        if isinstance(binding, dict):
            bound.setdefault(str(binding.get("assertion_id") or binding.get("assertion") or ""), []).append(binding)

    def add(aid: str, kind: str, severity: str, basis: str, detail: str, suggestion: str):
        checks.append({"id": f"qc-{aid}-{kind}", "assertion_id": aid, "check_type": kind,
                       "severity": severity, "verdict": "fail", "basis": basis,
                       "detail": detail, "suggestion": suggestion})

    for index, assertion in enumerate(assertions):
        if not isinstance(assertion, dict):
            continue
        aid = str(assertion.get("id") or assertion.get("assertion_id") or f"a{index + 1}")
        subject, obj = _norm(assertion.get("subject")), _norm(assertion.get("object"))
        predicate_raw = str(assertion.get("predicate") or "").strip()
        predicate = _pred_key(predicate_raw)
        condition, qualifier = _norm(assertion.get("condition")), _norm(assertion.get("qualifier"))
        evidence = bound.get(aid, [])
        quotes = [_norm(item.get("quote")) for item in evidence]
        combined = " ".join(quotes)
        if predicate in STRONG_PREDICATES and not condition and not qualifier:
            add(aid, "overbroad", "warn", "strong predicate AND empty condition AND empty qualifier",
                predicate, "restore the source population, setup, effect size or scope")
        if not evidence:
            add(aid, "insufficient_evidence", "error", "no binding references assertion_id",
                "no evidence", "add a minimal supporting quote and source position")
        elif not any(item.get("verified") for item in evidence):
            add(aid, "quote_not_verified", "error", "no quote resolved in its declared source",
                "all quote checks failed", "copy a verbatim contiguous span from the cited block")
        elif not any(item.get("verified") and (item.get("relation") or "supports") == "supports" for item in evidence):
            add(aid, "insufficient_evidence", "error", "no verified binding with relation=supports",
                "context or contradiction alone cannot establish the assertion", "add verified supporting evidence or withdraw the claim")
        elif not any((item.get("evidence_type") or item.get("type") or "direct") == "direct" for item in evidence):
            if len(combined) < 15:
                add(aid, "insufficient_evidence", "warn", "only inferred evidence and quote shorter than 15 characters",
                    "weak indirect support", "add all spans needed for the explicit inference")
        if any(item.get("verified") and (item.get("evidence_type") or item.get("type")) in ("inferred", "indirect")
               and not str(item.get("minimality_rationale") or "").strip() for item in evidence):
            add(aid, "insufficient_evidence", "error", "verified inferred evidence lacks an explicit inference rationale",
                "missing inference steps", "list every inference step and all necessary source spans")
        if subject and combined and subject not in combined and subject not in GENERIC_SUBJECTS:
            add(aid, "subject_confusion", "warn", "normalized subject absent from normalized quotes",
                subject, "align subject wording or extend the quote")
        if not evidence or any(not item.get("source_id") or not isinstance(item.get("position"), dict) or not item.get("position") for item in evidence):
            add(aid, "missing_source", "error", "binding lacks source_id or non-empty position",
                aid, "provide source_id and position for every binding")
        if predicate_raw and allowed and predicate not in allowed:
            add(aid, "relation_type_error", "warn", "predicate absent from relation-vocab.json",
                predicate_raw, "map to a controlled relation and preserve raw wording in text")
        if subject and obj and subject == obj:
            add(aid, "subject_confusion", "error", "normalized subject equals object",
                subject, "separate the entities or justify an explicit self relation")
    return checks


def render_document_md(sources: list[dict]) -> str:
    lines = ["# Parsed material", ""]
    for source in sources:
        location = f"p.{source['page']} " if source.get("page") is not None else ""
        lines.extend([f"## {location}`{source.get('source_id')}`", "", source.get("text", ""), ""])
    if not sources:
        lines.append("(no paragraph text extracted)")
    return "\n".join(lines).strip() + "\n"


def render_checklist_md(assertions: list, bindings: list, provenance: dict) -> str:
    by_id = {}
    for binding in bindings:
        by_id.setdefault(str(binding.get("assertion_id") or ""), []).append(binding)
    lines = ["# Nanopublication assertion checklist", "",
             f"Title: {provenance.get('title') or '(unreported)'}",
             f"DOI: {provenance.get('doi') or '(unreported)'}", ""]
    for assertion in assertions:
        aid = str(assertion.get("id") or "")
        lines.extend([f"## {aid}", "", f"- {assertion.get('subject')} —{assertion.get('predicate')}→ {assertion.get('object')}",
                      f"- Condition: {assertion.get('condition') or '(none)'}",
                      f"- Qualifier: {assertion.get('qualifier') or '(none)'}",
                      f"- Assertion: {assertion.get('text') or ''}"])
        for binding in by_id.get(aid, []):
            lines.append(f"- Evidence `{binding.get('source_id')}` verified={binding.get('verified')} "
                         f"type={binding.get('evidence_type')}: {binding.get('quote')}")
        lines.append("")
    return "\n".join(lines)


def docx_spec(assertions: list, bindings: list, provenance: dict) -> dict:
    rows = [[a.get("id"), a.get("subject"), a.get("predicate"), a.get("object"),
             a.get("condition"), a.get("qualifier"), a.get("text")] for a in assertions]
    evidence_rows = [[b.get("assertion_id"), b.get("source_id"), b.get("evidence_type"),
                      b.get("verified"), b.get("quote")] for b in bindings]
    return {"title": "Nanopublication assertion checklist",
            "meta": [f"Title: {provenance.get('title') or '(unreported)'}",
                     f"DOI: {provenance.get('doi') or '(unreported)'}"],
            "sections": [{"heading": "Assertions", "table": {
                "headers": ["id", "subject", "predicate", "object", "condition", "qualifier", "text"], "rows": rows}},
                {"heading": "Evidence", "table": {
                    "headers": ["assertion", "source", "type", "verified", "quote"], "rows": evidence_rows}}]}


def audit(result: dict, output_dir: Path, artifact_names: list[str]) -> dict:
    contract = result.get("contract_fields", {})
    mirrored = all(key in result and result[key] == value for key, value in contract.items())
    assertions = result.get("main_result", {}).get("assertions", [])
    bindings = result.get("main_result", {}).get("evidence_bindings", [])
    checks = [
        {"name": "identity_and_status", "status": "pass" if result.get("case_id") and result.get("status") == result.get("case_status") else "fail"},
        {"name": "parse_status_separate", "status": "pass" if (result.get("parse") or {}).get("status") in ("ok", "partial", "failed") else "fail"},
        {"name": "contract_root_mirror", "status": "pass" if mirrored else "fail"},
        {"name": "required_fields", "status": "pass" if not result.get("missing_information") else "fail"},
        {"name": "assertions_and_evidence", "status": "pass" if assertions and bindings else "fail"},
        {"name": "quotes_verified", "status": "pass" if bindings and all(b.get("verified") for b in bindings) else "fail"},
        {"name": "dual_serialization", "status": "pass" if all((output_dir / name).is_file() for name in ("nanopublications.json", "nanopublications.trig")) else "fail"},
    ]
    for name in artifact_names:
        checks.append({"name": f"artifact:{name}", "status": "pass" if (output_dir / name).is_file() else "warn"})
    failed = sum(check["status"] == "fail" for check in checks)
    warnings = sum(check["status"] == "warn" for check in checks)
    report = {"schema": "nanopub-extractor/delivery-report/2.0", "status": result.get("case_status"),
              "summary": {"checks": len(checks), "failed": failed, "warnings": warnings,
                          "contract_total": len(contract),
                          "contract_missing": [m["field"] for m in result.get("missing_information", [])]},
              "checks": checks}
    safe_write(output_dir / "delivery_report.json", report)
    return report


def run(args) -> int:
    input_dir, output_dir, work_dir = Path(args.input).resolve(), Path(args.output).resolve(), Path(args.work).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    case_path = find_case(input_dir)
    if case_path is None:
        result = failed_result({}, "", "no case.json under the input directory")
        safe_write(output_dir / "result.json", result)
        return 1
    case = load_json(case_path, None)
    if not isinstance(case, dict):
        result = failed_result({}, "", f"case file is not valid JSON object: {case_path}")
        safe_write(output_dir / "result.json", result)
        return 1
    task_path = input_dir / "task.md"
    task_text = task_path.read_text(encoding="utf-8") if task_path.is_file() else ""
    early = base_result(case, task_text)
    early["missing_information"] = [missing_object(key, "first_pass", "source parsing is in progress")
                                    for key in contract_of(case)]
    early["uncertainty"] = ["early contract checkpoint; source parsing has not completed"]
    safe_write(output_dir / "result.json", early)
    cache_path = work_dir / "parse.json"
    if args.reuse and cache_path.is_file():
        cached = load_json(cache_path, {})
        material = cached.get("material", []) if isinstance(cached, dict) else []
    else:
        material = [ingest(path, args.ocr) for path in find_material(input_dir)]
        safe_write(cache_path, {"case_id": case.get("case_id") or case.get("id"), "case": case, "material": material})
    sources = paragraphs_from_material(material)
    write_source_indexes(work_dir, sources)
    parsed_count = sum(bool(record.get("parsed")) for record in material)
    if not material or parsed_count == 0 or not sources:
        parse_status = "failed"
    elif parsed_count < len(material) or any(record.get("parse_status") == "partial" for record in material):
        parse_status = "partial"
    else:
        parse_status = "ok"
    result = base_result(case, task_text)
    result["parse"] = {"status": parse_status, "materials": len(material), "parsed_materials": parsed_count,
                       "details": [{"name": m.get("name"), "status": m.get("parse_status"),
                                    "sha256": m.get("sha256"), "error": m.get("error", "")} for m in material]}
    result["sources"] = compact_sources(sources)
    result["uncertainty"] = [f"{m.get('name')}: {m.get('error') or 'partial parse'}"
                             for m in material if not m.get("parsed") or m.get("parse_status") == "partial"]
    for record in material:
        result["uncertainty"].extend(f"{record.get('name')}: {item}" for item in record.get("uncertainties", []))
    result["change_records"] = [{"at": now(), "event": "parse_reused" if args.reuse else "parsed",
                                "parse_status": parse_status, "sources": len(sources)}]
    contract = contract_of(case)
    relation_vocab = load_json(SCRIPTS_DIR.parent / "assets" / "relation-vocab.json", {})
    if parse_status == "failed":
        result.update(failed_result(case, task_text, "no usable source material could be parsed"))
        result["parse"]["details"] = [{"name": m.get("name"), "status": m.get("parse_status"),
                                       "error": m.get("error", "")} for m in material]
        safe_write(output_dir / "result.json", result)
        return 1

    if not args.reuse:
        result["status"] = result["case_status"] = "incomplete"
        result["missing_information"] = [missing_object(key, "first_pass", "awaiting agent extraction in pass 2") for key in contract]
        result["uncertainty"].append("skeleton is intentionally incomplete; write contract_values.json and answers.json, then run --reuse")
        safe_write(output_dir / "result.json", result)
        safe_write(output_dir / "document.json", {"material": material, "sources": sources})
        (output_dir / "document.md").write_text(render_document_md(sources), encoding="utf-8")
        result["delivery"] = audit(result, output_dir, [])
        result["verification"] = {"schema": "nanopub-extractor/verification/1.0",
                                  "summary": result["delivery"]["summary"], "checks": result["delivery"]["checks"]}
        safe_write(output_dir / "result.json", result)
        print(f"case_status=incomplete parse={parse_status} contract=0/{len(contract)} sources={len(sources)}")
        return 0

    answers = verify_answers(load_json(work_dir / "answers.json", []), sources)
    values = load_json(work_dir / "contract_values.json", {})
    if not isinstance(values, dict):
        values = {}
    for key in contract:
        result["contract_fields"][key] = values.get(key)
        result[key] = values.get(key)
    assertions = values.get("assertions") if isinstance(values.get("assertions"), list) else []
    raw_bindings = values.get("evidence_bindings") if isinstance(values.get("evidence_bindings"), list) else []
    bindings = [verify_quote(dict(binding), sources) for binding in raw_bindings if isinstance(binding, dict)]
    provenance = merge_provenance(auto_provenance(material), values.get("provenance"))
    checks = auto_quality_checks(assertions, bindings, relation_vocab)
    if isinstance(values.get("quality_checks"), list):
        checks.extend(item for item in values["quality_checks"] if isinstance(item, dict))
    export = export_nanopub.build_export(result["case_id"], assertions, bindings, provenance, checks)
    overlays = {"assertions": assertions, "evidence_bindings": bindings, "provenance": provenance,
                "quality_checks": checks, "machine_readable_export": export}
    for key, value in overlays.items():
        if key in contract:
            result["contract_fields"][key] = value
            result[key] = value
    missing = []
    for key, spec in contract.items():
        value = result["contract_fields"].get(key)
        # An empty quality_checks list is a valid all-pass result, not a missing field.
        if key == "quality_checks" and value == []:
            continue
        if is_required(spec) and missing_value(value):
            missing.append(missing_object(key, "second_pass", "required output_contract value is null or empty"))
    result["missing_information"] = missing
    result["main_result"] = {**overlays, **{key: value for key, value in result["contract_fields"].items() if key not in overlays}}
    result["answers"] = answers
    answer_quote_failed = any(not evidence.get("verified") for answer in answers for evidence in answer.get("evidence", []))
    if missing:
        result["status"] = result["case_status"] = "blocked"
    elif parse_status == "partial" or any(c.get("severity") == "error" for c in checks) or not all(b.get("verified") for b in bindings) or answer_quote_failed:
        result["status"] = result["case_status"] = "incomplete"
    else:
        result["status"] = result["case_status"] = "complete"
    result["uncertainty"].extend(f"{m['field']}: {m['reason']}" for m in missing)
    result["uncertainty"].extend(f"quote not verified: {b.get('id') or b.get('assertion_id')}" for b in bindings if not b.get("verified"))
    if answer_quote_failed:
        result["uncertainty"].append("one or more answer evidence quotes did not resolve in their declared sources")
    for field in ("title", "authors", "year", "version", "doi"):
        if missing_value(provenance.get(field)):
            result["uncertainty"].append(f"publication metadata unreported or unresolved: provenance.{field}")
    result["change_records"].append({"at": now(), "event": "agent_values_merged", "missing_fields": [m["field"] for m in missing]})
    result["artifacts"] = {"document_json": "document.json", "document_markdown": "document.md",
                           "nanopublications_json": "nanopublications.json", "nanopublications_trig": "nanopublications.trig"}
    safe_write(output_dir / "result.json", result)  # honest checkpoint before optional renderers
    safe_write(output_dir / "document.json", {"material": material, "sources": sources})
    (output_dir / "document.md").write_text(render_document_md(sources), encoding="utf-8")
    export_nanopub.write_exports(export, output_dir / "nanopublications.json", output_dir / "nanopublications.trig")
    try:
        import build_docx
        (output_dir / "assertion_list.md").write_text(render_checklist_md(assertions, bindings, provenance), encoding="utf-8")
        build_docx.build(docx_spec(assertions, bindings, provenance), output_dir / "assertion_list.docx")
        result["artifacts"].update({"assertion_list_md": "assertion_list.md", "assertion_list_docx": "assertion_list.docx"})
    except Exception as exc:  # noqa: BLE001
        result["uncertainty"].append(f"optional DOCX checklist unavailable: {type(exc).__name__}: {exc}")
    result["uncertainty"].append("DOCX PDF/PNG preview was not rendered by this script; use the runtime office-renderer when required")
    result["change_records"].append({"at": now(), "event": "exports_written", "formats": ["json", "trig"]})
    result["delivery"] = audit(result, output_dir, list(result["artifacts"].values()))
    result["verification"] = {"schema": "nanopub-extractor/verification/1.0",
                              "summary": result["delivery"]["summary"], "checks": result["delivery"]["checks"]}
    safe_write(output_dir / "result.json", result)
    print(f"case_status={result['case_status']} parse={parse_status} assertions={len(assertions)} "
          f"bindings={len(bindings)} missing={len(missing)} delivery={result['delivery']['status']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    parser.add_argument("--ocr", choices=["auto", "never", "force"], default="never")
    parser.add_argument("--reuse", action="store_true")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except Exception as exc:  # noqa: BLE001 - top-level honesty barrier
        output_dir = Path(args.output).resolve()
        case = load_json(Path(args.input).resolve() / "case.json", {})
        task_path = Path(args.input).resolve() / "task.md"
        task = task_path.read_text(encoding="utf-8") if task_path.is_file() else ""
        result = failed_result(case if isinstance(case, dict) else {}, task,
                               f"unhandled {type(exc).__name__}: {exc}", traceback.format_exc(limit=8))
        safe_write(output_dir / "result.json", result)
        print(f"FAILED: {type(exc).__name__}: {exc}; honest failed result.json written", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
