#!/usr/bin/env python3
"""Literature translation Skill: contract-first two-pass workflow.

Pass 1 (parse + skeleton)::

    python scripts/main.py --input /input --output /app/output --work /app/work

    -> discovers case.json + task.md + material, parses the PDF (layout-aware
       pdfdoc) or structured text, builds a paragraph translation plan
       (stable P1..Pn ids), extracts a terminology skeleton (work/terms.json),
       and writes a contract-complete partial result.json.

Pass 2 (Agent fills, then recompose)::

    python scripts/main.py --input /input --output /app/output --work /app/work --reuse

    -> reads work/answers.json + work/contract_values.json, merges them over the
       plan/skeleton, builds bilingual DOCX + terminology DOCX/CSV, and writes
       the final result.json + delivery_report.json.

The kernel never invents translations: units the Agent did not supply stay
empty and are reported under `untranslated_or_uncertain` / delivery report.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_docx  # noqa: E402
import term_table  # noqa: E402

MISSING = "<MISSING>"
ALLOWED_EMPTY_LIST_FIELDS = {"translation_notes", "untranslated_or_uncertain"}


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return default


def safe_write(path: Path, payload) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        return True
    except OSError as exc:
        print(f"WARN: cannot write {path}: {exc}", file=sys.stderr)
        return False


def is_empty_value(value) -> bool:
    return value is None or value == "" or value == [] or value == {} or value == MISSING


def norm_text(s: str) -> str:
    s = (s or "").lower()
    return re.sub(r"\s+", " ", s).strip()


def _uniq(items):
    seen = set()
    out = []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


# --------------------------------------------------------------------------- #
# input discovery + material ingestion
# --------------------------------------------------------------------------- #
def find_case(input_dir: Path) -> Path | None:
    for name in ("case.json", "case.yaml", "case.yml"):
        p = input_dir / name
        if p.is_file():
            return p
    return None


def find_material(input_dir: Path) -> list[Path]:
    skip = {"case.json", "case.yaml", "case.yml", "task.md"}
    out = []
    for p in sorted(input_dir.rglob("*")):
        if p.is_file() and p.name.lower() not in skip:
            if p.suffix.lower() in {".pdf", ".json", ".md", ".txt", ".xml", ".csv", ".bib", ".ris"}:
                out.append(p)
    return out


def _json_paragraphs(data) -> list[str]:
    out: list[str] = []

    def walk(node) -> None:
        if isinstance(node, str):
            s = node.strip()
            if len(s) >= 2 and len(out) < 20000:
                out.append(s)
        elif isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            for key in ("text", "content", "paragraph", "paragraphs", "abstract", "body", "source_text"):
                if key in node:
                    walk(node[key])
                    return
            for v in node.values():
                walk(v)

    walk(data)
    return out


def ingest(path: Path) -> dict:
    ext = path.suffix.lower()
    rec = {"path": str(path), "name": path.name, "kind": ext.lstrip("."), "sha256": sha(path)}
    if ext == ".pdf":
        rec["kind"] = "pdf"
        try:
            from pdfdoc import pipeline  # noqa: F401

            doc = pipeline.parse(str(path), ocr_mode="never")
            rec["blocks"] = doc.get("blocks", [])
            rec["tables"] = doc.get("tables", [])
            rec["logical_tables"] = doc.get("logical_tables", [])
            rec["equations"] = doc.get("equations", [])
            rec["references"] = doc.get("references", [])
            rec["figures"] = doc.get("figures", [])
            rec["sections"] = doc.get("sections", [])
            rec["metadata"] = doc.get("metadata", {})
            rec["quality"] = doc.get("quality", {})
            rec["uncertainties"] = doc.get("uncertainties", [])
            rec["text"] = "\n".join(b.get("text", "") for b in doc.get("blocks", []))
            rec["pages"] = (doc.get("quality") or {}).get("pages") or (doc.get("input") or {}).get("pages")
            rec["parsed"] = True
            rec["doc_status"] = doc.get("status", "success")
        except Exception as exc:  # noqa: BLE001
            try:
                import pymupdf

                d = pymupdf.open(str(path))
                text = "\n".join(page.get_text() for page in d)
                rec["text"] = text
                rec["pages"] = d.page_count
                rec["parsed"] = True
                rec["fallback"] = str(exc)
            except Exception as exc2:  # noqa: BLE001
                rec["parsed"] = False
                rec["error"] = f"{exc} | {exc2}"
    elif ext == ".json":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            rec["data"] = data
            rec["paragraphs"] = _json_paragraphs(data)
            rec["parsed"] = True
        except Exception as exc:  # noqa: BLE001
            rec["parsed"] = False
            rec["error"] = str(exc)
    else:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            rec["parsed"] = False
            rec["error"] = str(exc)
            return rec
        rec["text"] = text
        rec["paragraphs"] = [s for s in text.split("\n") if s.strip()]
        rec["parsed"] = True
    return rec


# --------------------------------------------------------------------------- #
# paragraph translation plan
# --------------------------------------------------------------------------- #
def _y0(bbox) -> float:
    if isinstance(bbox, (list, tuple)) and len(bbox) >= 4:
        try:
            return float(bbox[1])
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def _continue(a: dict, b: dict) -> bool:
    if a.get("type") not in ("body", "abstract") or b.get("type") not in ("body", "abstract"):
        return False
    a_cont = a.get("continuation") or a.get("flags") or []
    b_cont = b.get("continuation") or b.get("flags") or []
    return (
        "continues_next_page" in a_cont or "continued_from_previous_page" in b_cont
    ) and b.get("page") == (a.get("page") or 0) + 1


def _table_position(units: list[dict], page: int, y: float) -> int:
    last_same = None
    first_later = None
    for i, u in enumerate(units):
        up = u.get("page")
        uy = u.get("_sort_y")
        if up == page and (uy is None or uy < y + 2):
            last_same = i
        if first_later is None and up is not None and up > page:
            first_later = i
            break
    if last_same is not None:
        return last_same + 1
    if first_later is not None:
        return first_later
    return len(units)


def _plan_from_pdf(m: dict) -> list[dict]:
    blocks = m.get("blocks", [])
    units: list[dict] = []
    for b in blocks:
        text = (b.get("text") or "").strip()
        if not text:
            continue
        t = b.get("type") or b.get("kind") or "body"
        if t in ("reference", "equation_number"):
            continue
        page = b.get("page")
        base = {
            "material": m.get("name", ""),
            "type": t,
            "source_ids": [b.get("id") or f"p{page}-b"],
            "page": page,
            "pages": [page],
            "section": b.get("section", ""),
            "source_text": text,
            "continuation": b.get("continuation", []),
            "flags": b.get("flags", []),
            "_sort_y": _y0(b.get("bbox")),
        }
        if t == "equation":
            mnum = re.search(r"\(\s*(\d{1,3}[a-z]?)\s*\)\s*$", text)
            base["equation_number"] = mnum.group(1) if mnum else None
            base["markup"] = b.get("markup", "")
        elif t in ("caption",):
            base["role"] = b.get("role", "")
        units.append(base)

    merged: list[dict] = []
    for u in units:
        if merged and _continue(merged[-1], u):
            prev = merged[-1]
            prev["source_ids"] = prev["source_ids"] + u["source_ids"]
            prev["pages"] = sorted(set(prev.get("pages", []) + u.get("pages", [])))
            prev["page"] = prev["pages"][0]
            prev["source_text"] = prev["source_text"] + " " + u["source_text"]
            prev["continuation"] = _uniq(prev.get("continuation", []) + u.get("continuation", []))
            prev["flags"] = _uniq(prev.get("flags", []) + u.get("flags", []))
            prev["_sort_y"] = prev.get("_sort_y")
        else:
            merged.append(u)

    for t in sorted(m.get("tables", []), key=lambda t: (t.get("page", 0), _y0(t.get("bbox")))):
        cap = (t.get("caption") or "").strip()
        md = (t.get("markdown") or "").strip()
        source_text = (cap + "\n" + md).strip() if (cap or md) else ""
        unit = {
            "material": m.get("name", ""),
            "type": "table",
            "source_ids": [t.get("id") or f"p{t.get('page')}-t"],
            "page": t.get("page"),
            "pages": [t.get("page")],
            "section": "",
            "source_text": source_text,
            "table_markdown": md,
            "table_caption": cap,
            "continuation": [],
            "flags": [],
        }
        merged.insert(_table_position(merged, t.get("page", 0), _y0(t.get("bbox"))), unit)

    for r in m.get("references", []):
        merged.append({
            "material": m.get("name", ""),
            "type": "reference",
            "source_ids": [r.get("id") or f"ref{r.get('index')}"],
            "page": r.get("page"),
            "pages": [r.get("page")],
            "section": "References",
            "source_text": r.get("text", ""),
            "reference_index": r.get("index"),
            "continuation": [],
            "flags": [],
        })

    for i, u in enumerate(merged, 1):
        u["paragraph_id"] = f"P{i}"
        u.pop("_sort_y", None)
    return merged


def build_plan(material: list[dict]) -> list[dict]:
    units: list[dict] = []
    for m in material or []:
        if m.get("kind") == "pdf" and m.get("blocks"):
            units.extend(_plan_from_pdf(m))
        else:
            for i, para in enumerate(m.get("paragraphs", []) or []):
                if not para.strip():
                    continue
                units.append({
                    "material": m.get("name", ""),
                    "type": "body",
                    "source_ids": [f"{m.get('name', 'text')}#p{i + 1}"],
                    "page": None,
                    "pages": [],
                    "section": "",
                    "source_text": para.strip(),
                    "continuation": [],
                    "flags": [],
                })
    for i, u in enumerate(units, 1):
        u["paragraph_id"] = f"P{i}"
    return units


def build_sources(material: list[dict]) -> list[dict]:
    sources: list[dict] = []
    for m in material or []:
        for b in m.get("blocks", []):
            sources.append({
                "id": b.get("id"),
                "page": b.get("page"),
                "bbox": b.get("bbox"),
                "kind": b.get("type") or b.get("kind"),
                "section": b.get("section", ""),
                "quote": (b.get("text") or "")[:300],
            })
        for t in m.get("tables", []):
            sources.append({
                "id": t.get("id"),
                "page": t.get("page"),
                "bbox": t.get("bbox"),
                "kind": "table",
                "section": "",
                "quote": (t.get("caption") or "")[:300],
            })
        for i, p in enumerate(m.get("paragraphs", []) or []):
            sources.append({
                "id": f"{m.get('name', 'text')}#p{i + 1}",
                "page": None,
                "kind": "text",
                "section": "",
                "quote": (p or "")[:300],
            })
    return sources


# --------------------------------------------------------------------------- #
# agent answer merging with evidence verification
# --------------------------------------------------------------------------- #
def locate(quote: str, material: list[dict]) -> dict | None:
    q = norm_text(quote)
    if not q:
        return None
    for m in material or []:
        for b in m.get("blocks", []):
            if q in norm_text(b.get("text", "")):
                return {"source_id": b.get("id"), "page": b.get("page"),
                        "bbox": b.get("bbox"), "kind": b.get("type") or b.get("kind")}
        for t in m.get("tables", []):
            hay = "\n".join(str(t.get(k, "")) for k in ("caption", "markdown"))
            if q in norm_text(hay):
                return {"source_id": t.get("id"), "page": t.get("page"),
                        "bbox": t.get("bbox"), "kind": "table"}
        for i, p in enumerate(m.get("paragraphs", []) or []):
            if q in norm_text(p):
                return {"source_id": f"{m.get('name', 'text')}#p{i + 1}",
                        "page": None, "kind": "text"}
    return None


def merge_answers(answers_in, material: list[dict]) -> list[dict]:
    if isinstance(answers_in, dict):
        answers_in = answers_in.get("answers", [])
    if not isinstance(answers_in, list):
        return []
    answers, unresolved = [], []
    for a in answers_in:
        if not isinstance(a, dict):
            continue
        ev = []
        for e in a.get("evidence", []) or []:
            if not isinstance(e, dict):
                continue
            loc = locate(str(e.get("quote", "")), material)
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
    return answers


# --------------------------------------------------------------------------- #
# bilingual paragraph expansion
# --------------------------------------------------------------------------- #
def _expand_bilingual(plan: list[dict], raw) -> list[dict]:
    """raw may be a dict {P1: {translation, ...}} or a full list."""
    trans_map: dict[str, dict] = {}
    if isinstance(raw, dict):
        # allow {"bilingual_paragraphs": {...}} wrapper
        if "bilingual_paragraphs" in raw and isinstance(raw["bilingual_paragraphs"], dict):
            raw = raw["bilingual_paragraphs"]
        for k, v in raw.items():
            if isinstance(v, dict):
                trans_map[k] = v
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get("paragraph_id"):
                trans_map[item["paragraph_id"]] = item

    out = []
    for p in plan or []:
        pid = p.get("paragraph_id", "")
        tr = trans_map.get(pid, {})
        if not isinstance(tr, dict):
            tr = {}
        translation = tr.get("translation", "")
        entry = {
            "paragraph_id": pid,
            "type": p.get("type", ""),
            "section": p.get("section", ""),
            "page": p.get("page"),
            "pages": p.get("pages", []),
            "source_ids": p.get("source_ids", []),
            "source_text": p.get("source_text", ""),
            "translation": translation,
            "translation_basis": tr.get("translation_basis", ""),
            "uncertain": bool(tr.get("uncertain", False)),
            "continuation": p.get("continuation", []),
            "flags": p.get("flags", []),
        }
        # carry structural detail that reviewers need for formulas/references
        if p.get("equation_number") is not None:
            entry["equation_number"] = p.get("equation_number")
        if p.get("reference_index") is not None:
            entry["reference_index"] = p.get("reference_index")
        if p.get("table_caption") is not None:
            entry["table_caption"] = p.get("table_caption")
        if p.get("table_markdown") is not None:
            entry["table_markdown"] = p.get("table_markdown")
        out.append(entry)
    return out


def _trans_map_from_bilingual(bilingual: list[dict]) -> dict[str, dict]:
    return {
        p["paragraph_id"]: {
            "translation": p.get("translation", ""),
            "translation_basis": p.get("translation_basis", ""),
            "uncertain": p.get("uncertain", False),
        }
        for p in bilingual
    }


# --------------------------------------------------------------------------- #
# composition + artifacts + audit
# --------------------------------------------------------------------------- #
def _collect_untranslated(plan: list[dict], bilingual: list[dict], agent_uncertain) -> list[dict]:
    by_id = {p.get("paragraph_id"): p for p in bilingual}
    existing = {(u.get("paragraph_id"), norm_text(str(u.get("source_span", "")))) for u in agent_uncertain
                if isinstance(u, dict)}
    out = [u for u in agent_uncertain if isinstance(u, dict)]
    for p in plan or []:
        pid = p.get("paragraph_id", "")
        tr = by_id.get(pid, {})
        if (tr.get("translation") or "").strip():
            continue
        span = (p.get("source_text") or "")[:80]
        key = (pid, norm_text(span))
        if key in existing:
            continue
        out.append({
            "paragraph_id": pid,
            "type": p.get("type", ""),
            "page": p.get("page"),
            "source_span": span,
            "reason": "no translation supplied",
            "suggestion": "translate the paragraph or mark it as keep-original (formula/image)",
        })
    return out


def compose(case: dict, material: list[dict], plan: list[dict], terms_skeleton: list[dict],
            answers: list[dict], contract_values: dict, task_text: str, reuse: bool) -> dict:
    contract = case.get("output_contract") or {}
    if isinstance(contract, list):
        contract = {k: "" for k in contract}
    if not isinstance(contract_values, dict):
        contract_values = {}

    terms_final = contract_values.get("terminology_table")
    if isinstance(terms_final, dict) and "terms" in terms_final:
        terms_final = terms_final["terms"]
    if is_empty_value(terms_final):
        terms_final = list(terms_skeleton or [])
    elif not isinstance(terms_final, list):
        terms_final = list(terms_skeleton or [])

    bilingual = _expand_bilingual(plan, contract_values.get("bilingual_paragraphs"))
    agent_notes = contract_values.get("translation_notes", [])
    if not isinstance(agent_notes, list):
        agent_notes = []
    agent_uncertain = contract_values.get("untranslated_or_uncertain", [])
    if not isinstance(agent_uncertain, list):
        agent_uncertain = []
    uncertain = _collect_untranslated(plan, bilingual, agent_uncertain)

    main_result: dict = {}
    for key in contract:
        if key == "terminology_table":
            main_result[key] = terms_final
        elif key == "bilingual_paragraphs":
            main_result[key] = bilingual
        elif key == "translation_notes":
            main_result[key] = agent_notes
        elif key == "untranslated_or_uncertain":
            main_result[key] = uncertain
        else:
            main_result[key] = contract_values.get(key, MISSING)

    # paragraph coverage
    missing_paras = [p["paragraph_id"] for p in bilingual if not (p.get("translation") or "").strip()]
    missing_contract = []
    for k, v in main_result.items():
        if k in ALLOWED_EMPTY_LIST_FIELDS:
            continue
        if is_empty_value(v):
            missing_contract.append(k)
    if missing_paras:
        missing_contract.append("bilingual_paragraphs.translation")

    material_failed = bool(material) and all(not m.get("parsed") for m in material)
    status = "failed" if (not material or material_failed) else ("success" if not missing_contract else "partial")

    result = {
        "case_id": case.get("case_id") or case.get("id") or "unknown",
        "status": status,
        "task": task_text,
        "answers": answers,
        "main_result": main_result,
        "contract_fields": main_result,
        "sources": build_sources(material),
        "uncertainty": [],
        "change_records": [],
        "generated_at": now(),
        "plan": {
            "total_paragraphs": len(plan),
            "translated_paragraphs": len(plan) - len(missing_paras),
            "missing_paragraphs": missing_paras,
            "terminology_entries": len(terms_final),
            "terminology_with_translation": sum(1 for t in terms_final if (t.get("translation") or "").strip())
            if isinstance(terms_final, list) else 0,
        },
    }
    # parser-level uncertainties
    for m in material or []:
        for u in m.get("uncertainties", []) or []:
            result["uncertainty"].append(u)
    return result


def build_artifacts(material: list[dict], plan: list[dict], bilingual: list[dict],
                    terms_final: list[dict], case_id: str, output_dir: Path) -> list[str]:
    names: list[str] = []
    if not plan:
        return names
    title = "双语对照翻译"
    meta = [
        f"case_id: {case_id}",
        "本文件由 literature-translator Skill 生成；原文来自输入材料，译文需人工复核。",
    ]
    src = material[0].get("name", "") if material else ""
    if src:
        meta.append(f"source: {src}")
    pages = material[0].get("pages") if material else None
    if pages is not None:
        meta.append(f"pages: {pages}")
    try:
        docx_path = output_dir / "bilingual_translation.docx"
        build_docx.build_bilingual(plan, _trans_map_from_bilingual(bilingual),
                                   terms_final if isinstance(terms_final, list) else [],
                                   docx_path, title=title, meta=meta)
        names.append("bilingual_translation.docx")
    except Exception as exc:  # noqa: BLE001
        print(f"WARN: bilingual DOCX failed: {exc}", file=sys.stderr)

    if isinstance(terms_final, list) and terms_final:
        try:
            build_docx.build_terms_docx(terms_final, output_dir / "terminology_table.docx")
            names.append("terminology_table.docx")
        except Exception as exc:  # noqa: BLE001
            print(f"WARN: terminology DOCX failed: {exc}", file=sys.stderr)
        try:
            build_docx.build_terms_csv(terms_final, output_dir / "terminology_table.csv")
            names.append("terminology_table.csv")
        except Exception as exc:  # noqa: BLE001
            print(f"WARN: terminology CSV failed: {exc}", file=sys.stderr)
    return names


def audit(result: dict, output_dir: Path, missing_contract: list[str],
          artifact_names: list[str]) -> dict:
    checks: list[dict] = []
    checks.append({"name": "case_id", "status": "pass" if result.get("case_id") else "fail"})
    checks.append({"name": "main_result_object",
                   "status": "pass" if isinstance(result.get("main_result"), dict) else "fail"})
    checks.append({"name": "output_contract_filled",
                   "status": "pass" if not missing_contract else "fail",
                   "detail": f"missing={missing_contract}"})
    checks.append({"name": "answers_object",
                   "status": "pass" if isinstance(result.get("answers"), list) else "warn"})
    checks.append({"name": "sources_nonempty",
                   "status": "pass" if result.get("sources") else "warn"})
    plan = result.get("plan", {})
    checks.append({"name": "paragraph_coverage",
                   "status": "pass" if not plan.get("missing_paragraphs") else "fail",
                   "detail": f"translated={plan.get('translated_paragraphs')}/{plan.get('total_paragraphs')}"})
    checks.append({"name": "terminology_translation",
                   "status": "pass" if plan.get("terminology_with_translation") else "warn",
                   "detail": f"terms_with_translation={plan.get('terminology_with_translation')}/{plan.get('terminology_entries')}"})
    for name in artifact_names:
        checks.append({"name": f"artifact_{name}",
                       "status": "pass" if (output_dir / name).exists() else "warn",
                       "detail": name})
    failed = [c for c in checks if c["status"] == "fail"]
    warnings = [c for c in checks if c["status"] == "warn"]
    report = {
        "schema": "literature-translator/delivery-report/1.0",
        "status": "complete" if not failed else "partial",
        "summary": {
            "checks": len(checks),
            "passed": len(checks) - len(failed) - len(warnings),
            "failed": len(failed),
            "warnings": len(warnings),
            "contract_missing": missing_contract,
        },
        "checks": checks,
        "limitations": ["fields left <MISSING> or paragraphs left untranslated were not supplied by the agent"]
        if missing_contract else [],
    }
    (output_dir / "delivery_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--ocr", choices=["auto", "never", "force"], default="never")
    ap.add_argument("--reuse", action="store_true")
    ap.add_argument("--max-terms", type=int, default=200)
    args = ap.parse_args()

    t0 = time.time()
    input_dir = Path(args.input)
    output_dir = Path(args.output)
    work_dir = Path(args.work)
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    case_path = find_case(input_dir)
    if case_path is None:
        result = {"case_id": "unknown", "status": "failed",
                  "error": "no case.json/yaml under the input directory",
                  "uncertainty": [], "sources": [], "change_records": []}
        (output_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"FAILED: no case under {input_dir}", file=sys.stderr)
        return 1
    case = load_json(case_path, {})
    if not isinstance(case, dict):
        case = {}
    task_path = input_dir / "task.md"
    task_text = task_path.read_text(encoding="utf-8", errors="replace") if task_path.is_file() else ""

    parse_cache = work_dir / "parse.json"
    if args.reuse and parse_cache.is_file():
        cached = load_json(parse_cache, {})
        material = cached.get("material", []) if isinstance(cached, dict) else []
        plan = cached.get("translation_plan", []) if isinstance(cached, dict) else []
        terms_skeleton = cached.get("terms", []) if isinstance(cached, dict) else []
    else:
        material = [ingest(p) for p in find_material(input_dir)]
        plan = build_plan(material)
        terms_skeleton = term_table.extract_terms(material, max_terms=args.max_terms)
        (work_dir / "parse.json").write_text(
            json.dumps({"case_id": case.get("case_id"), "case": case, "material": material,
                        "translation_plan": plan, "terms": terms_skeleton},
                       ensure_ascii=False, indent=1), encoding="utf-8")
        (work_dir / "translation_plan.json").write_text(
            json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
        (work_dir / "terms.json").write_text(
            json.dumps({"schema": "literature-translator/terms/1.0", "terms": terms_skeleton},
                       ensure_ascii=False, indent=1), encoding="utf-8")

    answers_in = load_json(work_dir / "answers.json", [])
    contract_values = load_json(work_dir / "contract_values.json", {})

    result = compose(case, material, plan, terms_skeleton, answers_in, contract_values,
                     task_text, args.reuse)
    result["answers"] = merge_answers(answers_in, material)
    result["change_records"] = [{
        "event": "composed_result", "at": result["generated_at"],
        "pass": "reuse" if args.reuse else "first-pass",
        "note": "local/translation kernel composition",
    }]

    missing_contract = []
    for k, v in result["main_result"].items():
        if k in ALLOWED_EMPTY_LIST_FIELDS:
            continue
        if is_empty_value(v):
            missing_contract.append(k)
    if result["plan"].get("missing_paragraphs"):
        missing_contract.append("bilingual_paragraphs.translation")
    if missing_contract:
        result["uncertainty"].append(
            "output_contract fields still need task-specific values: " + ", ".join(missing_contract))
        if result["status"] == "success":
            result["status"] = "partial"

    artifact_names = build_artifacts(material, plan, result["main_result"].get("bilingual_paragraphs", []),
                                     result["main_result"].get("terminology_table", []),
                                     result.get("case_id", "unknown"), output_dir)
    artifacts = {}
    for n in artifact_names:
        key = n.rsplit(".", 1)[0]
        if key in artifacts:
            key = n.replace(".", "_")
        artifacts[key] = n
    result["artifacts"] = artifacts
    result["runtime_seconds"] = round(time.time() - t0, 2)

    (output_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    (output_dir / "document.json").write_text(
        json.dumps({"material": material}, ensure_ascii=False, indent=1), encoding="utf-8")
    (output_dir / "quality.json").write_text(json.dumps({
        "materials": len(material),
        "sources": len(result["sources"]),
        "contract_total": len(case.get("output_contract") or {}),
        "contract_filled": len(case.get("output_contract") or {}) - len(missing_contract),
        "paragraph_total": result["plan"].get("total_paragraphs"),
        "paragraph_translated": result["plan"].get("translated_paragraphs"),
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    report = audit(result, output_dir, missing_contract, artifact_names)

    print(f"wrote {output_dir / 'result.json'} · status={result['status']} · "
          f"contract={len(case.get('output_contract') or {}) - len(missing_contract)}/"
          f"{len(case.get('output_contract') or {})} · "
          f"paragraphs={result['plan'].get('translated_paragraphs')}/{result['plan'].get('total_paragraphs')} · "
          f"sources={len(result['sources'])} · delivery={report['status']}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        import traceback

        tb = traceback.format_exc()
        print("ERROR: unhandled exception in literature-translator main.py", file=sys.stderr)
        print(tb, file=sys.stderr)
        # Degrade to an honest failed result instead of crashing the harness.
        for candidate in ("/app/output", "output"):
            try:
                Path(candidate).mkdir(parents=True, exist_ok=True)
                (Path(candidate) / "result.json").write_text(
                    json.dumps({
                        "case_id": "unknown", "status": "failed",
                        "error": f"{type(exc).__name__}: {exc}",
                        "traceback": tb[-4000:], "sources": [],
                        "uncertainty": ["unhandled exception during translation pipeline"],
                        "change_records": [],
                    }, ensure_ascii=False, indent=2), encoding="utf-8")
                break
            except OSError:
                continue
        raise SystemExit(1)
