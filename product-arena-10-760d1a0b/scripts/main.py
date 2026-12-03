#!/usr/bin/env python3
"""literature-kg-builder two-pass workflow.

Pass 1 (no --reuse):
    python scripts/main.py --input /input --output /app/output --work /app/work
    -> discover case.json + task.md, ingest corpus-manifest.json / material.json /
       primary-material.json / secondary-material.json (+ secondary-publisher.xml),
       build a JATS paragraph index, write work/parse.json and a contract-complete
       skeleton result.json (all output_contract keys present but empty).

Agent work:
    read work/parse.json and the material files, extract entities / relations,
    align aliases, decide merges vs must-not-merge conflicts, bind evidence,
    run queries, then write work/answers.json + work/contract_values.json.

Pass 2:
    python scripts/main.py --input ... --output ... --work ... --reuse
    -> verify quotes against the paragraph index, build graph.json, export
       GraphML / Markdown / DOCX, execute the queries for real, compose the final
       result.json (all original output_contract fields + case_id) and audit it.

The kernel never fabricates entities or edges: whatever the agent did not supply
stays empty and the delivery report marks it missing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import kg_export  # noqa: E402
import query as kgquery  # noqa: E402

MISSING = "<MISSING>"
MATERIAL_NAMES = ("corpus-manifest.json", "material.json",
                  "primary-material.json", "secondary-material.json",
                  "secondary-publisher.xml")
CONTRACT_CANONICAL = ("entities", "relations", "source_bindings", "queries",
                      "merge_conflict_records", "graph_export")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return default


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).lower().replace("\u00ad", "-")
    return re.sub(r"\s+", " ", s).strip()


def contains(haystack: str, needle: str) -> bool:
    n = norm(needle)
    return bool(n) and n in norm(haystack)


def find_case(input_dir: Path) -> Path | None:
    for name in ("case.json", "case.yaml", "case.yml"):
        p = input_dir / name
        if p.is_file():
            return p
    return None


def find_materials(input_dir: Path) -> list[Path]:
    out: list[Path] = []
    for name in MATERIAL_NAMES:
        p = input_dir / name
        if p.is_file():
            out.append(p)
    skip = {"case.json", "case.yaml", "case.yml", "task.md"}
    for p in sorted(input_dir.rglob("*")):
        if p.is_file() and p.name.lower() not in skip and \
                p.suffix.lower() in {".json", ".xml", ".md", ".txt", ".csv"}:
            if p not in out:
                out.append(p)
    return out


def ingest(path: Path) -> dict:
    ext = path.suffix.lower()
    rec = {"path": str(path), "name": path.name, "kind": ext.lstrip("."), "sha256": sha(path)}
    if ext == ".json":
        data = load_json(path, {})
        rec["data"] = data if isinstance(data, (dict, list)) else {}
        rec["parsed"] = True
    else:
        rec["text"] = read_text(path)
        rec["parsed"] = True
    return rec


def parse_manifest(rec: dict | None) -> list[dict]:
    data = (rec or {}).get("data") if rec else {}
    if not isinstance(data, dict):
        data = {}
    papers: list[dict] = []
    raw = data.get("papers") or data.get("documents") or data.get("corpus") or []
    for p in raw if isinstance(raw, list) else []:
        if isinstance(p, dict):
            sid = p.get("source_id") or p.get("id") or p.get("doi") or ""
            papers.append({
                "source_id": sid,
                "doi": p.get("doi", ""),
                "title": p.get("title", ""),
                "authors": p.get("authors") or [],
                "license": p.get("license", ""),
                "source_hash": p.get("source_hash") or p.get("sha256", ""),
            })
    return papers


def find_paragraphs(node, section: str = "") -> list[dict]:
    """Extract paragraph-like records from an arbitrary nested JSON structure."""
    out: list[dict] = []
    if isinstance(node, dict):
        pid = node.get("paragraph_id") or node.get("pid") or node.get("id")
        txt = node.get("text") or node.get("quote") or node.get("content") or node.get("body")
        if pid and txt:
            out.append({"paragraph_id": str(pid), "text": str(txt),
                        "section": node.get("section") or node.get("section_title") or section})
            return out
        for k, v in node.items():
            if k in ("text", "quote", "content", "body"):
                continue
            sec = section
            if k in ("section", "section_title") and isinstance(v, str):
                sec = v
            out.extend(find_paragraphs(v, sec))
    elif isinstance(node, list):
        for item in node:
            out.extend(find_paragraphs(item, section))
    return out


def resolve_source_id(data: dict, filename_default: str, papers: list[dict]) -> str:
    doc_doi = data.get("doi") or ""
    doc_title = data.get("title") or ""
    for p in papers:
        if doc_doi and p.get("doi") and doc_doi == p.get("doi"):
            return p.get("source_id") or p.get("doi") or filename_default
        if doc_title and p.get("title") and doc_title == p.get("title"):
            return p.get("source_id") or p.get("doi") or filename_default
    return data.get("source_id") or data.get("id") or data.get("doi") or filename_default


def paper_meta(data: dict, papers: list[dict], source_id: str) -> dict:
    p = next((x for x in papers if x.get("source_id") == source_id), {})
    return {
        "source_id": source_id,
        "doi": data.get("doi") or p.get("doi", ""),
        "title": data.get("title") or p.get("title", ""),
        "authors": data.get("authors") or p.get("authors") or [],
        "license": data.get("license") or p.get("license", ""),
    }


def build_paragraph_index(manifest: dict | None, index_rec: dict | None,
                          primary_rec: dict | None, secondary_rec: dict | None) -> tuple[list[dict], list[dict]]:
    papers = parse_manifest(manifest)
    if not papers:
        papers = [{"source_id": "primary", "doi": "", "title": "", "authors": [], "license": ""},
                  {"source_id": "secondary", "doi": "", "title": "", "authors": [], "license": ""}]
    by_key: dict[tuple[str, str], dict] = {}

    # 1) material.json index (short quotes preferred when the full text is not repeated).
    if index_rec and isinstance(index_rec.get("data"), dict):
        idx = index_rec["data"]
        raw = idx.get("paragraphs") or idx.get("items") or idx.get("index") or []
        for p in raw if isinstance(raw, list) else []:
            if not isinstance(p, dict):
                continue
            sid = p.get("source_id") or p.get("paper") or p.get("doi") or ""
            pid = str(p.get("paragraph_id") or p.get("id") or p.get("pid") or "")
            if not sid or not pid:
                continue
            by_key[(sid, pid)] = {
                "source_id": sid, "paragraph_id": pid,
                "text": p.get("text") or p.get("quote") or "",
                "quote": p.get("quote") or p.get("short_quote") or "",
                "section": p.get("section") or "",
            }

    # 2) primary-material.json and secondary-material.json full text.
    for rec, default in ((primary_rec, "primary"), (secondary_rec, "secondary")):
        if not rec or not isinstance(rec.get("data"), dict):
            continue
        data = rec["data"]
        sid = resolve_source_id(data, default, papers)
        for para in find_paragraphs(data):
            pid = para["paragraph_id"]
            key = (sid, pid)
            existing = by_key.get(key, {})
            by_key[key] = {
                "source_id": sid,
                "paragraph_id": pid,
                "text": para["text"] or existing.get("text", ""),
                "quote": existing.get("quote") or (para["text"][:200] if para["text"] else ""),
                "section": para.get("section") or existing.get("section", ""),
            }

    paragraphs = sorted(by_key.values(), key=lambda x: (x["source_id"], x["paragraph_id"]))
    enriched_papers = []
    for p in papers:
        source_id = p.get("source_id") or ""
        data_of = {}
        for rec, default in ((primary_rec, "primary"), (secondary_rec, "secondary")):
            if rec and isinstance(rec.get("data"), dict) and \
                    resolve_source_id(rec["data"], default, papers) == source_id:
                data_of = rec["data"]
                break
        enriched_papers.append(paper_meta(data_of, papers, source_id))
    if not enriched_papers:
        enriched_papers = papers
    return paragraphs, enriched_papers


def verify_quote(quote: str, paragraphs: list[dict], source_id: str | None = None,
                 paragraph_id: str | None = None) -> dict | None:
    if not quote:
        return None
    candidates = [p for p in paragraphs if not source_id or p.get("source_id") == source_id]
    if paragraph_id:
        for p in candidates:
            if str(p.get("paragraph_id")) == str(paragraph_id) and contains(p.get("text", ""), quote):
                return p
    for p in candidates:
        if contains(p.get("text", ""), quote):
            return p
    return None


def verify_entity(entity: dict, paragraphs: list[dict], unresolved: list[str]) -> dict:
    hit = verify_quote(entity.get("quote", ""), paragraphs,
                       entity.get("source_id"), entity.get("paragraph_id"))
    entity = dict(entity)
    entity["verified"] = bool(hit)
    if hit:
        entity["evidence_note"] = f"{hit['source_id']}/{hit['paragraph_id']}"
        entity.setdefault("source_id", hit["source_id"])
        entity.setdefault("paragraph_id", hit["paragraph_id"])
    else:
        entity["evidence_note"] = "quote not found verbatim in the paragraph index"
        unresolved.append(f"entity {entity.get('id')}: quote not located")
    return entity


def verify_relation(relation: dict, paragraphs: list[dict], unresolved: list[str]) -> dict:
    relation = dict(relation)
    ev_out = []
    for ev in (relation.get("evidence") or []):
        if not isinstance(ev, dict):
            continue
        ev = dict(ev)
        hit = verify_quote(ev.get("quote", ""), paragraphs, ev.get("source_id"), ev.get("paragraph_id"))
        ev["verified"] = bool(hit)
        if not hit:
            unresolved.append(f"relation {relation.get('id')} evidence not located")
        ev_out.append(ev)
    relation["evidence"] = ev_out
    return relation


def verify_binding(b: dict, paragraphs: list[dict], unresolved: list[str]) -> dict:
    b = dict(b)
    hit = verify_quote(b.get("quote", ""), paragraphs, b.get("source_id"), b.get("paragraph_id"))
    b["verified"] = bool(hit)
    if not hit:
        unresolved.append(f"source_binding {b.get('target_id')} not located")
    return b


def unwrap(value):
    if isinstance(value, dict) and "value" in value:
        return value["value"]
    return value


def as_list(value):
    value = unwrap(value)
    if isinstance(value, dict):
        for k in ("entities", "relations", "items", "nodes", "edges", "queries", "records"):
            if k in value and isinstance(value[k], list):
                return value[k]
        return []
    return value if isinstance(value, list) else []


def detect_key(contract: dict, canonical: str, pattern: str) -> str | None:
    if canonical in contract:
        return canonical
    for k in contract:
        kn = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", str(k).lower())
        if re.search(pattern, kn):
            return k
    return None


def verify_answers(answers, paragraphs: list[dict], unresolved: list[str]) -> list[dict]:
    out = []
    raw = answers
    if isinstance(raw, dict):
        raw = raw.get("answers", [])
    for a in raw if isinstance(raw, list) else []:
        if not isinstance(a, dict):
            continue
        a = dict(a)
        ev_out = []
        for ev in (a.get("evidence") or []):
            if not isinstance(ev, dict):
                continue
            ev = dict(ev)
            hit = verify_quote(ev.get("quote", ""), paragraphs, ev.get("source_id"), ev.get("paragraph_id"))
            ev["verified"] = bool(hit)
            if not hit:
                unresolved.append(f"answer evidence not located: {str(ev.get('quote',''))[:60]}")
            ev_out.append(ev)
        a["evidence"] = ev_out
        out.append({"question": a.get("question", ""), "answer": a.get("answer", ""),
                    "evidence": ev_out, "uncertainty": a.get("uncertainty", "")})
    return out


def sources_from_paragraphs(paragraphs: list[dict]) -> list[dict]:
    return [{"source_id": p.get("source_id", ""), "paragraph_id": p.get("paragraph_id", ""),
             "kind": "body", "section": p.get("section", ""), "quote": (p.get("text") or "")[:300]}
            for p in paragraphs]


def compose_skeleton(case: dict, task_text: str, paragraphs: list[dict],
                     papers: list[dict]) -> dict:
    fields = case.get("output_contract") or case.get("output") or {}
    if isinstance(fields, list):
        fields = {k: "" for k in fields}
    if not isinstance(fields, dict):
        fields = {}
    main = {}
    for key in fields:
        main[key] = MISSING
    return {
        "case_id": str(case.get("case_id") or case.get("id") or "unknown"),
        "status": "partial",
        "task": task_text,
        "answers": [],
        "entities": [],
        "relations": [],
        "source_bindings": [],
        "queries": [],
        "merge_conflict_records": [],
        "graph_export": {},
        "contract_fields": dict(main),
        "sources": sources_from_paragraphs(paragraphs),
        "uncertainty": ["first pass complete; agent must fill work/contract_values.json and work/answers.json, then rerun with --reuse"],
        "change_records": [{"event": "skeleton_initialized", "at": now(),
                            "papers": len(papers), "paragraphs": len(paragraphs)}],
        "generated_at": now(),
    }


def audit(result: dict, output_dir: Path, contract_keys: list[str],
          artifact_names: list[str]) -> dict:
    checks: list[dict] = []
    checks.append({"name": "case_id", "status": "pass" if result.get("case_id") else "fail"})
    checks.append({"name": "entities_nonempty",
                   "status": "pass" if result.get("entities") else "fail",
                   "detail": f"entities={len(result.get('entities') or [])}"})
    checks.append({"name": "relations_nonempty",
                   "status": "pass" if result.get("relations") else "fail",
                   "detail": f"relations={len(result.get('relations') or [])}"})
    checks.append({"name": "source_bindings_nonempty",
                   "status": "pass" if result.get("source_bindings") else "fail",
                   "detail": f"bindings={len(result.get('source_bindings') or [])}"})
    queries = result.get("queries") or []
    ok_queries = [q for q in queries if (q.get("result") or {}).get("status") == "ok"]
    checks.append({"name": "queries_executed_min3",
                   "status": "pass" if len(queries) >= 3 and len(ok_queries) >= 3 else "fail",
                   "detail": f"queries={len(queries)} ok={len(ok_queries)}"})
    checks.append({"name": "merge_conflict_records_nonempty",
                   "status": "pass" if result.get("merge_conflict_records") else "fail",
                   "detail": f"records={len(result.get('merge_conflict_records') or [])}"})
    filled = [k for k in contract_keys if result.get("contract_fields", {}).get(k) not in (MISSING, None, "", [], {})]
    missing = [k for k in contract_keys if result.get("contract_fields", {}).get(k) in (MISSING, None, "", [], {})]
    checks.append({"name": "output_contract_filled",
                   "status": "pass" if not missing else "fail",
                   "detail": f"filled={len(filled)}/{len(contract_keys)} missing={missing}"})
    for name in artifact_names:
        checks.append({"name": f"artifact_{name}",
                       "status": "pass" if (output_dir / name).exists() else "warn",
                       "detail": name})
    checks.append({"name": "sources_nonempty",
                   "status": "pass" if result.get("sources") else "warn"})
    checks.append({"name": "answers_object",
                   "status": "pass" if isinstance(result.get("answers"), list) else "warn"})
    failed = [c for c in checks if c["status"] == "fail"]
    warnings = [c for c in checks if c["status"] == "warn"]
    report = {
        "schema": "literature-kg/delivery-report/1.0",
        "status": "complete" if not failed else "partial",
        "summary": {"checks": len(checks), "passed": len(checks) - len(failed) - len(warnings),
                    "failed": len(failed), "warnings": len(warnings),
                    "contract_total": len(contract_keys), "contract_missing": missing},
        "checks": checks,
        "limitations": (["fields left <MISSING> were not supplied by the agent"] if missing else []) +
                      (["some artifact files missing"] if any(c["status"] == "warn" and c["name"].startswith("artifact_") for c in checks) else []),
    }
    (output_dir / "delivery_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--reuse", action="store_true", help="merge agent values and compose final result")
    args = ap.parse_args(argv)

    t0 = time.time()
    input_dir = Path(args.input).resolve()
    output_dir = Path(args.output).resolve()
    work_dir = Path(args.work).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    case_path = find_case(input_dir)
    if case_path is None:
        result = {"case_id": "unknown", "status": "failed",
                  "error": "no case.json/yaml under the input directory"}
        (output_dir / "result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"FAILED: no case under {input_dir}; wrote result.json", file=sys.stderr)
        return 1
    case = load_json(case_path, {})
    if not isinstance(case, dict):
        case = {}
    task_path = input_dir / "task.md"
    task_text = task_path.read_text(encoding="utf-8", errors="replace") if task_path.is_file() else ""

    parse_cache = work_dir / "parse.json"
    if args.reuse and parse_cache.is_file():
        cached = load_json(parse_cache, {})
        paragraphs = cached.get("paragraphs", [])
        papers = cached.get("papers", [])
        material_records = cached.get("material", [])
    else:
        material_paths = find_materials(input_dir)
        material_records = [ingest(p) for p in material_paths]
        manifest = next((r for r in material_records if r["name"] == "corpus-manifest.json"), None)
        index_rec = next((r for r in material_records if r["name"] == "material.json"), None)
        primary_rec = next((r for r in material_records if r["name"] == "primary-material.json"), None)
        secondary_rec = next((r for r in material_records if r["name"] == "secondary-material.json"), None)
        paragraphs, papers = build_paragraph_index(manifest, index_rec, primary_rec, secondary_rec)
        (work_dir / "parse.json").write_text(json.dumps(
            {"case_id": case.get("case_id") or case.get("id"), "case": case,
             "material": material_records, "paragraphs": paragraphs, "papers": papers},
            ensure_ascii=False, indent=2), encoding="utf-8")

    if not args.reuse:
        if not material_records:
            result = {"case_id": str(case.get("case_id") or case.get("id") or "unknown"),
                      "status": "failed", "error": "no material files found under the input directory",
                      "uncertainty": [f"no material under {input_dir}"],
                      "change_records": [{"event": "input_discovery_failed", "at": now()}]}
            (output_dir / "result.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"FAILED: no material under {input_dir}", file=sys.stderr)
            return 0
        skeleton = compose_skeleton(case, task_text, paragraphs, papers)
        (output_dir / "result.json").write_text(
            json.dumps(skeleton, ensure_ascii=False, indent=2), encoding="utf-8")
        contract_keys = list((case.get("output_contract") or case.get("output") or {}).keys()) \
            if isinstance((case.get("output_contract") or case.get("output") or {}), dict) else []
        audit(skeleton, output_dir, contract_keys, [])
        print(f"wrote skeleton result.json · paragraphs={len(paragraphs)} · papers={len(papers)} · "
              f"contract_keys={len(contract_keys)}")
        return 0

    # ---- second pass ----
    unresolved: list[str] = []
    contract = case.get("output_contract") or case.get("output") or {}
    if isinstance(contract, list):
        contract = {k: "" for k in contract}
    if not isinstance(contract, dict):
        contract = {}
    contract_keys = list(contract.keys())

    answers_raw = load_json(work_dir / "answers.json", [])
    contract_values = load_json(work_dir / "contract_values.json", {})
    if not isinstance(contract_values, dict):
        contract_values = {}

    e_key = detect_key(contract, "entities", r"entit|节点|entity|concept")
    r_key = detect_key(contract, "relations", r"relation|关系|边|edge|triple")
    b_key = detect_key(contract, "source_bindings", r"source.?bind|binding|证据绑定|来源绑定")
    q_key = detect_key(contract, "queries", r"quer|查询")
    m_key = detect_key(contract, "merge_conflict_records", r"merge|conflict|冲突|align|对齐|合并")
    g_key = detect_key(contract, "graph_export", r"graph.?export|导出|图谱文件|图谱导出")

    entities = [verify_entity(e, paragraphs, unresolved)
                for e in as_list(contract_values.get(e_key) if e_key else [])]
    relations = [verify_relation(r, paragraphs, unresolved)
                 for r in as_list(contract_values.get(r_key) if r_key else [])]
    source_bindings = [verify_binding(b, paragraphs, unresolved)
                       for b in as_list(contract_values.get(b_key) if b_key else [])]
    merge_records = as_list(contract_values.get(m_key) if m_key else [])
    query_specs = as_list(contract_values.get(q_key) if q_key else [])

    graph = kg_export.build_graph(entities, relations, source_bindings, merge_records, papers)
    graph_path = output_dir / "graph.json"
    graph_path.write_text(json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8")

    executed_queries = kgquery.run_all(graph, query_specs)
    queries_path = work_dir / "executed_queries.json"
    queries_path.write_text(json.dumps(executed_queries, ensure_ascii=False, indent=2), encoding="utf-8")

    kg_export.export_graphml(graph, output_dir / "graph.graphml")
    kg_export.export_markdown(graph, executed_queries, output_dir / "graph.md")
    docx_ok = True
    try:
        kg_export.export_docx(graph, executed_queries, output_dir / "graph.docx")
    except Exception as exc:  # noqa: BLE001
        docx_ok = False
        unresolved.append(f"DOCX export failed: {type(exc).__name__}: {exc}")
    (output_dir / "graph_export.json").write_text(json.dumps({
        "files": ["graph.json", "graph.graphml", "graph.md", "graph.docx"],
        "node_count": len(entities), "edge_count": len(relations),
        "query_count": len(executed_queries), "docx_ok": docx_ok},
        ensure_ascii=False, indent=2), encoding="utf-8")

    answers = verify_answers(answers_raw, paragraphs, unresolved)

    # contract fields: preserve every original key, use agent values when present.
    contract_fields = {}
    for key in contract_keys:
        if key in contract_values:
            contract_fields[key] = unwrap(contract_values[key])
        else:
            contract_fields[key] = MISSING
    # overlay canonical fields with the verified/executed versions.
    for key, value in ((e_key, entities), (r_key, relations), (b_key, source_bindings),
                       (q_key, executed_queries), (m_key, merge_records)):
        if key:
            contract_fields[key] = value
    graph_export_value = {"files": ["graph.json", "graph.graphml", "graph.md", "graph.docx"],
                          "node_count": len(entities), "edge_count": len(relations),
                          "query_count": len(executed_queries), "docx_ok": docx_ok}
    if g_key:
        contract_fields[g_key] = graph_export_value

    filled = [k for k in contract_keys if contract_fields.get(k) not in (MISSING, None, "", [], {})]
    missing = [k for k in contract_keys if contract_fields.get(k) in (MISSING, None, "", [], {})]
    status = "success" if not missing and not unresolved else "partial"

    # Separate parse status (whether the documents were readable) from case
    # status (whether every required output_contract field was answered).
    parse_status = "ok" if paragraphs else ("partial" if material_records else "failed")
    case_status = ("blocked" if not material_records
                   else "incomplete" if (missing or unresolved)
                   else "complete")
    missing_information = [
        {"field": key, "status": "blocked",
         "reason": "required output_contract field was not answered; no fabricated value supplied"}
        for key in missing
    ]
    verification = [
        {"name": "paragraph_index_built", "status": "pass" if paragraphs else "fail",
         "detail": f"paragraphs={len(paragraphs)} papers={len(papers)}"},
        {"name": "contract_fields_filled", "status": "pass" if not missing else "fail",
         "detail": f"filled={len(filled)}/{len(contract_keys)} missing={missing}"},
        {"name": "evidence_quotes_verified", "status": "pass" if not unresolved else "partial",
         "detail": f"unresolved_quotes={len(unresolved)}"},
        {"name": "queries_executed_min3", "status": "pass" if len(executed_queries) >= 3 else "fail",
         "detail": f"queries={len(executed_queries)}"},
        {"name": "graph_exported", "status": "pass" if graph_path.exists() else "fail",
         "detail": f"docx_ok={docx_ok}"},
    ]

    uncertainties: list[str] = []
    if missing:
        uncertainties.append("output_contract fields still need task-specific values: " + ", ".join(missing))
    for u in unresolved:
        uncertainties.append(u)
    uncertainties.append("DOCX->PDF preview not rendered locally (no LibreOffice/PowerPoint COM); runtime office-renderer may render it")
    uncertainties.append("no image pixels/supplementary attachments/bottom-line clinical or experimental data are provided; numeric values are not inferred")

    result = {
        "case_id": str(case.get("case_id") or case.get("id") or "unknown"),
        "status": status,
        "parse_status": parse_status,
        "case_status": case_status,
        "missing_information": missing_information,
        "verification": verification,
        "task": task_text,
        "answers": answers,
        "entities": entities,
        "relations": relations,
        "source_bindings": source_bindings,
        "queries": executed_queries,
        "merge_conflict_records": merge_records,
        "graph_export": graph_export_value,
        "contract_fields": contract_fields,
        "sources": sources_from_paragraphs(paragraphs),
        "uncertainty": uncertainties,
        "change_records": [
            {"event": "skeleton_initialized", "at": now(), "note": "first pass"},
            {"event": "graph_built", "at": now(), "nodes": len(entities), "edges": len(relations),
             "papers": len(papers)},
            {"event": "queries_executed", "at": now(), "count": len(executed_queries)},
            {"event": "graph_exported", "at": now(), "files": graph_export_value["files"], "docx_ok": docx_ok},
            {"event": "result_composed", "at": now(), "pass": "reuse", "missing": missing},
        ],
        "artifacts": {"graph": "graph.json", "graphml": "graph.graphml",
                      "markdown": "graph.md", "docx": "graph.docx" if docx_ok else None,
                      "query_results": "graph_export.json"},
        "generated_at": now(),
        "runtime_seconds": round(time.time() - t0, 2),
    }
    for key, value in contract_fields.items():
        result[key] = value
    (output_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    artifact_names = ["graph.json", "graph.graphml", "graph.md"] + (["graph.docx"] if docx_ok else [])
    report = audit(result, output_dir, contract_keys, artifact_names)
    result["delivery"] = report
    (output_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"wrote {output_dir / 'result.json'} · status={status} · "
          f"contract={len(filled)}/{len(contract_keys)} · entities={len(entities)} · "
          f"relations={len(relations)} · queries={len(executed_queries)} · delivery={report['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
