#!/usr/bin/env python3
"""Two-pass, contract-first builder for a two-paper JATS literature graph.

Pass 1 indexes the real structured papers and writes an incomplete skeleton.
The agent supplies entities, relations, merge decisions and query specifications.
Pass 2 verifies source_id + paragraph_id + quote, executes queries, exports the
machine graph, and mirrors every output_contract key at the result.json root.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import traceback
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
import kg_export  # noqa: E402
import query as kgquery  # noqa: E402

MATERIAL_NAMES = ("corpus-manifest.json", "material.json", "primary-material.json",
                  "secondary-material.json", "secondary-publisher.xml")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return default


def norm(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).lower().replace("\u00ad", "-")
    return re.sub(r"\s+", " ", text).strip()


def contains(haystack: str, needle: str) -> bool:
    return bool(norm(needle)) and norm(needle) in norm(haystack)


def safe_write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def contract_of(case: dict) -> dict:
    fields = case.get("output_contract") or case.get("output") or {}
    if isinstance(fields, list):
        return {key: {} for key in fields}
    return fields if isinstance(fields, dict) else {}


def is_required(spec: object) -> bool:
    return not (isinstance(spec, dict) and spec.get("required") is False)


def missing_value(value: object) -> bool:
    return value is None or value == "" or value == [] or value == {}


def missing_object(field: str, phase: str, reason: str) -> dict:
    return {"field": field, "required": True, "phase": phase, "reason": reason,
            "action": "supply the exact output_contract key from the two-paper evidence"}


def base_result(case: dict, task_text: str = "") -> dict:
    result = {
        "case_id": str(case.get("case_id") or case.get("id") or "unknown"),
        "status": "incomplete", "case_status": "incomplete",
        "parse": {"status": "failed", "materials": 0, "parsed_materials": 0, "details": []},
        "task": task_text, "answers": [], "entities": [], "relations": [],
        "source_bindings": [], "queries": [], "merge_conflict_records": [], "graph_export": {},
        "main_result": {}, "contract_fields": {}, "sources": [], "uncertainty": [],
        "missing_information": [], "artifacts": {}, "change_records": [],
        "generated_at": now(), "delivery": {},
    }
    for key in contract_of(case):
        result["contract_fields"][key] = None
        result[key] = None
    return result


def failed_result(case: dict, task_text: str, message: str, trace: str = "") -> dict:
    result = base_result(case, task_text)
    result.update({"status": "failed", "case_status": "failed", "error": message,
                   "uncertainty": [message], "change_records": [{"at": now(), "event": "fatal_error"}]})
    if trace:
        result["traceback"] = trace
    result["missing_information"] = [missing_object(key, "failed", "processing failed before extraction")
                                     for key in contract_of(case)]
    return result


def find_case(input_dir: Path) -> Path | None:
    for name in ("case.json", "case.yaml", "case.yml"):
        path = input_dir / name
        if path.is_file():
            return path
    return None


def find_materials(input_dir: Path) -> list[Path]:
    ordered = [input_dir / name for name in MATERIAL_NAMES if (input_dir / name).is_file()]
    skip = {"case.json", "case.yaml", "case.yml", "task.md"}
    for path in sorted(input_dir.rglob("*")):
        if path.is_file() and path.name.lower() not in skip and path.suffix.lower() in {".json", ".xml", ".md", ".txt", ".csv"} and path not in ordered:
            ordered.append(path)
    return ordered


def ingest(path: Path) -> dict:
    record = {"path": str(path), "name": path.name, "kind": path.suffix.lower().lstrip("."),
              "sha256": sha(path)}
    if path.suffix.lower() == ".json":
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, (dict, list)):
                raise ValueError("JSON root must be object or array")
            record.update({"data": data, "parsed": True, "parse_status": "ok"})
        except Exception as exc:  # noqa: BLE001
            record.update({"data": {}, "parsed": False, "parse_status": "failed",
                           "error": f"{type(exc).__name__}: {exc}"})
    else:
        try:
            text = path.read_text(encoding="utf-8", errors="strict")
            record.update({"text": text, "parsed": bool(text.strip()),
                           "parse_status": "ok" if text.strip() else "partial"})
        except (OSError, UnicodeError) as exc:
            record.update({"text": "", "parsed": False, "parse_status": "failed",
                           "error": f"{type(exc).__name__}: {exc}"})
    return record


def parse_manifest(record: dict | None) -> list[dict]:
    data = (record or {}).get("data") or {}
    if isinstance(data, list):
        raw = data
    elif isinstance(data, dict):
        raw = data.get("papers") or data.get("documents") or data.get("corpus") or data.get("sources") or []
        if isinstance(raw, dict):
            raw = list(raw.values())
    else:
        raw = []
    papers = []
    for paper in raw if isinstance(raw, list) else []:
        if isinstance(paper, dict):
            papers.append({
                "source_id": str(paper.get("source_id") or paper.get("id") or paper.get("doi") or ""),
                "doi": paper.get("doi") or "", "title": paper.get("title") or "",
                "authors": paper.get("authors") or [], "license": paper.get("license") or "",
                "source_hash": paper.get("source_hash") or paper.get("sha256") or "",
            })
    return papers


def find_paragraphs(node, section: str = "") -> list[dict]:
    out = []
    if isinstance(node, dict):
        pid = node.get("paragraph_id") or node.get("pid") or node.get("id")
        text = node.get("text") or node.get("content") or node.get("body")
        if pid and isinstance(text, str) and text.strip():
            out.append({"paragraph_id": str(pid), "text": text.strip(),
                        "section": node.get("section") or node.get("section_title") or section})
            return out
        for key, value in node.items():
            if key in ("text", "quote", "content", "body"):
                continue
            next_section = value if key in ("section", "section_title") and isinstance(value, str) else section
            out.extend(find_paragraphs(value, next_section))
    elif isinstance(node, list):
        for item in node:
            out.extend(find_paragraphs(item, section))
    return out


def resolve_source_id(data: dict, default: str, papers: list[dict]) -> str:
    if not isinstance(data, dict):
        return default
    doi, title = norm(data.get("doi")), norm(data.get("title"))
    for paper in papers:
        if doi and norm(paper.get("doi")) == doi:
            return paper.get("source_id") or paper.get("doi") or default
        if title and norm(paper.get("title")) == title:
            return paper.get("source_id") or paper.get("doi") or default
    return str(data.get("source_id") or default)


def index_records(data) -> list[dict]:
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if not isinstance(data, dict):
        return []
    raw = data.get("paragraphs") or data.get("items") or data.get("index") or []
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def paper_meta(data: dict, papers: list[dict], source: str, case: dict, is_primary: bool) -> dict:
    data = data if isinstance(data, dict) else {}
    listed = next((p for p in papers if p.get("source_id") == source), {})
    # Root DOI/title/authors belong exclusively to primary-material.json.
    root = case if is_primary else {}
    return {
        "source_id": source,
        "doi": data.get("doi") or listed.get("doi") or root.get("doi") or "",
        "title": data.get("title") or listed.get("title") or root.get("title") or "",
        "authors": data.get("authors") or listed.get("authors") or root.get("authors") or [],
        "license": data.get("license") or listed.get("license") or "",
        "source_hash": listed.get("source_hash") or "",
    }


def build_paragraph_index(manifest: dict | None, index_rec: dict | None,
                          primary_rec: dict | None, secondary_rec: dict | None,
                          case: dict) -> tuple[list[dict], list[dict]]:
    papers = parse_manifest(manifest)
    known = {p["source_id"] for p in papers}
    for rec, default in ((primary_rec, "primary"), (secondary_rec, "secondary")):
        if rec and rec.get("parsed"):
            source = resolve_source_id(rec.get("data") or {}, default, papers)
            if source not in known:
                papers.append({"source_id": source, "doi": "", "title": "", "authors": [],
                               "license": "", "source_hash": rec.get("sha256", "")})
                known.add(source)
    by_key = {}
    for item in index_records((index_rec or {}).get("data")):
        source = str(item.get("source_id") or item.get("paper") or "")
        pid = str(item.get("paragraph_id") or item.get("pid") or item.get("id") or "")
        if source and pid:
            by_key[(source, pid)] = {"source_id": source, "paragraph_id": pid,
                                     "text": item.get("text") or item.get("quote") or item.get("short_quote") or "",
                                     "section": item.get("section") or ""}
    resolved = {}
    for rec, default in ((primary_rec, "primary"), (secondary_rec, "secondary")):
        if not rec or not rec.get("parsed"):
            continue
        data = rec.get("data") or {}
        source = resolve_source_id(data, default, papers)
        resolved[default] = (source, data)
        for para in find_paragraphs(data):
            key = (source, para["paragraph_id"])
            existing = by_key.get(key, {})
            # Full paper text takes precedence over a short index quote.
            by_key[key] = {"source_id": source, "paragraph_id": para["paragraph_id"],
                           "text": para["text"] or existing.get("text", ""),
                           "section": para.get("section") or existing.get("section", "")}
    enriched = []
    for paper in papers:
        source = paper.get("source_id") or ""
        primary_data = resolved.get("primary", (None, {}))[1] if resolved.get("primary", (None,))[0] == source else {}
        secondary_data = resolved.get("secondary", (None, {}))[1] if resolved.get("secondary", (None,))[0] == source else {}
        is_primary = bool(primary_data) or (not secondary_data and source == "primary")
        enriched.append(paper_meta(primary_data or secondary_data, papers, source, case, is_primary))
    paragraphs = sorted(by_key.values(), key=lambda p: (p["source_id"], p["paragraph_id"]))
    return paragraphs, enriched


def verify_quote(quote: str, paragraphs: list[dict], source_id=None, paragraph_id=None) -> dict | None:
    if not str(quote or "").strip():
        return None
    candidates = paragraphs
    if source_id:
        candidates = [p for p in candidates if str(p.get("source_id")) == str(source_id)]
    if paragraph_id:
        # A declared wrong paragraph is an error; never rescue it from another paragraph.
        candidates = [p for p in candidates if str(p.get("paragraph_id")) == str(paragraph_id)]
    return next((p for p in candidates if contains(p.get("text", ""), quote)), None)


def verify_anchor(anchor: dict, paragraphs: list[dict], label: str, unresolved: list[str]) -> dict:
    result = dict(anchor)
    hit = verify_quote(result.get("quote", ""), paragraphs, result.get("source_id"), result.get("paragraph_id"))
    result["verified"] = bool(hit)
    result["verification"] = {"status": "ok" if hit else "failed",
                              "method": "normalized substring within declared source_id and paragraph_id"}
    if not hit:
        unresolved.append(f"{label}: quote not located in declared source_id + paragraph_id")
    return result


def verify_entity(entity: dict, paragraphs: list[dict], unresolved: list[str]) -> dict:
    result = verify_anchor(entity, paragraphs, f"entity {entity.get('id')}", unresolved)
    result["evidence_note"] = (f"{entity.get('source_id')}/{entity.get('paragraph_id')}"
                               if result["verified"] else "declared quote/location did not resolve")
    return result


def verify_relation(relation: dict, paragraphs: list[dict], unresolved: list[str]) -> dict:
    result = dict(relation)
    result["evidence"] = [verify_anchor(ev, paragraphs, f"relation {relation.get('id')}", unresolved)
                          for ev in (relation.get("evidence") or []) if isinstance(ev, dict)]
    if not result["evidence"]:
        unresolved.append(f"relation {relation.get('id')}: no evidence")
    return result


def verify_answers(answers, paragraphs: list[dict], unresolved: list[str]) -> list[dict]:
    raw = answers.get("answers", []) if isinstance(answers, dict) else answers
    output = []
    for answer in raw if isinstance(raw, list) else []:
        if not isinstance(answer, dict):
            continue
        result = dict(answer)
        result["evidence"] = [verify_anchor(ev, paragraphs, "answer evidence", unresolved)
                              for ev in (answer.get("evidence") or []) if isinstance(ev, dict)]
        output.append(result)
    return output


def verify_merge_records(records: list, paragraphs: list[dict], unresolved: list[str]) -> list[dict]:
    output = []
    for record in records:
        if not isinstance(record, dict):
            continue
        result = dict(record)
        result["evidence"] = [verify_anchor(ev, paragraphs, f"merge record {record.get('id')}", unresolved)
                              for ev in (record.get("evidence") or []) if isinstance(ev, dict)]
        if not norm(record.get("basis")):
            unresolved.append(f"merge record {record.get('id')}: basis is required")
        if not result["evidence"]:
            unresolved.append(f"merge record {record.get('id')}: evidence is required")
        output.append(result)
    return output


def unwrap(value):
    return value.get("value") if isinstance(value, dict) and "value" in value else value


def as_list(value) -> list:
    value = unwrap(value)
    if isinstance(value, dict):
        for key in ("entities", "relations", "items", "nodes", "edges", "queries", "records"):
            if isinstance(value.get(key), list):
                return value[key]
        return []
    return value if isinstance(value, list) else []


def detect_key(contract: dict, canonical: str, pattern: str) -> str | None:
    if canonical in contract:
        return canonical
    return next((key for key in contract if re.search(pattern, re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", str(key).lower()))), None)


def derived_bindings(entities: list, relations: list) -> list[dict]:
    bindings = []
    for entity in entities:
        bindings.append({"target_type": "entity", "target_id": entity.get("id"),
                         "source_id": entity.get("source_id"), "paragraph_id": entity.get("paragraph_id"),
                         "quote": entity.get("quote"), "strength": entity.get("strength", "")})
    for relation in relations:
        for evidence in relation.get("evidence") or []:
            bindings.append({"target_type": "relation", "target_id": relation.get("id"),
                             "source_id": evidence.get("source_id"), "paragraph_id": evidence.get("paragraph_id"),
                             "quote": evidence.get("quote"), "strength": evidence.get("strength", "")})
    return bindings


def dedupe_bindings(bindings: list) -> list[dict]:
    output, seen = [], set()
    for binding in bindings:
        if not isinstance(binding, dict):
            continue
        key = tuple(norm(binding.get(k)) for k in ("target_type", "target_id", "source_id", "paragraph_id", "quote"))
        if key not in seen:
            seen.add(key)
            output.append(binding)
    return output


def sources_from_paragraphs(paragraphs: list[dict]) -> list[dict]:
    # Full JATS paragraphs belong in work/paragraphs.jsonl, not duplicated in
    # the verifier-facing result.json.
    return [{"source_id": p.get("source_id", ""), "paragraph_id": p.get("paragraph_id", ""),
             "kind": "jats_paragraph", "section": p.get("section", ""),
             "quote": str(p.get("text") or "")[:300]} for p in paragraphs]


def write_paragraph_indexes(work_dir: Path, paragraphs: list[dict]) -> None:
    index = [{"source_id": p.get("source_id", ""), "paragraph_id": p.get("paragraph_id", ""),
              "section": p.get("section", ""), "char_count": len(str(p.get("text") or ""))}
             for p in paragraphs]
    safe_write(work_dir / "paragraph_index.json", index)
    with (work_dir / "paragraphs.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for paragraph in paragraphs:
            handle.write(json.dumps(paragraph, ensure_ascii=False) + "\n")


def graph_issues(graph: dict) -> list[str]:
    issues = []
    nodes, edges = graph.get("nodes", []), graph.get("edges", [])
    entity_types = set((load_json(SCRIPTS_DIR.parent / "assets" / "entity-vocab.json", {}).get("types") or {}))
    relation_types = set((load_json(SCRIPTS_DIR.parent / "assets" / "relation-vocab.json", {}).get("types") or {}))
    strengths = {"direct", "indirect", "review_statement", "hypothesis", ""}
    ids = [str(n.get("id") or "") for n in nodes]
    if any(not value for value in ids):
        issues.append("entity with empty id")
    if len(ids) != len(set(ids)):
        issues.append("duplicate entity ids")
    node_ids = set(ids)
    for node in nodes:
        if not node.get("verified"):
            issues.append(f"entity {node.get('id')} is not verified")
        if entity_types and node.get("type") not in entity_types:
            issues.append(f"entity {node.get('id')} has a type outside entity-vocab.json")
    for edge in edges:
        if str(edge.get("subject")) not in node_ids or str(edge.get("object")) not in node_ids:
            issues.append(f"relation {edge.get('id')} has a dangling endpoint")
        if relation_types and edge.get("type") not in relation_types:
            issues.append(f"relation {edge.get('id')} has a type outside relation-vocab.json")
        if not edge.get("evidence") or not any(ev.get("verified") for ev in edge.get("evidence", [])):
            issues.append(f"relation {edge.get('id')} lacks verified evidence")
        for anchor in edge.get("evidence", []):
            if anchor.get("strength", "") not in strengths:
                issues.append(f"relation {edge.get('id')} has an unknown evidence strength")
    targets = {("entity", str(n.get("id"))) for n in nodes} | {("relation", str(e.get("id"))) for e in edges}
    for binding in graph.get("source_bindings", []):
        target = (str(binding.get("target_type")), str(binding.get("target_id")))
        if target not in targets:
            issues.append(f"binding targets missing object {target}")
        if not binding.get("verified"):
            issues.append(f"binding for {binding.get('target_id')} is not verified")
    for record in graph.get("merge_conflict_records", []):
        kind, decision = record.get("kind"), record.get("decision")
        if (kind, decision) not in (("merge", "merged"), ("no_merge", "keep_separate")):
            issues.append(f"merge record {record.get('id')} has inconsistent kind/decision")
        if len(set(record.get("entity_ids") or [])) < 2:
            issues.append(f"merge record {record.get('id')} needs two distinct candidate entity ids")
    return issues


def audit(result: dict, output_dir: Path, artifact_names: list[str]) -> dict:
    contract = result.get("contract_fields", {})
    queries = result.get("queries") or []
    executed = [q for q in queries if (q.get("result") or {}).get("executed_by") == "scripts/query.py"]
    evident = [q for q in executed if (q.get("result") or {}).get("status") == "ok"
               and (q.get("result") or {}).get("evidence")
               and isinstance((q.get("result") or {}).get("subgraph"), dict)]
    checks = [
        {"name": "identity_and_status", "status": "pass" if result.get("case_id") and result.get("status") == result.get("case_status") else "fail"},
        {"name": "parse_status_separate", "status": "pass" if (result.get("parse") or {}).get("status") in ("ok", "partial", "failed") else "fail"},
        {"name": "contract_root_mirror", "status": "pass" if all(k in result and result[k] == v for k, v in contract.items()) else "fail"},
        {"name": "required_fields", "status": "pass" if not result.get("missing_information") else "fail"},
        {"name": "two_independent_sources", "status": "pass" if len({s.get("source_id") for s in result.get("sources", [])}) >= 2 else "fail"},
        {"name": "queries_executed_with_evidence_min3", "status": "pass" if len(executed) >= 3 and len(evident) >= 3 else "fail",
         "detail": f"executed={len(executed)} with_evidence={len(evident)}"},
        {"name": "graph_json_and_graphml", "status": "pass" if all((output_dir / n).is_file() for n in ("graph.json", "graph.graphml")) else "fail"},
    ]
    for name in artifact_names:
        checks.append({"name": f"artifact:{name}", "status": "pass" if (output_dir / name).is_file() else "warn"})
    report = {"schema": "literature-kg/delivery-report/2.0", "status": result.get("case_status"),
              "summary": {"checks": len(checks),
                          "failed": sum(c["status"] == "fail" for c in checks),
                          "warnings": sum(c["status"] == "warn" for c in checks),
                          "contract_total": len(contract),
                          "contract_missing": [m["field"] for m in result.get("missing_information", [])]},
              "checks": checks}
    safe_write(output_dir / "delivery_report.json", report)
    return report


def run(args) -> int:
    started = time.time()
    input_dir, output_dir, work_dir = Path(args.input).resolve(), Path(args.output).resolve(), Path(args.work).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    case_path = find_case(input_dir)
    if case_path is None:
        safe_write(output_dir / "result.json", failed_result({}, "", "no case.json under the input directory"))
        return 1
    case = load_json(case_path, None)
    if not isinstance(case, dict):
        safe_write(output_dir / "result.json", failed_result({}, "", f"invalid case JSON object: {case_path}"))
        return 1
    task_path = input_dir / "task.md"
    task_text = task_path.read_text(encoding="utf-8") if task_path.is_file() else ""
    early = base_result(case, task_text)
    early["missing_information"] = [missing_object(key, "first_pass", "two-paper indexing is in progress")
                                    for key in contract_of(case)]
    early["uncertainty"] = ["early contract checkpoint; two-paper indexing has not completed"]
    safe_write(output_dir / "result.json", early)
    cache_path = work_dir / "parse.json"
    if args.reuse and cache_path.is_file():
        cached = load_json(cache_path, {})
        paragraphs, papers = cached.get("paragraphs", []), cached.get("papers", [])
        material_records = cached.get("material", [])
    else:
        material_records = [ingest(path) for path in find_materials(input_dir)]
        by_name = {record["name"]: record for record in material_records}
        paragraphs, papers = build_paragraph_index(by_name.get("corpus-manifest.json"), by_name.get("material.json"),
                                                   by_name.get("primary-material.json"), by_name.get("secondary-material.json"), case)
        safe_write(cache_path, {"case_id": case.get("case_id") or case.get("id"), "case": case,
                                "material": material_records, "paragraphs": paragraphs, "papers": papers})
    write_paragraph_indexes(work_dir, paragraphs)
    result = base_result(case, task_text)
    parsed_count = sum(bool(r.get("parsed")) for r in material_records)
    source_ids = {p.get("source_id") for p in paragraphs}
    primary_ok = any(r["name"] == "primary-material.json" and r.get("parsed") for r in material_records)
    secondary_ok = any(r["name"] == "secondary-material.json" and r.get("parsed") for r in material_records)
    if not material_records or parsed_count == 0 or not paragraphs:
        parse_status = "failed"
    elif parsed_count < len(material_records) or not primary_ok or not secondary_ok or len(source_ids) < 2:
        parse_status = "partial"
    else:
        parse_status = "ok"
    result["parse"] = {"status": parse_status, "materials": len(material_records), "parsed_materials": parsed_count,
                       "paper_count": len(papers), "paragraph_count": len(paragraphs),
                       "details": [{"name": r.get("name"), "status": r.get("parse_status"),
                                    "sha256": r.get("sha256"), "error": r.get("error", "")} for r in material_records]}
    result["sources"] = sources_from_paragraphs(paragraphs)
    result["uncertainty"] = [f"{r.get('name')}: {r.get('error') or 'partial parse'}"
                             for r in material_records if not r.get("parsed") or r.get("parse_status") == "partial"]
    if not primary_ok or not secondary_ok:
        result["uncertainty"].append("two independent structured JATS papers are required; primary/secondary availability differs")
    result["change_records"] = [{"at": now(), "event": "parse_reused" if args.reuse else "parsed",
                                "parse_status": parse_status, "papers": len(papers), "paragraphs": len(paragraphs)}]
    if parse_status == "failed":
        result = failed_result(case, task_text, "two-paper paragraph index could not be built from usable material")
        result["parse"]["details"] = [{"name": r.get("name"), "status": r.get("parse_status"),
                                       "error": r.get("error", "")} for r in material_records]
        safe_write(output_dir / "result.json", result)
        return 1
    contract = contract_of(case)
    if not args.reuse:
        result["missing_information"] = [missing_object(key, "first_pass", "awaiting agent graph extraction in pass 2") for key in contract]
        result["uncertainty"].append("skeleton is intentionally incomplete; populate contract_values.json and answers.json, then run --reuse")
        safe_write(output_dir / "result.json", result)
        result["delivery"] = audit(result, output_dir, [])
        result["verification"] = {"schema": "literature-kg/verification/1.0",
                                  "summary": result["delivery"]["summary"], "checks": result["delivery"]["checks"]}
        safe_write(output_dir / "result.json", result)
        print(f"case_status=incomplete parse={parse_status} papers={len(papers)} paragraphs={len(paragraphs)}")
        return 0

    unresolved = []
    values = load_json(work_dir / "contract_values.json", {})
    if not isinstance(values, dict):
        values = {}
    e_key = detect_key(contract, "entities", r"entit|节点|concept")
    r_key = detect_key(contract, "relations", r"relation|关系|边|edge|triple")
    b_key = detect_key(contract, "source_bindings", r"source.?bind|binding|证据绑定|来源绑定")
    q_key = detect_key(contract, "queries", r"quer|查询")
    m_key = detect_key(contract, "merge_conflict_records", r"merge|conflict|冲突|align|对齐|合并")
    g_key = detect_key(contract, "graph_export", r"graph.?export|导出|图谱文件|图谱导出")
    entities = [verify_entity(e, paragraphs, unresolved) for e in as_list(values.get(e_key) if e_key else None) if isinstance(e, dict)]
    relations = [verify_relation(r, paragraphs, unresolved) for r in as_list(values.get(r_key) if r_key else None) if isinstance(r, dict)]
    supplied_bindings = as_list(values.get(b_key) if b_key else None)
    bindings = dedupe_bindings(derived_bindings(entities, relations) + supplied_bindings)
    bindings = [verify_anchor(b, paragraphs, f"source binding {b.get('target_id')}", unresolved) for b in bindings]
    merges = verify_merge_records(as_list(values.get(m_key) if m_key else None), paragraphs, unresolved)
    query_specs = as_list(values.get(q_key) if q_key else None)
    answers = verify_answers(load_json(work_dir / "answers.json", []), paragraphs, unresolved)

    graph = kg_export.build_graph(entities, relations, bindings, merges, papers)
    safe_write(output_dir / "graph.json", graph)
    executed_queries = kgquery.run_all(graph, query_specs)
    safe_write(output_dir / "query_results.json", executed_queries)
    kg_export.export_graphml(graph, output_dir / "graph.graphml")
    kg_export.export_markdown(graph, executed_queries, output_dir / "graph.md")
    docx_ok = True
    try:
        kg_export.export_docx(graph, executed_queries, output_dir / "graph.docx")
    except Exception as exc:  # noqa: BLE001
        docx_ok = False
        unresolved.append(f"optional DOCX export failed: {type(exc).__name__}: {exc}")
    files = ["graph.json", "graph.graphml", "graph.md", "query_results.json"] + (["graph.docx"] if docx_ok else [])
    export_value = {"files": files, "node_count": len(entities), "edge_count": len(relations),
                    "query_count": len(executed_queries), "docx_ok": docx_ok,
                    "format": "UTF-8 JSON + GraphML; queries executed by scripts/query.py"}
    for key in contract:
        value = unwrap(values.get(key))
        result["contract_fields"][key] = value
        result[key] = value
    overlays = {e_key: entities, r_key: relations, b_key: bindings, q_key: executed_queries,
                m_key: merges, g_key: export_value}
    for key, value in overlays.items():
        if key:
            result["contract_fields"][key] = value
            result[key] = value
    missing = [missing_object(key, "second_pass", "required output_contract value is null or empty")
               for key, spec in contract.items() if is_required(spec) and missing_value(result["contract_fields"].get(key))]
    result["missing_information"] = missing
    result["main_result"] = {"entities": entities, "relations": relations, "source_bindings": bindings,
                             "queries": executed_queries, "merge_conflict_records": merges,
                             "graph_export": export_value,
                             **{k: v for k, v in result["contract_fields"].items() if k not in {x for x in overlays if x}}}
    result["answers"] = answers
    for key, value in (("entities", entities), ("relations", relations), ("source_bindings", bindings),
                       ("queries", executed_queries), ("merge_conflict_records", merges), ("graph_export", export_value)):
        # Canonical convenience keys never replace differently named contract mirrors.
        result[key] = value
    issues = graph_issues(graph)
    unresolved.extend(issues)
    successful_evident_queries = [q for q in executed_queries if (q.get("result") or {}).get("status") == "ok"
                                  and (q.get("result") or {}).get("evidence")
                                  and (q.get("result") or {}).get("executed_by") == "scripts/query.py"]
    if len(executed_queries) < 3:
        unresolved.append(f"at least 3 query specifications are required; executed={len(executed_queries)}")
    if len(successful_evident_queries) < 3:
        unresolved.append(f"at least 3 executed queries need ok evidence subgraphs; actual={len(successful_evident_queries)}")
    if len(source_ids) < 2:
        unresolved.append("graph sources do not cover two independent source_id values")
    result["uncertainty"].extend(f"{m['field']}: {m['reason']}" for m in missing)
    result["uncertainty"].extend(dict.fromkeys(unresolved))
    result["uncertainty"].append("no PDF page numbers, image pixels, supplementary attachments or underlying experimental data are inferred")
    result["uncertainty"].append("DOCX PDF/PNG preview is not rendered by this script; use the runtime office-renderer when required")
    if missing:
        result["status"] = result["case_status"] = "blocked"
    elif parse_status == "partial" or unresolved:
        result["status"] = result["case_status"] = "incomplete"
    else:
        result["status"] = result["case_status"] = "complete"
    result["artifacts"] = {"graph": "graph.json", "graphml": "graph.graphml", "markdown": "graph.md",
                           "query_results": "query_results.json", "docx": "graph.docx" if docx_ok else None}
    result["change_records"].extend([
        {"at": now(), "event": "quotes_verified", "bindings": len(bindings)},
        {"at": now(), "event": "graph_built", "nodes": len(entities), "edges": len(relations), "papers": len(papers)},
        {"at": now(), "event": "queries_executed", "count": len(executed_queries),
         "with_evidence": len(successful_evident_queries), "engine": "scripts/query.py"},
        {"at": now(), "event": "result_composed", "case_status": result["case_status"],
         "missing": [m["field"] for m in missing]},
    ])
    result["runtime_seconds"] = round(time.time() - started, 3)
    safe_write(output_dir / "result.json", result)
    result["delivery"] = audit(result, output_dir, files)
    result["verification"] = {"schema": "literature-kg/verification/1.0",
                              "summary": result["delivery"]["summary"], "checks": result["delivery"]["checks"]}
    safe_write(output_dir / "result.json", result)
    print(f"case_status={result['case_status']} parse={parse_status} entities={len(entities)} "
          f"relations={len(relations)} queries={len(executed_queries)} evident={len(successful_evident_queries)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    parser.add_argument("--reuse", action="store_true")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except Exception as exc:  # noqa: BLE001 - top-level honesty barrier
        input_dir = Path(args.input).resolve()
        case = load_json(input_dir / "case.json", {})
        task_path = input_dir / "task.md"
        task = task_path.read_text(encoding="utf-8") if task_path.is_file() else ""
        result = failed_result(case if isinstance(case, dict) else {}, task,
                               f"unhandled {type(exc).__name__}: {exc}", traceback.format_exc(limit=8))
        safe_write(Path(args.output).resolve() / "result.json", result)
        print(f"FAILED: {type(exc).__name__}: {exc}; honest failed result.json written", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
