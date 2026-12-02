#!/usr/bin/env python3
"""Compose a complete platform result and copy reusable parse artifacts.

The original output_contract keys are preserved at the top level. Agent-supplied
contract_values.json can fill task-specific fields that a geometry parser must
not guess. Optional answer evidence is relocated to page/bbox anchors.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower().replace("\u00ad", "-")
    return re.sub(r"\s+", " ", re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", s)).strip()


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return default


def locate(quote: str, blocks: list[dict], tables: list[dict], source_id: str = "") -> dict | None:
    q = norm(quote)
    if not q:
        return None
    for b in blocks:
        if (not source_id or b["id"] == source_id) and q in norm(b.get("text", "")):
            return {"source_id": b["id"], "page": b["page"], "bbox": b["bbox"], "kind": b["type"]}
    for t in tables:
        if source_id and t["id"] != source_id:
            continue
        haystack = "\n".join(str(t.get(k, "")) for k in ("markdown", "caption"))
        haystack += "\n" + " ".join(str(c.get("text", "")) for c in t.get("cells", []))
        if q in norm(haystack):
            return {"source_id": t["id"], "page": t["page"], "bbox": t["bbox"], "kind": "table"}
    return None


def contract_schema(case: dict) -> dict:
    fields = case.get("output_contract") or case.get("output") or {}
    return fields if isinstance(fields, dict) else {}


def empty_value(descriptor) -> object:
    """A type-conscious empty placeholder, never a made-up scientific value."""
    if isinstance(descriptor, dict):
        kind = str(descriptor.get("type", "")).lower()
        if kind == "array" or "items" in descriptor:
            return []
        if kind == "object" or "properties" in descriptor:
            return {}
        if kind == "boolean":
            return False
    if isinstance(descriptor, list):
        return []
    return None


def missing_value(value: object) -> bool:
    if isinstance(value, str) and value.strip().casefold() in ("<missing>", "missing", "tbd", "todo"):
        return True
    return value is None or value == "" or value == [] or value == {}


def required_fields(fields: dict) -> list[str]:
    """Contract fields are required unless explicitly marked optional."""
    required = []
    for key, descriptor in fields.items():
        if isinstance(descriptor, dict) and (
            descriptor.get("required") is False or descriptor.get("optional") is True
        ):
            continue
        required.append(key)
    return required


def missing_information(fields: dict, payload: dict) -> list[dict]:
    return [
        {
            "field": key,
            "reason": "required output_contract field has no evidence-backed nonempty value",
            "needed": fields.get(key),
            "action": "read the cited PDF evidence and provide this field in contract_values.json; do not guess",
        }
        for key in required_fields(fields)
        if key not in payload or missing_value(payload.get(key))
    ]


def parse_status(document_status: str) -> str:
    return {"success": "ok", "ok": "ok", "partial": "partial", "failed": "failed"}.get(
        document_status, "failed"
    )


def abstract_text(doc: dict) -> str:
    chunks = []
    for b in doc.get("blocks", []):
        if b.get("role") == "abstract" or (
            str(b.get("section", "")).lower() == "abstract"
            and not str(b.get("role", "")).startswith("heading")
        ):
            chunks.append(b.get("text", ""))
    return "\n".join(x for x in chunks if x).strip()


def automatic_contract_value(key: str, descriptor, main: dict, result: dict):
    """Conservative field mapping; task-specific semantics remain for the Agent."""
    k = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", key.lower())
    if not k:
        return None
    if "markdown" in k:
        return main["markdown"]
    if "title" in k or "标题" in k:
        return main["title"]
    if "author" in k or "作者" in k:
        return main["authors"]
    if "abstract" in k or "摘要" in k:
        return abstract_text({"blocks": main["blocks"]})
    if "logicaltable" in k or "mergedtable" in k or "续表" in k:
        return main["logical_tables"]
    if "table" in k or "表格" in k:
        return main["tables"]
    if "equation" in k or "formula" in k or "公式" in k:
        return main["equations"]
    if "reference" in k or "bibliograph" in k or "参考文献" in k:
        return main["references"]
    if "footnote" in k or "脚注" in k:
        return [b for b in main["blocks"] if b.get("type") == "footnote"]
    if "caption" in k or "题注" in k:
        return [b for b in main["blocks"] if b.get("type") == "caption"]
    if "figure" in k or "image" in k or "图片" in k or "图位置" in k:
        return main["figures"]
    if "section" in k or "heading" in k or "outline" in k or "章节" in k:
        return main["sections"]
    if "runninghead" in k or "页眉" in k or "页脚" in k:
        return main["running_heads"]
    if "evidencemap" in k or "证据映射" in k:
        return None
    if "source" in k or "evidence" in k or "provenance" in k or "证据" in k:
        return result["sources"]
    if "quality" in k or "质量" in k:
        return result["quality"]
    if "uncertaint" in k or ("limitation" in k and "parse" in k):
        return result["uncertainties"]
    if "answer" in k or "回答" in k:
        return result["answers"]
    if "block" in k or "page" in k or "版面" in k:
        return main["blocks"]
    if "fulltext" in k or "plaintext" in k or k in ("text", "content", "正文"):
        return "\n\n".join(b.get("text", "") for b in main["blocks"])
    if k in ("document", "mainresult", "parseddocument", "解析结果"):
        return main
    if k == "result" and isinstance(descriptor, str) and "result.json" in descriptor.lower():
        return main
    return None


def merge_answers(answers_in: list, doc: dict) -> tuple[list, list[str]]:
    answers, unresolved = [], []
    for a in answers_in:
        if not isinstance(a, dict):
            continue
        ev = []
        for e in a.get("evidence", []):
            if not isinstance(e, dict):
                continue
            loc = locate(str(e.get("quote", "")), doc["blocks"], doc["tables"], str(e.get("source_id", "")))
            if loc:
                ev.append({**e, **loc, "verified": True})
            else:
                ev.append({**e, "verified": False, "note": "quote not found verbatim in the parsed text"})
                unresolved.append(str(e.get("quote", ""))[:80])
        answers.append({
            "question": a.get("question", ""),
            "answer": a.get("answer", ""),
            "evidence": ev,
            "uncertainty": a.get("uncertainty", ""),
        })
    return answers, unresolved


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--parse", required=True)
    ap.add_argument("--case", default=None)
    ap.add_argument("--task", default=None, help="actual case task.md")
    ap.add_argument("--answers", default=None)
    ap.add_argument("--contract-values", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--case-id", default=None)
    args = ap.parse_args(argv)

    parse_dir = Path(args.parse).resolve()
    doc = load_json(parse_dir / "document.json", None)
    if not isinstance(doc, dict):
        print(f"ERROR: missing or invalid {parse_dir / 'document.json'}", file=sys.stderr)
        return 1
    case = load_json(Path(args.case), {}) if args.case else {}
    if not isinstance(case, dict):
        case = {}
    case_id = args.case_id or case.get("case_id") or case.get("id") or doc["input"]["path"]

    answers_in = load_json(Path(args.answers), []) if args.answers else []
    if isinstance(answers_in, dict):
        answers_in = answers_in.get("answers", [])
    if not isinstance(answers_in, list):
        answers_in = []
    answers, unresolved = merge_answers(answers_in, doc)

    sources = [
        {"id": b["id"], "page": b["page"], "bbox": b["bbox"], "kind": b["type"],
         "section": b.get("section", ""), "text": b.get("text", "")[:400]}
        for b in doc["blocks"]
    ] + [
        {"id": t["id"], "page": t["page"], "bbox": t["bbox"], "kind": "table",
         "section": "", "text": t.get("caption", "")}
        for t in doc["tables"]
    ] + [
        {"id": f"p{f['page']}-f{i}", "page": f["page"], "bbox": f["bbox"], "kind": "figure",
         "section": "", "text": f.get("caption", "")}
        for i, f in enumerate(doc.get("figures", []), 1)
    ] + [
        {"id": f"p{h['page']}-h{i}", "page": h["page"], "bbox": h["bbox"], "kind": "running_head",
         "section": "", "text": h.get("text", "")}
        for i, h in enumerate(doc.get("running_heads", []), 1)
    ] + [
        {"id": r["id"], "page": r["page"], "bbox": r["bbox"], "kind": "reference",
         "section": "References", "text": r.get("text", ""),
         "evidence": r.get("evidence", [])}
        for r in doc.get("references", [])
    ]
    uncertainties = list(doc.get("uncertainties", []))
    if unresolved:
        uncertainties.append(f"{len(unresolved)} answer quotes could not be located verbatim; see evidence[].verified")

    task_text = case.get("task") or case.get("instruction") or "document parsing"
    if args.task and Path(args.task).is_file():
        task_text = Path(args.task).read_text(encoding="utf-8-sig")
    main_result = {
        "title": doc["metadata"].get("title", ""),
        "authors": [a["name"] for a in doc["metadata"].get("authors", [])],
        "abstract": abstract_text(doc),
        "sections": doc["sections"],
        "tables": doc["tables"],
        "logical_tables": doc["logical_tables"],
        "equations": doc["equations"],
        "references": doc["references"],
        "figures": doc["figures"],
        "running_heads": doc["running_heads"],
        "blocks": doc["blocks"],
        "markdown": (parse_dir / "document.md").read_text(encoding="utf-8"),
    }
    initial_case_status = "failed" if parse_status(doc.get("status", "failed")) == "failed" else "incomplete"
    result = {
        "case_id": str(case_id),
        "status": initial_case_status,
        "case_status": initial_case_status,
        "parse": {"status": parse_status(doc.get("status", "failed")),
                  "document_status": doc.get("status", "failed")},
        "task": task_text,
        "input": {"path": doc["input"]["path"], "sha256": doc["input"]["sha256"],
                  "pages": doc["input"]["pages"], "parsed_pages": doc["input"].get("parsed_pages")},
        "answers": answers,
        "main_result": main_result,
        "quality": doc["quality"],
        "sources": sources,
        "uncertainties": uncertainties,
        "uncertainty": uncertainties,
        "missing_information": [],
        "artifacts": {},
        "runtime_seconds": doc.get("runtime_seconds"),
        "change_records": [{"event": "composed_result", "at": datetime.now(timezone.utc).isoformat()}],
    }

    fields = contract_schema(case)
    supplied = load_json(Path(args.contract_values), {}) if args.contract_values else {}
    if not isinstance(supplied, dict):
        supplied = {}
    contract_values, contract_provenance, unmapped = {}, {}, []
    protected = {"case_id", "status", "case_status", "parse", "artifacts", "change_records",
                 "uncertainty", "uncertainties", "missing_information"}
    for key, descriptor in fields.items():
        value = automatic_contract_value(key, descriptor, main_result, result)
        if key in supplied:
            raw = supplied[key]
            if isinstance(raw, dict) and "value" in raw:
                value = raw["value"]
                evidence = raw.get("evidence", [])
                checked = []
                for item in evidence if isinstance(evidence, list) else []:
                    if not isinstance(item, dict):
                        continue
                    loc = locate(str(item.get("quote", "")), doc["blocks"], doc["tables"], str(item.get("source_id", "")))
                    checked.append({**item, **(loc or {}), "verified": bool(loc)})
                contract_provenance[key] = checked
            else:
                value = raw
        if missing_value(value):
            value = empty_value(descriptor)
            if key in required_fields(fields):
                unmapped.append(key)
        contract_values[key] = value
        if key not in protected:
            result[key] = value
    result["contract_fields"] = contract_values
    if contract_provenance:
        result["contract_provenance"] = contract_provenance
    result["missing_information"] = missing_information(fields, result)
    if unmapped:
        result["uncertainties"].append("required output_contract fields need evidence-backed values: " + ", ".join(unmapped))
    result["uncertainty"] = result["uncertainties"]
    if result["missing_information"] and result["case_status"] != "failed":
        result["case_status"] = result["status"] = "blocked"

    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    for name, artifact_key in (("document.json", "document_json"), ("document.md", "document_markdown"),
                               ("quality.json", "quality_json"), ("verification.json", "verification_json")):
        src = parse_dir / name
        if src.is_file():
            target = out.parent / name
            if src != target:
                shutil.copy2(src, target)
            result["artifacts"][artifact_key] = name
    previous = load_json(out, {})
    if isinstance(previous, dict):
        prior_changes = previous.get("change_records", [])
        if isinstance(prior_changes, list):
            result["change_records"] = prior_changes + result["change_records"]
        runtime = previous.get("runtime_seconds")
        if isinstance(runtime, (int, float)):
            result["runtime_seconds"] = runtime
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {out} · status={result['status']} · answers={len(answers)} · "
          f"contract={len(fields) - len(unmapped)}/{len(fields)} · sources={len(sources)}")
    return 0 if result["status"] != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
