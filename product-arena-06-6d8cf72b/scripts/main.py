#!/usr/bin/env python3
"""Contract-first workflow for paper structured notes.

Two-pass workflow:
  pass 1:  python scripts/main.py --input /input --output /app/output --work /app/work
           -> discover case.json + task.md + material PDF, parse the PDF with
              pdfdoc (sections/blocks/tables/equations/references + page anchors),
              write work/parse/* and a contract-complete skeleton result.json.
  pass 2:  agent writes work/answers.json and work/contract_values.json, then
           python scripts/main.py --input ... --output ... --work ... --reuse
           -> merge agent-supplied notes, verify every backlink quote against the
              parsed text, build structured_notes.docx/.md, and audit delivery.

The kernel never fabricates scientific content: contract fields the agent did not
supply stay visible as "<MISSING>" and the delivery report marks them missing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
import traceback
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True  # keep the skill directory free of __pycache__ (sandbox rejects non-text files)
sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_docx  # noqa: E402
import verify  # noqa: E402
from pdfdoc import parse as parse_pdf, render_markdown  # noqa: E402

MISSING = "<MISSING>"
CANONICAL_NOTES = ("section_aligned_notes", "paper_card", "knowledge_points", "source_backlinks")
CASE_KEYS = ("case_id", "id", "caseId", "task_id")
PDF_KEYS = ("pdf", "pdf_path", "file", "path", "input", "material", "materials", "document")
PAPER_CARD_FIELDS = ("research_question", "data", "method", "conditions", "main_findings", "limitations")


def load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return default


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = s.replace("\u00ad", "-").replace("\ufb01", "fi").replace("\ufb02", "fl")
    s = re.sub(r"-\s+", "", s)  # undo end-of-line hyphenation
    return re.sub(r"\s+", " ", s).strip().lower()


def short(s: str, limit: int = 140) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


# ---------------------------------------------------------------- discovery

def find_case(input_dir: Path) -> Path | None:
    for name in ("case.json", "input/case.json", "task.json"):
        p = input_dir / name
        if p.is_file():
            return p
    for p in sorted(input_dir.rglob("*.json")):
        data = load_json(p, {})
        if isinstance(data, dict) and any(k in data for k in CASE_KEYS):
            return p
    return None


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
    case_path = find_case(input_dir)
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


# ---------------------------------------------------------------- evidence

def locate(quote: str, blocks: list[dict], tables: list[dict]) -> dict | None:
    q = norm(quote)
    if not q:
        return None
    for b in blocks:
        if q in norm(b.get("text", "")):
            return {
                "source_id": b.get("id"),
                "page": b.get("page"),
                "bbox": b.get("bbox"),
                "kind": b.get("type") or "body",
                "section": b.get("section", ""),
            }
    for t in tables:
        hay = "\n".join(str(t.get(k, "")) for k in ("markdown", "caption", "html"))
        hay += "\n" + " ".join(str(c.get("text", "")) for c in t.get("cells", []))
        if q in norm(hay):
            return {
                "source_id": t.get("id"),
                "page": t.get("page"),
                "bbox": t.get("bbox"),
                "kind": "table",
                "section": "",
            }
    return None


def verify_evidence_list(evidence, blocks, tables) -> list[dict]:
    out = []
    if not isinstance(evidence, list):
        return out
    for e in evidence:
        if not isinstance(e, dict):
            continue
        loc = locate(str(e.get("quote", "")), blocks, tables)
        item = dict(e)
        if loc:
            item.update(loc)
        item["verified"] = bool(loc)
        if not loc and not item.get("note"):
            item["note"] = "quote not found verbatim in the parsed text"
        out.append(item)
    return out


def verify_answer_evidence(answers_in, blocks, tables) -> tuple[list, int]:
    answers, unresolved = [], 0
    for a in answers_in:
        if not isinstance(a, dict):
            continue
        evidence = verify_evidence_list(a.get("evidence", []), blocks, tables)
        unresolved += sum(1 for e in evidence if not e.get("verified"))
        answers.append({
            "question": a.get("question", ""),
            "answer": a.get("answer", ""),
            "evidence": evidence,
            "uncertainty": a.get("uncertainty", ""),
        })
    return answers, unresolved


def build_backlinks(section_notes, knowledge_points, paper_card, answers, blocks, tables) -> list[dict]:
    out: list[dict] = []

    def scan(evidence, note_ref, note_kind):
        for e in verify_evidence_list(evidence, blocks, tables):
            out.append({
                "note_ref": note_ref,
                "note_kind": note_kind,
                "source_id": e.get("source_id"),
                "quote": e.get("quote", ""),
                "page": e.get("page"),
                "bbox": e.get("bbox"),
                "kind": e.get("kind") or "unresolved",
                "verified": bool(e.get("verified")),
                "note": e.get("note", ""),
            })

    for s in section_notes if isinstance(section_notes, list) else []:
        if isinstance(s, dict):
            scan(s.get("evidence", []), s.get("id", ""), "section_note")
    for kp in knowledge_points if isinstance(knowledge_points, list) else []:
        if isinstance(kp, dict):
            scan(kp.get("evidence", []), kp.get("id", ""), "knowledge_point")
    if isinstance(paper_card, dict):
        evidence = paper_card.get("evidence", {})
        if isinstance(evidence, dict):
            for field, items in evidence.items():
                scan(items, f"paper_card.{field}", "paper_card")
        elif isinstance(evidence, list):
            scan(evidence, "paper_card", "paper_card")
    for i, a in enumerate(answers if isinstance(answers, list) else [], 1):
        scan(a.get("evidence", []), f"answer_{i}", "answer")
    return out


def dedupe_backlinks(items: list[dict]) -> list[dict]:
    seen, out = set(), []
    for bl in items:
        key = (bl.get("note_ref"), norm(bl.get("quote", "")))
        if key in seen:
            continue
        seen.add(key)
        out.append(bl)
    return out


# ---------------------------------------------------------------- composition

def empty_value(descriptor):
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


def missing_value(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def abstract_text(doc: dict) -> str:
    chunks = []
    for b in doc.get("blocks", []):
        if b.get("role") == "abstract" or (
            str(b.get("section", "")).lower() == "abstract" and not str(b.get("role", "")).startswith("heading")
        ):
            chunks.append(b.get("text", ""))
    return "\n".join(x for x in chunks if x).strip()


def automatic_contract_value(key: str, descriptor, main: dict, result: dict):
    """Conservative parse-field mapping; note semantics remain for the Agent."""
    k = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", (key or "").lower())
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
    # Note fields that merely contain the word "section" are Agent-written, not
    # the raw section list: leave them for contract_values.json.
    if "section" in k and ("note" in k or "align" in k or "笔记" in k):
        return None
    if "section" in k or "heading" in k or "outline" in k or "章节" in k:
        return main["sections"]
    if "runninghead" in k or "页眉" in k or "页脚" in k:
        return main["running_heads"]
    if "quality" in k or "质量" in k:
        return result["quality"]
    if "uncertaint" in k:
        return result["uncertainties"]
    if "answer" in k or "回答" in k:
        return result["answers"]
    if "block" in k or "page" in k or "版面" in k:
        return main["blocks"]
    if "fulltext" in k or "plaintext" in k or k in ("text", "content", "正文"):
        return "\n\n".join(b.get("text", "") for b in main["blocks"])
    if k in ("document", "mainresult", "parseddocument", "解析结果"):
        return main
    return None


def classify_note(value):
    if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
        keys0 = set(value[0])
        if {"note_ref", "source_id"} & keys0 and "quote" in keys0:
            return "source_backlinks"
        if {"purpose", "method", "result", "conclusion"} & keys0:
            return "section_aligned_notes"
        if "term" in keys0 and "statement" in keys0:
            return "knowledge_points"
    if isinstance(value, dict) and any(k in value for k in ("research_question", "main_findings", "limitations")):
        return "paper_card"
    return None


def main_result_from_doc(doc: dict, md_text: str) -> dict:
    return {
        "title": doc.get("metadata", {}).get("title", ""),
        "authors": [a.get("name", "") for a in doc.get("metadata", {}).get("authors", [])],
        "abstract": abstract_text(doc),
        "sections": doc.get("sections", []),
        "tables": doc.get("tables", []),
        "logical_tables": doc.get("logical_tables", []),
        "equations": doc.get("equations", []),
        "references": doc.get("references", []),
        "figures": doc.get("figures", []),
        "running_heads": doc.get("running_heads", []),
        "blocks": doc.get("blocks", []),
        "markdown": md_text,
    }


def sources_from_doc(doc: dict) -> list[dict]:
    sources = [
        {
            "id": b.get("id"),
            "page": b.get("page"),
            "bbox": b.get("bbox"),
            "kind": b.get("type"),
            "section": b.get("section", ""),
            "text": (b.get("text", "") or "")[:400],
        }
        for b in doc.get("blocks", [])
    ] + [
        {
            "id": t.get("id"),
            "page": t.get("page"),
            "bbox": t.get("bbox"),
            "kind": "table",
            "section": "",
            "text": t.get("caption", ""),
        }
        for t in doc.get("tables", [])
    ]
    return sources


def compose(case: dict, doc: dict, md_text: str, answers_in: list, contract_values: dict,
            task_text: str, reuse: bool) -> tuple[dict, list[str]]:
    contract = case.get("output_contract") or case.get("output") or {}
    if isinstance(contract, list):
        contract = {k: "" for k in contract}
    if not isinstance(contract, dict):
        contract = {}

    blocks = doc.get("blocks", [])
    tables = doc.get("tables", [])
    main_result = main_result_from_doc(doc, md_text)
    sources = sources_from_doc(doc)
    uncertainties = list(doc.get("uncertainties", []))

    answers, unresolved = verify_answer_evidence(answers_in, blocks, tables)
    if unresolved:
        uncertainties.append(f"{unresolved} answer quotes could not be located verbatim; see answers[].evidence[].verified")

    result = {
        "case_id": str(case.get("case_id") or case.get("id") or "unknown"),
        "status": doc.get("status", "success"),
        "task": task_text,
        "input": {
            "path": doc.get("input", {}).get("path", ""),
            "sha256": doc.get("input", {}).get("sha256", ""),
            "pages": doc.get("input", {}).get("pages", 0),
            "parsed_pages": doc.get("input", {}).get("parsed_pages", 0),
        },
        "answers": answers,
        "main_result": main_result,
        "quality": doc.get("quality", {}),
        "sources": sources,
        "uncertainties": uncertainties,
        "artifacts": {},
        "change_records": [{"event": "composed_notes", "at": now(), "reuse": reuse}],
        "runtime_seconds": doc.get("runtime_seconds"),
    }

    supplied = contract_values if isinstance(contract_values, dict) else {}
    protected = {"case_id", "status", "task", "input", "answers", "main_result", "quality",
                 "sources", "uncertainties", "artifacts", "change_records", "runtime_seconds"}
    contract_fields: dict = {}
    contract_provenance: dict = {}
    missing_keys: list[str] = []

    for key, descriptor in contract.items():
        if key in supplied:
            raw = supplied[key]
            if isinstance(raw, dict) and "value" in raw:
                value = raw.get("value")
                if "evidence" in raw:
                    contract_provenance[key] = verify_evidence_list(raw.get("evidence", []), blocks, tables)
            else:
                value = raw
        else:
            value = automatic_contract_value(key, descriptor, main_result, result)
        if missing_value(value):
            value = MISSING
            missing_keys.append(key)
        contract_fields[key] = value
        if key not in protected:
            result[key] = value
    result["contract_fields"] = contract_fields
    if contract_provenance:
        result["contract_provenance"] = contract_provenance

    # Lift the four canonical note objects into main_result regardless of the
    # case's exact key names, so downstream tools and the DOCX/MD builders have a
    # stable place to read them.
    for ck in CANONICAL_NOTES:
        if ck in supplied:
            raw = supplied[ck]
            val = raw.get("value") if isinstance(raw, dict) and "value" in raw else raw
            if not missing_value(val):
                main_result[ck] = val
        elif ck in contract_fields and not missing_value(contract_fields[ck]) and contract_fields[ck] != MISSING:
            main_result[ck] = contract_fields[ck]
    for key, val in contract_fields.items():
        if key in CANONICAL_NOTES or val == MISSING or missing_value(val):
            continue
        cls = classify_note(val)
        if cls and cls not in main_result:
            main_result[cls] = val

    section_notes = main_result.get("section_aligned_notes") or []
    knowledge_points = main_result.get("knowledge_points") or []
    paper_card = main_result.get("paper_card") or {}
    if not isinstance(section_notes, list):
        section_notes = []
    if not isinstance(knowledge_points, list):
        knowledge_points = []
    if not isinstance(paper_card, dict):
        paper_card = {}

    backlinks = build_backlinks(section_notes, knowledge_points, paper_card, answers, blocks, tables)
    explicit = None
    if "source_backlinks" in contract_fields and contract_fields["source_backlinks"] != MISSING:
        explicit = contract_fields["source_backlinks"]
    if isinstance(explicit, list):
        for e in explicit:
            if not isinstance(e, dict):
                continue
            loc = locate(str(e.get("quote", "")), blocks, tables)
            item = dict(e)
            if loc:
                item.update(loc)
            item["verified"] = bool(loc)
            if not loc and not item.get("note"):
                item["note"] = "quote not found verbatim in the parsed text"
            backlinks.append(item)
    backlinks = dedupe_backlinks(backlinks)
    main_result["source_backlinks"] = backlinks
    result["source_backlinks"] = backlinks
    # source_backlinks are derived from inline evidence. They are "filled" only
    # when at least one backlink could be produced; otherwise the field stays
    # visible as missing (e.g. during the first pass, before the Agent writes
    # any notes).
    if "source_backlinks" in contract_fields:
        if backlinks:
            contract_fields["source_backlinks"] = backlinks
            if "source_backlinks" in missing_keys:
                missing_keys.remove("source_backlinks")
        else:
            contract_fields["source_backlinks"] = MISSING
            if "source_backlinks" not in missing_keys:
                missing_keys.append("source_backlinks")

    if doc.get("status") == "failed":
        result["status"] = "failed"
    elif missing_keys:
        result["status"] = "partial"
        uncertainties.append("output_contract fields still need task-specific values: " + ", ".join(missing_keys))
    else:
        result["status"] = "success"
    return result, missing_keys


# ---------------------------------------------------------------- deliverables

def build_note_spec(result: dict) -> dict:
    main = result.get("main_result", {})
    title = main.get("title") or "Structured Notes"
    meta = [f"case_id: {result.get('case_id')}", "status: " + str(result.get("status"))]
    if main.get("authors"):
        meta.append("Authors: " + ", ".join(main.get("authors") or []))
    sections = []

    card = main.get("paper_card") or {}
    if isinstance(card, dict) and card:
        headers = ["字段", "内容", "证据来源"]
        rows = []
        evidence = card.get("evidence", {})
        for field in PAPER_CARD_FIELDS:
            if not card.get(field):
                continue
            evs = evidence.get(field, []) if isinstance(evidence, dict) else []
            src = "; ".join(f"{e.get('source_id')} {short(e.get('quote'), 60)}" for e in evs if isinstance(e, dict))
            rows.append([field, str(card[field]), src or "—"])
        sections.append({"heading": "论文卡片 Paper Card", "paragraphs": [], "table": {"headers": headers, "rows": rows}})

    for s in main.get("section_aligned_notes") or []:
        if not isinstance(s, dict):
            continue
        paras = []
        for label, k in (("目的", "purpose"), ("方法", "method"), ("结果", "result"), ("结论", "conclusion")):
            if s.get(k):
                paras.append(f"{label}：{s[k]}")
        evs = s.get("evidence") or []
        if evs:
            paras.append("证据：" + "; ".join(f"{e.get('source_id')}「{short(e.get('quote'), 70)}」" for e in evs if isinstance(e, dict)))
        sections.append({"heading": str(s.get("section") or s.get("id") or ""), "paragraphs": paras})

    kps = main.get("knowledge_points") or []
    if kps:
        rows = []
        for kp in kps:
            if not isinstance(kp, dict):
                continue
            evs = kp.get("evidence") or []
            src = "; ".join(str(e.get("source_id")) for e in evs if isinstance(e, dict))
            rows.append([kp.get("term", ""), kp.get("type", ""), "; ".join(kp.get("aliases") or []),
                         kp.get("statement", ""), src or "—"])
        sections.append({"heading": "知识点 Knowledge Points", "paragraphs": [],
                         "table": {"headers": ["术语", "类型", "别名", "陈述", "证据"], "rows": rows}})

    return {"title": title, "meta": meta, "sections": sections}


def build_note_markdown(result: dict) -> str:
    main = result.get("main_result", {})
    lines = [
        f"# {main.get('title') or 'Structured Notes'}",
        "",
        f"case_id: {result.get('case_id')} · status: {result.get('status')}",
    ]
    if main.get("authors"):
        lines.append("Authors: " + ", ".join(main.get("authors") or []))
    lines.append("")

    card = main.get("paper_card") or {}
    if isinstance(card, dict) and card:
        lines.append("## 论文卡片 Paper Card")
        lines.append("")
        evidence = card.get("evidence", {})
        for field in PAPER_CARD_FIELDS:
            if not card.get(field):
                continue
            lines.append(f"- **{field}**：{card[field]}")
            evs = evidence.get(field, []) if isinstance(evidence, dict) else []
            for e in evs:
                if isinstance(e, dict):
                    lines.append(f"  - 证据 `{e.get('source_id')}`：{e.get('quote', '')}")
        lines.append("")

    lines.append("## 章节对齐笔记 Section-aligned Notes")
    lines.append("")
    for s in main.get("section_aligned_notes") or []:
        if not isinstance(s, dict):
            continue
        lines.append(f"### {s.get('section') or s.get('id')}")
        lines.append("")
        for label, k in (("目的", "purpose"), ("方法", "method"), ("结果", "result"), ("结论", "conclusion")):
            if s.get(k):
                lines.append(f"- **{label}**：{s[k]}")
        for e in s.get("evidence") or []:
            if isinstance(e, dict):
                lines.append(f"  - 证据 `{e.get('source_id')}`：{e.get('quote', '')}")
        lines.append("")

    lines.append("## 知识点 Knowledge Points")
    lines.append("")
    for kp in main.get("knowledge_points") or []:
        if not isinstance(kp, dict):
            continue
        lines.append(f"- **{kp.get('term', '')}**（{kp.get('type', '')}；别名：{'; '.join(kp.get('aliases') or [])}）")
        if kp.get("statement"):
            lines.append(f"  - 陈述：{kp['statement']}")
        for e in kp.get("evidence") or []:
            if isinstance(e, dict):
                lines.append(f"  - 证据 `{e.get('source_id')}`：{e.get('quote', '')}")
    lines.append("")

    lines.append("## 来源回链 Source Backlinks")
    lines.append("")
    for bl in main.get("source_backlinks") or []:
        if not isinstance(bl, dict):
            continue
        lines.append(f"- `{bl.get('note_ref')}` → `{bl.get('source_id')}` p.{bl.get('page')} "
                     f"[{bl.get('kind')}] verified={bl.get('verified')}：{bl.get('quote', '')}")
    lines.append("")

    if result.get("uncertainties"):
        lines.append("## 不确定性")
        lines.append("")
        for u in result["uncertainties"]:
            lines.append(f"- {u}")
    return "\n".join(lines).strip() + "\n"


def find_renderer() -> str | None:
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if exe:
        return exe
    for p in (
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/usr/bin/soffice",
        "/usr/bin/libreoffice",
        "/opt/libreoffice/program/soffice",
    ):
        if Path(p).is_file():
            return p
    return None


def render_preview(docx_path: Path, output_dir: Path) -> dict:
    preview_dir = output_dir / "preview"
    preview_dir.mkdir(parents=True, exist_ok=True)
    exe = find_renderer()
    if not exe:
        report = {"status": "unavailable", "reason": "no LibreOffice/Word renderer on PATH; DOCX/Markdown remain the editable artifacts"}
        (preview_dir / "render_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report
    try:
        # Do not capture stdio: the confined runtime forbids piped child output.
        subprocess.run([exe, "--headless", "--convert-to", "pdf", "--outdir", str(preview_dir), str(docx_path)],
                       timeout=180, check=True)
    except Exception as exc:  # noqa: BLE001
        report = {"status": "failed", "reason": f"{type(exc).__name__}: {exc}", "renderer": exe}
        (preview_dir / "render_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report
    pdf_path = preview_dir / (docx_path.stem + ".pdf")
    if not pdf_path.is_file() or pdf_path.stat().st_size == 0:
        report = {"status": "failed", "reason": "converter produced no PDF", "renderer": exe}
        (preview_dir / "render_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report
    pngs: list[str] = []
    try:
        import pymupdf
        d = pymupdf.open(str(pdf_path))
        for i in range(min(d.page_count, 8)):
            pix = d[i].get_pixmap(dpi=110)
            p = preview_dir / f"page-{i + 1}.png"
            pix.save(str(p))
            pngs.append(p.name)
        d.close()
    except Exception:  # noqa: BLE001
        pngs = []
    report = {"status": "success", "renderer": exe, "pdf": "preview/" + pdf_path.name, "pngs": pngs}
    (preview_dir / "render_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


# ---------------------------------------------------------------- main

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--ocr", choices=["auto", "never", "force"], default="auto")
    ap.add_argument("--reuse", action="store_true", help="reuse work/parse when the PDF hash matches")
    ap.add_argument("--notes", default=None, help="path to contract_values.json (default: WORK/contract_values.json)")
    ap.add_argument("--answers", default=None, help="path to answers.json (default: WORK/answers.json)")
    args = ap.parse_args(argv)

    t0 = time.time()
    input_dir = Path(args.input).resolve()
    output_dir = Path(args.output).resolve()
    work_dir = Path(args.work).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    case, pdf, case_path, notes = discover(input_dir)
    case_id = next((str(case[k]) for k in CASE_KEYS if case.get(k)), "") or (pdf.stem if pdf else "unknown")
    task_path = input_dir / "task.md"
    task_text = task_path.read_text(encoding="utf-8-sig") if task_path.is_file() else str(case.get("task") or case.get("instruction") or "")

    def write_failed(reason: str, error: str = ""):
        payload = {
            "case_id": case_id,
            "status": "failed",
            "task": task_text,
            "error": error or reason,
            "answers": [],
            "main_result": {"section_aligned_notes": [], "paper_card": {}, "knowledge_points": [], "source_backlinks": []},
            "sources": [],
            "quality": {},
            "uncertainties": [reason],
            "artifacts": {},
            "change_records": [{"event": "failed", "at": now()}],
            "delivery": {"status": "failed"},
        }
        (output_dir / "result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"FAILED: {reason}; wrote {output_dir / 'result.json'}")
        return 0

    if pdf is None or not pdf.is_file():
        return write_failed(f"no PDF found under {input_dir}", "no_pdf")

    parse_dir = work_dir / "parse"
    parse_dir.mkdir(parents=True, exist_ok=True)
    doc_path = parse_dir / "document.json"
    pdf_hash = sha256(pdf)
    reused = False
    if args.reuse and doc_path.is_file():
        old = load_json(doc_path, {})
        reused = isinstance(old, dict) and old.get("input", {}).get("sha256") == pdf_hash
        if not reused:
            notes.append("reuse requested but the PDF hash differs; parsed again")

    if not reused:
        try:
            doc = parse_pdf(str(pdf), ocr_mode=args.ocr)
        except PermissionError as exc:
            return write_failed("PDF is encrypted/password protected; no text extracted", str(exc))
        except Exception as exc:  # noqa: BLE001
            return write_failed(f"PDF unreadable: {type(exc).__name__}: {exc}", f"{type(exc).__name__}: {exc}")
        (doc_path).write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        md_text = render_markdown(doc)
        (parse_dir / "document.md").write_text(md_text, encoding="utf-8")
        (parse_dir / "quality.json").write_text(json.dumps(doc.get("quality", {}), ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        doc = load_json(doc_path, {})
        md_file = parse_dir / "document.md"
        md_text = md_file.read_text(encoding="utf-8") if md_file.is_file() else render_markdown(doc)

    verification_rc = None
    try:
        verification_rc = verify.main(["--pdf", str(pdf), "--document", str(doc_path),
                                       "--out", str(parse_dir / "verification.json")])
        if verification_rc:
            notes.append("source re-read requires review; see verification.json")
    except Exception as exc:  # noqa: BLE001
        notes.append(f"verification could not run: {type(exc).__name__}: {exc}")

    answers_path = Path(args.answers) if args.answers else work_dir / "answers.json"
    notes_path = Path(args.notes) if args.notes else work_dir / "contract_values.json"
    answers_in = load_json(answers_path, [])
    if isinstance(answers_in, dict):
        answers_in = answers_in.get("answers", [])
    if not isinstance(answers_in, list):
        answers_in = []
    contract_values = load_json(notes_path, {})
    if not isinstance(contract_values, dict):
        contract_values = {}

    result, missing_keys = compose(case, doc, md_text, answers_in, contract_values, task_text, args.reuse)
    for n in notes:
        if n not in result["uncertainties"]:
            result["uncertainties"].append(n)
    if reused:
        result["change_records"].append({"event": "parse_reused", "at": now(), "pdf_sha256": pdf_hash})
    else:
        result["change_records"].append({"event": "pdf_parsed", "at": now(), "pdf_sha256": pdf_hash})
    if verification_rc is not None:
        result["change_records"].append({"event": "source_verification_finished", "at": now(), "exit_code": verification_rc})

    # Reusable parse artifacts
    for name, key in (("document.json", "document_json"), ("document.md", "document_markdown"),
                      ("quality.json", "quality_json"), ("verification.json", "verification_json")):
        src = parse_dir / name
        if src.is_file():
            shutil.copy2(src, output_dir / name)
            result["artifacts"][key] = name

    # Editable notes: DOCX + Markdown + paper card JSON
    try:
        spec = build_note_spec(result)
        docx_path = output_dir / "structured_notes.docx"
        build_docx.build(spec, docx_path)
        result["artifacts"]["structured_notes_docx"] = "structured_notes.docx"
    except Exception as exc:  # noqa: BLE001
        result["uncertainties"].append(f"DOCX build failed: {type(exc).__name__}: {exc}")
        if result["status"] == "success":
            result["status"] = "partial"
    md_path = output_dir / "structured_notes.md"
    md_path.write_text(build_note_markdown(result), encoding="utf-8")
    result["artifacts"]["structured_notes_markdown"] = "structured_notes.md"
    card = result.get("main_result", {}).get("paper_card") or {}
    (output_dir / "paper_card.json").write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
    result["artifacts"]["paper_card_json"] = "paper_card.json"

    # Real render preview when a renderer exists; otherwise mark honestly.
    render_report = render_preview(output_dir / "structured_notes.docx", output_dir)
    if render_report.get("status") == "success":
        result["artifacts"]["preview"] = "preview/"
        result["change_records"].append({"event": "notes_rendered", "at": now(), "renderer": render_report.get("renderer")})
    else:
        result["uncertainties"].append("real render preview not generated: " + render_report.get("reason", "unknown") +
                                       "; structured_notes.docx/.md remain the editable deliverables")
        result["change_records"].append({"event": "render_unavailable", "at": now(), "status": render_report.get("status")})

    result["runtime_seconds"] = round(time.time() - t0, 2)
    result["entry"] = "scripts/main.py"
    (output_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")

    try:
        import audit_delivery
        audit_cmd = ["--result", str(output_dir / "result.json"), "--output-dir", str(output_dir),
                     "--report", str(output_dir / "delivery_report.json")]
        if case_path and case_path.is_file():
            audit_cmd += ["--case", str(case_path)]
        if task_path.is_file():
            audit_cmd += ["--task", str(task_path)]
        audit_rc = audit_delivery.main(audit_cmd)
        result = load_json(output_dir / "result.json", result)
        result["change_records"].append({"event": "delivery_audited", "at": now(), "exit_code": audit_rc})
        (output_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        result["uncertainties"].append(f"delivery audit failed: {type(exc).__name__}: {exc}")
        result["change_records"].append({"event": "audit_failed", "at": now(), "error": str(exc)})
        (output_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"{result.get('status')} · {output_dir / 'result.json'} · "
          f"contract={len(case.get('output_contract') or {}) - len(missing_keys)}/{len(case.get('output_contract') or {})} · "
          f"sources={len(result.get('sources', []))} · backlinks={len(result.get('main_result', {}).get('source_backlinks', []))} · "
          f"runtime={result.get('runtime_seconds')}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
