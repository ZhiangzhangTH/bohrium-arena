#!/usr/bin/env python3
"""Literature translation Skill: contract-first two-pass workflow.

Pass 1 (parse + skeleton)::

    python scripts/main.py --input /input --output /app/output --work /app/work

    -> discovers case.json + task.md + material, parses the PDF (layout-aware
       pdfdoc) or structured text, builds a paragraph translation plan
       (stable P1..Pn ids), extracts a terminology skeleton (work/terms.json),
       and writes a contract-key-complete skeleton with case_status=incomplete.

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
import translation_checks  # noqa: E402

ALLOWED_EMPTY_LIST_FIELDS = {"translation_notes", "untranslated_or_uncertain"}
RESERVED_ROOT_FIELDS = {"case_id", "status", "case_status", "parse", "sources", "uncertainty",
                        "change_records", "main_result", "contract_fields", "missing_information"}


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
    return value is None or value == "" or value == [] or value == {}


def empty_contract_value(descriptor):
    """Type-shaped empty value; absence is explained in missing_information."""
    if isinstance(descriptor, dict):
        kind = str(descriptor.get("type", "")).lower()
        if kind == "array" or "items" in descriptor:
            return []
        if kind == "object" or "properties" in descriptor:
            return {}
        if kind == "boolean":
            return None
    if isinstance(descriptor, list):
        return []
    return None


def missing_item(field: str, reason: str, blocking: bool, action: str) -> dict:
    return {"field": field, "reason": reason, "required": True,
            "blocking": blocking, "action": action}


def status_payload(case_status: str, parse_status: str, missing: list[dict], **parse_extra) -> dict:
    return {
        "status": case_status,
        "case_status": case_status,
        "parse": {"status": parse_status, **parse_extra},
        "missing_information": {"count": len(missing), "items": missing},
    }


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


def ingest(path: Path, ocr_mode: str = "never") -> dict:
    ext = path.suffix.lower()
    rec = {"path": str(path), "name": path.name, "kind": ext.lstrip("."), "sha256": sha(path)}
    if ext == ".pdf":
        rec["kind"] = "pdf"
        try:
            from pdfdoc import pipeline  # noqa: F401

            doc = pipeline.parse(str(path), ocr_mode=ocr_mode)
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
    """Merge only explicit adjacent cross-page body/abstract continuations."""
    if a.get("type") not in ("body", "abstract") or b.get("type") not in ("body", "abstract"):
        return False
    if a.get("material") != b.get("material") or b.get("page") != (a.get("page") or 0) + 1:
        return False
    a_cont = list(a.get("continuation") or []) + list(a.get("flags") or [])
    b_cont = list(b.get("continuation") or []) + list(b.get("flags") or [])
    if "continues_next_page" not in a_cont or "continued_from_previous_page" not in b_cont:
        return False
    a_text, b_text = (a.get("source_text") or "").rstrip(), (b.get("source_text") or "").lstrip()
    if a_text.endswith((".", "!", "?", "。", "！", "？")):
        return False
    return bool(b_text) and (b_text[:1].islower() or a_text.endswith("-"))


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
            "continuation_links": [],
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
            from_page, to_page = prev.get("pages", [prev.get("page")])[-1], u.get("page")
            join = "hyphen" if (prev.get("source_text") or "").rstrip().endswith("-") else "space"
            prev["source_ids"] = prev["source_ids"] + u["source_ids"]
            prev["pages"] = sorted(set(prev.get("pages", []) + u.get("pages", [])))
            prev["page"] = prev["pages"][0]
            prev["source_text"] = prev["source_text"].rstrip() + ("" if join == "hyphen" else " ") + u["source_text"].lstrip()
            prev["continuation"] = _uniq(prev.get("continuation", []) + u.get("continuation", []))
            prev.setdefault("continuation_links", []).append({
                "from_page": from_page, "to_page": to_page, "from_source_id": prev["source_ids"][-2],
                "to_source_id": u["source_ids"][0], "join": join,
            })
            prev["flags"] = _uniq(prev.get("flags", []) + u.get("flags", []) + ["cross_page_merged"])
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
        u.setdefault("continuation_links", [])
        u["source_key"] = hashlib.sha256((u.get("material", "") + "\0" + "\0".join(u.get("source_ids", []))).encode("utf-8")).hexdigest()[:20]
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
        u.setdefault("continuation_links", [])
        u["source_key"] = hashlib.sha256((u.get("material", "") + "\0" + "\0".join(u.get("source_ids", []))).encode("utf-8")).hexdigest()[:20]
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
        keep_original = bool(tr.get("keep_original", False))
        translation = tr.get("translation", "")
        if keep_original and not str(translation).strip() and p.get("type") in ("equation", "reference"):
            translation = p.get("source_text", "")
        entry = {
            "paragraph_id": pid,
            "source_key": p.get("source_key", ""),
            "type": p.get("type", ""),
            "section": p.get("section", ""),
            "page": p.get("page"),
            "pages": p.get("pages", []),
            "source_ids": p.get("source_ids", []),
            "source_text": p.get("source_text", ""),
            "translation": translation,
            "translation_basis": tr.get("translation_basis", ""),
            "uncertain": bool(tr.get("uncertain", False)),
            "keep_original": keep_original,
            "continuation": p.get("continuation", []),
            "continuation_links": p.get("continuation_links", []),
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
def _contract_role(key: str) -> str | None:
    k = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", str(key).lower())
    if k == "terminologytable" or "terminolog" in k or "术语" in k:
        return "terminology_table"
    if k == "bilinguaparagraphs" or "bilingual" in k or "双语" in k or ("段落" in k and "翻译" in k):
        return "bilingual_paragraphs"
    if k == "translationnotes" or "translationnote" in k:
        return "translation_notes"
    if k == "untranslatedoruncertain" or "untranslat" in k or "uncertainparagraph" in k:
        return "untranslated_or_uncertain"
    return None


def _role_value(values: dict, role: str):
    for key, value in values.items():
        if _contract_role(key) == role:
            return value.get("value") if isinstance(value, dict) and "value" in value else value
    return None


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
    contract = case.get("output_contract") or case.get("output") or {}
    if isinstance(contract, list):
        contract = {k: "" for k in contract}
    if not isinstance(contract, dict):
        contract = {}
    if not isinstance(contract_values, dict):
        contract_values = {}

    terms_final = _role_value(contract_values, "terminology_table")
    if isinstance(terms_final, dict) and "terms" in terms_final:
        terms_final = terms_final["terms"]
    if is_empty_value(terms_final) or not isinstance(terms_final, list):
        terms_final = list(terms_skeleton or [])

    raw_bilingual = _role_value(contract_values, "bilingual_paragraphs")
    bilingual = _expand_bilingual(plan, raw_bilingual)
    bilingual, fidelity = translation_checks.check_bilingual(bilingual)
    terms_final, term_issues, term_lock = translation_checks.lock_terminology(terms_final, bilingual)
    agent_notes = _role_value(contract_values, "translation_notes") or []
    if not isinstance(agent_notes, list):
        agent_notes = []
    agent_uncertain = _role_value(contract_values, "untranslated_or_uncertain") or []
    if not isinstance(agent_uncertain, list):
        agent_uncertain = []
    uncertain = _collect_untranslated(plan, bilingual, agent_uncertain)

    main_result: dict = {}
    for key, descriptor in contract.items():
        role = _contract_role(key)
        if role == "terminology_table":
            value = terms_final
        elif role == "bilingual_paragraphs":
            value = bilingual
        elif role == "translation_notes":
            value = agent_notes
        elif role == "untranslated_or_uncertain":
            value = uncertain
        elif key in contract_values:
            raw = contract_values[key]
            value = raw.get("value") if isinstance(raw, dict) and "value" in raw else raw
        else:
            value = empty_contract_value(descriptor)
        main_result[key] = value

    missing_paras = [p["paragraph_id"] for p in bilingual if not (p.get("translation") or "").strip()]
    missing: list[dict] = []
    for k, v in main_result.items():
        if k not in ALLOWED_EMPTY_LIST_FIELDS and is_empty_value(v):
            missing.append(missing_item(k, "required output_contract value was not supplied", reuse,
                                        "Agent must fill this field from the actual source and recompose with --reuse"))
    if missing_paras:
        missing.append(missing_item("bilingual_paragraphs.translation",
                                    "paragraphs without translation: " + ", ".join(missing_paras), reuse,
                                    "supply every planned paragraph ID; equations/references may use explicit keep_original"))
    for issue in term_issues:
        missing.append(missing_item("terminology_table." + str(issue.get("term_id") or issue.get("code")),
                                    json.dumps(issue, ensure_ascii=False), reuse,
                                    "correct the locked term or paragraph translation; do not add a second ad-hoc translation"))
    for failure in fidelity["failed_paragraphs"]:
        if "translation_present" in failure["checks"]:
            continue
        missing.append(missing_item("bilingual_paragraphs." + str(failure["paragraph_id"]),
                                    "fidelity checks failed: " + ", ".join(failure["checks"]), reuse,
                                    "restore exact numbers/citations/formulas and preserve negation, modality and logic"))
    supplied_list = list(raw_bilingual or []) if isinstance(raw_bilingual, dict) else [
        p.get("paragraph_id") for p in raw_bilingual or [] if isinstance(p, dict)] if isinstance(raw_bilingual, list) else []
    supplied_ids = set(supplied_list)
    unknown_ids = sorted(str(x) for x in supplied_ids if x not in {p.get("paragraph_id") for p in plan})
    duplicate_ids = sorted(str(x) for x in supplied_ids if supplied_list.count(x) > 1)
    if unknown_ids or duplicate_ids:
        missing.append(missing_item("bilingual_paragraphs",
                                    "unknown IDs: " + ", ".join(unknown_ids) + "; duplicate IDs: " + ", ".join(duplicate_ids), reuse,
                                    "use each stable ID from translation_plan.json exactly once"))

    no_material = not material
    material_failed = bool(material) and all(not m.get("parsed") for m in material)
    if no_material or material_failed:
        parse_status = "failed"
    else:
        parse_status = "partial" if any((not m.get("parsed")) or m.get("doc_status") in ("partial", "failed")
                                        for m in material) else "ok"
    blocking = any(m["blocking"] for m in missing)
    if material_failed:
        case_status = "failed"
    elif no_material or blocking:
        case_status = "blocked"
    elif not reuse or missing or parse_status != "ok" or any(p.get("uncertain") for p in bilingual):
        case_status = "incomplete"
    else:
        case_status = "complete"
    if not no_material and not material_failed and not reuse:
        case_status = "incomplete"  # a first-pass skeleton is never complete or blocked merely for pending Agent work
        for item in missing:
            item["blocking"] = False
            item["phase"] = "awaiting_second_pass"

    uncertainties = []
    for m in material or []:
        uncertainties.extend(str(u) for u in m.get("uncertainties", []) or [])
        if m.get("fallback"):
            uncertainties.append(f"{m.get('name')}: layout parser fallback used: {m['fallback']}")
        if m.get("error"):
            uncertainties.append(f"{m.get('name')}: {m['error']}")
    result = {
        "case_id": str(case.get("case_id") or case.get("id") or "unknown"),
        **status_payload(case_status, parse_status, missing, materials=len(material), parsed_materials=sum(bool(m.get("parsed")) for m in material)),
        "task": task_text,
        "answers": answers,
        "main_result": main_result,
        "contract_fields": main_result,
        "sources": build_sources(material),
        "uncertainty": uncertainties,
        "change_records": [],
        "generated_at": now(),
        "translation_quality": fidelity,
        "terminology_lock_sha256": term_lock["lock_sha256"],
        "plan": {
            "total_paragraphs": len(plan),
            "translated_paragraphs": len(plan) - len(missing_paras),
            "missing_paragraphs": missing_paras,
            "cross_page_continuations": sum(len(p.get("continuation_links", [])) for p in plan),
            "terminology_entries": len(terms_final),
            "terminology_with_translation": sum(1 for t in terms_final if (t.get("translation") or "").strip()),
            "terminology_issues": len(term_issues),
        },
    }
    for key, value in main_result.items():
        if key not in RESERVED_ROOT_FIELDS:
            result[key] = value
        else:
            result["uncertainty"].append(f"output_contract key {key!r} is reserved; its value is retained in contract_fields")
    result["_terminology_lock"] = term_lock  # consumed by main, removed before result.json is written
    result["_bilingual_build"] = bilingual
    result["_terms_build"] = terms_final
    return result


def build_artifacts(material: list[dict], plan: list[dict], bilingual: list[dict],
                    terms_final: list[dict], case_id: str, output_dir: Path) -> tuple[list[str], list[str]]:
    names: list[str] = []
    errors: list[str] = []
    output_dir.mkdir(parents=True, exist_ok=True)
    if not plan:
        return names, ["no paragraph plan; editable artifacts were not generated"]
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
        errors.append(f"bilingual DOCX failed: {type(exc).__name__}: {exc}")
        print(f"WARN: {errors[-1]}", file=sys.stderr)

    terms_final = terms_final if isinstance(terms_final, list) else []
    try:
        build_docx.build_terms_docx(terms_final, output_dir / "terminology_table.docx")
        names.append("terminology_table.docx")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"terminology DOCX failed: {type(exc).__name__}: {exc}")
        print(f"WARN: {errors[-1]}", file=sys.stderr)
    try:
        build_docx.build_terms_csv(terms_final, output_dir / "terminology_table.csv")
        names.append("terminology_table.csv")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"terminology CSV failed: {type(exc).__name__}: {exc}")
        print(f"WARN: {errors[-1]}", file=sys.stderr)
    return names, errors


def audit(result: dict, output_dir: Path, missing: list[dict],
          artifact_names: list[str]) -> dict:
    checks: list[dict] = []
    checks.append({"name": "case_id", "status": "pass" if result.get("case_id") else "fail"})
    checks.append({"name": "status_axes", "status": "pass" if result.get("status") == result.get("case_status") and result.get("parse", {}).get("status") in ("ok", "partial", "failed") else "fail"})
    checks.append({"name": "main_result_object", "status": "pass" if isinstance(result.get("main_result"), dict) else "fail"})
    checks.append({"name": "output_contract_filled", "status": "pass" if not missing else "fail",
                   "detail": f"missing={missing}"})
    plan = result.get("plan", {})
    checks.append({"name": "paragraph_coverage", "status": "pass" if not plan.get("missing_paragraphs") else "fail",
                   "detail": f"translated={plan.get('translated_paragraphs')}/{plan.get('total_paragraphs')}"})
    checks.append({"name": "terminology_lock", "status": "pass" if not plan.get("terminology_issues") else "fail",
                   "detail": f"issues={plan.get('terminology_issues')}"})
    quality = result.get("translation_quality", {})
    checks.append({"name": "translation_fidelity", "status": "pass" if not quality.get("failed_paragraphs") else "fail",
                   "detail": f"failed={quality.get('failed_paragraphs', [])}"})
    for name in ("bilingual_translation.docx", "terminology_table.docx", "terminology_table.csv"):
        checks.append({"name": f"artifact_{name}", "status": "pass" if name in artifact_names and (output_dir / name).stat().st_size > 0 else "fail"})
    failed = [c for c in checks if c["status"] == "fail"]
    report = {
        "schema": "literature-translator/delivery-report/2.0",
        "status": result.get("case_status", "failed"),
        "summary": {"checks": len(checks), "passed": len(checks) - len(failed),
                    "failed": len(failed), "missing_information": missing},
        "checks": checks,
        "limitations": list(result.get("uncertainty", [])),
    }
    (output_dir / "delivery_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def _manifest(paths: list[Path]) -> list[dict]:
    return [{"path": str(p.resolve()), "sha256": sha(p)} for p in paths]


def _questions(case: dict) -> list:
    values = case.get("questions") or case.get("question_list") or []
    if isinstance(values, dict):
        return list(values.values())
    return values if isinstance(values, list) else []


def _refresh_case_status(result: dict, reuse: bool) -> None:
    missing = result["missing_information"]["items"]
    result["missing_information"]["count"] = len(missing)
    if result["case_status"] == "failed":
        return
    if not reuse:
        result["case_status"] = result["status"] = "incomplete"
        for item in missing:
            item["blocking"] = False
            item["phase"] = "awaiting_second_pass"
    elif any(x.get("blocking") for x in missing):
        result["case_status"] = result["status"] = "blocked"
    elif missing or result["parse"]["status"] != "ok":
        result["case_status"] = result["status"] = "incomplete"
    else:
        result["case_status"] = result["status"] = "complete"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--ocr", choices=["auto", "never", "force"], default="never")
    ap.add_argument("--reuse", action="store_true")
    ap.add_argument("--max-terms", type=int, default=200)
    args = ap.parse_args(argv)

    t0 = time.time()
    input_dir, output_dir, work_dir = Path(args.input), Path(args.output), Path(args.work)
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    case_path = find_case(input_dir)
    if case_path is None:
        missing = [missing_item("case.json", "no case.json/yaml under the input directory", True,
                                "provide the original case contract and materials")]
        result = {"case_id": "unknown", **status_payload("blocked", "failed", missing),
                  "error": "no case contract", "uncertainty": ["required case.json is absent"],
                  "sources": [], "change_records": [{"event": "input_blocked", "at": now()}]}
        (output_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"BLOCKED: no case under {input_dir}", file=sys.stderr)
        return 0
    case = load_json(case_path, None)
    if not isinstance(case, dict):
        missing = [missing_item("case.json", "case contract is not a valid JSON object", True,
                                "repair case.json; do not infer fields from filenames")]
        result = {"case_id": "unknown", **status_payload("blocked", "failed", missing),
                  "error": "invalid case contract", "sources": [], "uncertainty": ["case.json could not be parsed"],
                  "change_records": [{"event": "input_blocked", "at": now()}]}
        (output_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0
    task_path = input_dir / "task.md"
    task_text = task_path.read_text(encoding="utf-8", errors="replace") if task_path.is_file() else ""
    # Persist a contract-complete checkpoint before PDF parsing or optional renderers.
    # A parser crash must leave a useful result rather than no deliverable at all.
    early = compose(case, [], [], [], [], {}, task_text, False)
    early["status"] = early["case_status"] = "incomplete"
    early["parse"]["status"] = "partial"
    early["uncertainty"].append("source parsing is in progress; this is an early contract checkpoint")
    for item in early["missing_information"]["items"]:
        item["blocking"] = False
    early.pop("_terminology_lock", None)
    early.pop("_bilingual_build", None)
    early.pop("_terms_build", None)
    safe_write(output_dir / "result.json", early)
    material_paths = find_material(input_dir)
    manifest = _manifest(material_paths)
    case_id = str(case.get("case_id") or case.get("id") or "unknown")
    parse_cache = work_dir / "parse.json"
    cached = load_json(parse_cache, {}) if args.reuse and parse_cache.is_file() else {}
    cache_reused = bool(args.reuse and isinstance(cached, dict) and cached.get("case_id") == case_id
                        and cached.get("material_manifest") == manifest)
    if args.reuse and parse_cache.is_file() and not cache_reused:
        print("WARN: parse cache case_id/material hash mismatch; parsing actual inputs again", file=sys.stderr)
    if cache_reused:
        material = cached.get("material", [])
        plan = cached.get("translation_plan", [])
        terms_skeleton = cached.get("terms", [])
    else:
        material = [ingest(p, args.ocr) for p in material_paths]
        plan = build_plan(material)
        terms_skeleton = term_table.extract_terms(material, max_terms=args.max_terms)
        safe_write(parse_cache, {"case_id": case_id, "case": case, "material_manifest": manifest,
                                 "material": material, "translation_plan": plan, "terms": terms_skeleton})
        safe_write(work_dir / "translation_plan.json", plan)
        safe_write(work_dir / "terms.json", {"schema": "literature-translator/terms/2.0",
                                             "note": "SYNTHETIC-FREE runtime skeleton; Agent must confirm and lock translations",
                                             "terms": terms_skeleton})

    answers_path, values_path = work_dir / "answers.json", work_dir / "contract_values.json"
    answers_in = load_json(answers_path, []) if answers_path.is_file() else []
    contract_values = load_json(values_path, None) if values_path.is_file() else {}
    input_errors = []
    if values_path.is_file() and not isinstance(contract_values, dict):
        input_errors.append("contract_values.json is missing, malformed, or not an object")
        contract_values = {}
    if isinstance(answers_in, dict):
        answers_in = answers_in.get("answers")
    if answers_path.is_file() and not isinstance(answers_in, list):
        input_errors.append("answers.json is malformed, lacks answers, or is not a list")
        answers_in = []
    if answers_in is None:
        answers_in = []
    result = compose(case, material, plan, terms_skeleton, answers_in, contract_values,
                     task_text, args.reuse)
    result["answers"] = merge_answers(answers_in, material)
    result["change_records"] = [{"event": "composed_result", "at": result["generated_at"],
                                 "pass": "second" if args.reuse else "first", "cache_reused": cache_reused}]
    missing = result["missing_information"]["items"]
    for error in input_errors:
        missing.append(missing_item("work/contract_values.json", error, args.reuse, "write valid UTF-8 JSON and rerun --reuse"))
    questions = _questions(case)
    if len(result["answers"]) < len(questions):
        missing.append(missing_item("answers", f"answered {len(result['answers'])}/{len(questions)} questions", args.reuse,
                                    "answer every original question with verbatim evidence"))
    for i, answer in enumerate(result["answers"], 1):
        if not answer.get("answer") or not answer.get("evidence") or any(not e.get("verified") for e in answer.get("evidence", [])):
            missing.append(missing_item(f"answers[{i}]", "answer is empty, has no evidence, or has an unverified quote", args.reuse,
                                        "use a quote actually present in the cited source block"))

    if args.reuse:
        artifact_names, artifact_errors = build_artifacts(
            material, plan, result.pop("_bilingual_build"), result.pop("_terms_build"), case_id, output_dir)
    else:
        # Pass 1 is only a fast checkpoint/index. Optional Office generation is
        # deferred until Agent-supplied translations exist.
        artifact_names, artifact_errors = [], []
        result.pop("_bilingual_build", None)
        result.pop("_terms_build", None)
    for error in artifact_errors:
        missing.append(missing_item("artifacts", error, args.reuse, "repair the DOCX/CSV dependency or spec and rerun"))
    lock = result.pop("_terminology_lock")
    (output_dir / "terminology_lock.json").write_text(json.dumps(lock, ensure_ascii=False, indent=1), encoding="utf-8")
    artifact_names.append("terminology_lock.json")
    result["artifacts"] = {}
    for n in artifact_names:
        key = n.rsplit(".", 1)[0]
        if key in result["artifacts"]:
            key = n.replace(".", "_")
        result["artifacts"][key] = n
    result["runtime_seconds"] = round(time.time() - t0, 2)
    _refresh_case_status(result, args.reuse)
    result["delivery"] = {"status": result["case_status"], "report": "delivery_report.json"}
    (output_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    safe_write(output_dir / "document.json", {"material": material})
    contract = case.get("output_contract") or case.get("output") or {}
    contract_count = len(contract) if isinstance(contract, (dict, list)) else 0
    safe_write(output_dir / "quality.json", {
        "materials": len(material), "sources": len(result["sources"]), "contract_total": contract_count,
        "missing_information_count": len(missing), "paragraph_total": result["plan"].get("total_paragraphs"),
        "paragraph_translated": result["plan"].get("translated_paragraphs"),
        "translation_quality": result["translation_quality"],
    })
    report = audit(result, output_dir, missing, artifact_names)
    result["verification"] = {"schema": "literature-translator/verification/1.0",
                              "summary": report["summary"], "checks": report["checks"]}
    safe_write(output_dir / "result.json", result)
    print(f"wrote {output_dir / 'result.json'} · case_status={result['case_status']} · parse={result['parse']['status']} · "
          f"missing={len(missing)} · paragraphs={result['plan'].get('translated_paragraphs')}/{result['plan'].get('total_paragraphs')} · "
          f"sources={len(result['sources'])} · delivery={report['status']}")
    return 0


def _write_emergency_result(exc: Exception) -> None:
    import traceback
    argv = sys.argv
    candidate = argv[argv.index("--output") + 1] if "--output" in argv and argv.index("--output") + 1 < len(argv) else "/app/output"
    missing = [missing_item("runtime", f"unhandled {type(exc).__name__}: {exc}", True,
                            "inspect the recorded exception and rerun without discarding prior partial artifacts")]
    payload = {"case_id": "unknown", **status_payload("failed", "failed", missing),
               "error": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc()[-4000:],
               "sources": [], "uncertainty": ["unhandled exception; no scientific completeness is claimed"],
               "change_records": [{"event": "unhandled_exception", "at": now()}]}
    try:
        out = Path(candidate)
        out.mkdir(parents=True, exist_ok=True)
        (out / "result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        print("ERROR: could not write emergency result.json", file=sys.stderr)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        print("ERROR: unhandled exception in literature-translator main.py", file=sys.stderr)
        _write_emergency_result(exc)
        raise SystemExit(1)
