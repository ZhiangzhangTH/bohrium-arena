#!/usr/bin/env python3
"""Contract-first nanopublication extractor (two-pass workflow).

Pass 1:  python /skills/weekly-skill/scripts/main.py
         -> discover case.json + task.md + material, ingest the material,
            parse PDF paragraphs (pdfdoc) or structured text, write a
            contract-complete skeleton result.json plus work/parse.json,
            document.json, document.md and quality.json.

Pass 2:  Agent writes work/answers.json + work/contract_values.json, then
         python /skills/weekly-skill/scripts/main.py --reuse
         -> merge agent values, run reproducible quality checks, compose the
            final result.json, build an editable DOCX + Markdown assertion
            checklist, export nanopublications.json and audit delivery.

The kernel never fabricates scientific content: fields the agent did not
supply stay visibly empty and the delivery report marks them missing.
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

MISSING = "<MISSING>"
CASE_KEYS = ("case_id", "id", "caseId", "task_id")
MATERIAL_EXTS = {".pdf", ".json", ".md", ".txt", ".xml", ".csv", ".bib", ".ris"}
SKIP_INPUT_FILES = {"case.json", "case.yaml", "case.yml", "task.md"}

# Strong causal/comparative predicates that make an unqualified claim
# automatically "overbroad" when both condition and qualifier are absent.
STRONG_PREDICATES = {
    "causes", "prevents", "improves", "reduces", "increases", "outperforms",
    "beats", "inhibits", "activates", "eliminates", "is superior to",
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
        if isinstance(payload, (dict, list)):
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            path.write_text(str(payload), encoding="utf-8")
        return True
    except OSError as exc:
        print(f"WARN: cannot write {path}: {exc}", file=sys.stderr)
        return False


def find_case(input_dir: Path) -> Path | None:
    for name in ("case.json", "case.yaml", "case.yml"):
        p = input_dir / name
        if p.is_file():
            return p
    for p in sorted(input_dir.rglob("*.json")):
        data = load_json(p, {})
        if isinstance(data, dict) and any(k in data for k in CASE_KEYS):
            return p
    return None


def find_material(input_dir: Path) -> list[Path]:
    out: list[Path] = []
    for p in sorted(input_dir.rglob("*")):
        if not p.is_file() or p.name.lower() in SKIP_INPUT_FILES:
            continue
        if p.suffix.lower() in MATERIAL_EXTS:
            out.append(p)
    return out


def ingest(path: Path, ocr_mode: str = "never") -> dict:
    ext = path.suffix.lower()
    rec = {"path": str(path), "name": path.name, "kind": ext.lstrip("."),
           "sha256": sha256(path)}
    if ext == ".pdf":
        rec["kind"] = "pdf"
        try:
            from pdfdoc import pipeline  # noqa: F401
            doc = pipeline.parse(str(path), ocr_mode=ocr_mode, max_pages=None)
            rec["blocks"] = doc.get("blocks", [])
            rec["metadata"] = doc.get("metadata", {})
            rec["quality"] = doc.get("quality", {})
            rec["uncertainties"] = doc.get("uncertainties", [])
            rec["parsed"] = True
            rec["parser"] = "pdfdoc"
        except Exception as exc:  # noqa: BLE001
            try:
                import pymupdf
                d = pymupdf.open(str(path))
                text = "\n".join(page.get_text() for page in d)
                rec["blocks"] = []
                rec["paragraphs"] = [s for s in re.split(r"\n\s*\n", text) if s.strip()]
                rec["parsed"] = True
                rec["parser"] = "pymupdf-fallback"
                rec["fallback"] = str(exc)
                rec["pages"] = d.page_count
                d.close()
            except Exception as exc2:  # noqa: BLE001
                rec["parsed"] = False
                rec["error"] = f"{type(exc).__name__}: {exc} | {type(exc2).__name__}: {exc2}"
    elif ext == ".json":
        try:
            rec["data"] = json.loads(path.read_text(encoding="utf-8"))
            rec["parsed"] = True
        except Exception as exc:  # noqa: BLE001
            rec["parsed"] = False
            rec["error"] = str(exc)
    else:
        text = path.read_text(encoding="utf-8", errors="replace")
        rec["paragraphs"] = [s.strip() for s in re.split(r"\n\s*\n", text) if s.strip()]
        rec["parsed"] = True
    return rec


def paragraphs_from_material(material: list[dict]) -> list[dict]:
    paragraphs: list[dict] = []
    for m in material:
        if not m.get("parsed"):
            continue
        if m.get("kind") == "pdf" and m.get("blocks"):
            for b in m["blocks"]:
                text = (b.get("text") or "").strip()
                if not text:
                    continue
                paragraphs.append({
                    "source_id": b.get("id"),
                    "material": m["name"],
                    "page": b.get("page"),
                    "bbox": b.get("bbox"),
                    "section": b.get("section"),
                    "type": b.get("type"),
                    "role": b.get("role"),
                    "text": text,
                })
        elif m.get("kind") == "json" and m.get("data"):
            data = m["data"]
            if isinstance(data, list):
                for i, item in enumerate(data):
                    if isinstance(item, dict) and item.get("text"):
                        paragraphs.append({"source_id": f"{m['name']}#{i + 1}",
                                           "material": m["name"], "text": str(item["text"])})
            elif isinstance(data, dict):
                paragraphs.append({"source_id": m["name"], "material": m["name"],
                                   "text": json.dumps(data, ensure_ascii=False)})
        elif m.get("paragraphs"):
            for i, para in enumerate(m["paragraphs"]):
                paragraphs.append({"source_id": f"{m['name']}#p{i + 1}",
                                   "material": m["name"], "text": para})
    return paragraphs


def auto_provenance(material: list[dict]) -> dict:
    prov = {"title": "", "authors": [], "year": "", "version": "", "source_type": "",
            "doi": "", "url": "", "identifier": "", "input_path": ""}
    for m in material:
        if m.get("kind") == "pdf":
            meta = m.get("metadata") or {}
            pdf_meta = meta.get("pdf_metadata") or {}
            prov["source_type"] = "pdf"
            prov["input_path"] = m.get("path", "")
            prov["identifier"] = "sha256:" + str(m.get("sha256", ""))[:16]
            prov["title"] = meta.get("title") or pdf_meta.get("title") or ""
            prov["authors"] = [a.get("name", "") for a in (meta.get("authors") or []) if a.get("name")]
            prov["version"] = pdf_meta.get("version") or ""
            if not prov["year"]:
                # arXiv-style year from filename/identifier when present
                name = m.get("name", "")
                ym = re.search(r"(19|20)\d{2}", name)
                if ym:
                    prov["year"] = ym.group(0)
            break
    return prov


def merge_provenance(auto: dict, agent: dict | None) -> dict:
    merged = dict(auto)
    if isinstance(agent, dict):
        for key, value in agent.items():
            if value not in (None, "", [], {}):
                merged[key] = value
    return merged


def _norm(text: object) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", str(text or "").lower()).strip()


def _pred_key(text: object) -> str:
    """Normalize a predicate to the relation-vocab key form (spaces -> underscores)."""
    return re.sub(r"\s+", "_", str(text or "").strip().lower())


def auto_quality_checks(assertions: list, bindings: list, relation_vocab: dict | None = None) -> list[dict]:
    checks: list[dict] = []
    assertions = assertions if isinstance(assertions, list) else []
    bindings = bindings if isinstance(bindings, list) else []
    raw_allowed = set((relation_vocab or {}).get("relations", {}).keys()) if isinstance(relation_vocab, dict) else set()
    allowed = {_pred_key(k) for k in raw_allowed}

    bound_ids: dict[str, list] = {}
    for b in bindings:
        if not isinstance(b, dict):
            continue
        aid = str(b.get("assertion_id") or b.get("assertion") or "").strip()
        bound_ids.setdefault(aid, []).append(b)

    for i, a in enumerate(assertions):
        if not isinstance(a, dict):
            continue
        aid = str(a.get("id") or a.get("assertion_id") or f"a{i + 1}").strip()
        subject = _norm(a.get("subject"))
        obj = _norm(a.get("object"))
        predicate_raw = str(a.get("predicate") or "").strip()
        predicate = _norm(a.get("predicate"))
        condition = _norm(a.get("condition"))
        qualifier = _norm(a.get("qualifier"))
        evidences = bound_ids.get(aid, [])
        quotes = [_norm(b.get("quote")) for b in evidences if isinstance(b, dict)]
        combined_quote = " ".join(quotes)

        # 1) overbroad: strong predicate with no condition and no qualifier
        if predicate and predicate.lower() in STRONG_PREDICATES and not condition and not qualifier:
            checks.append({
                "id": f"qc-{aid}-overbroad", "assertion_id": aid,
                "check_type": "overbroad", "severity": "warn", "verdict": "fail",
                "basis": "STRONG_PREDICATES contains the predicate AND condition is empty AND qualifier is empty; "
                         "the claim is unqualified and therefore broader than the original evidence allows",
                "detail": f"predicate={predicate!r} without condition/qualifier",
                "suggestion": "add the population/experimental condition and the numeric or scope qualifier from the source",
            })

        # 2) insufficient_evidence: no binding at all
        if not evidences:
            checks.append({
                "id": f"qc-{aid}-insufficient_evidence", "assertion_id": aid,
                "check_type": "insufficient_evidence", "severity": "error", "verdict": "fail",
                "basis": "no evidence_bindings entry references this assertion_id",
                "detail": "assertion has no minimal evidence fragment",
                "suggestion": "add an evidence_bindings entry pointing to the smallest supporting quote",
            })
        else:
            # direct evidence is preferred; pure inference over a tiny quote is weak
            direct = [b for b in evidences if (b.get("evidence_type") or b.get("type") or "direct") == "direct"]
            if not direct and combined_quote and len(combined_quote) < 15:
                checks.append({
                    "id": f"qc-{aid}-insufficient_evidence", "assertion_id": aid,
                    "check_type": "insufficient_evidence", "severity": "warn", "verdict": "fail",
                    "basis": "no direct-evidence binding AND the only inferred quote is shorter than 15 characters",
                    "detail": "inferred evidence too short to independently verify",
                    "suggestion": "quote the smallest source span that actually states the claim, or mark it clearly as inference",
                })

        # 3) subject_confusion: subject not recoverable inside the supporting quote
        if subject and combined_quote and subject not in combined_quote and subject not in GENERIC_SUBJECTS:
            checks.append({
                "id": f"qc-{aid}-subject_confusion", "assertion_id": aid,
                "check_type": "subject_confusion", "severity": "warn", "verdict": "fail",
                "basis": "normalized subject string is absent from the normalized supporting quotes",
                "detail": f"subject={subject!r} not found in evidence quote",
                "suggestion": "align the subject wording with the source or widen the quote to include the subject",
            })

        # 4) missing_source: no source id on the assertion or no position in any binding
        if not evidences or any(not (b.get("source_id") or b.get("evidence_id") or b.get("position")) for b in evidences):
            checks.append({
                "id": f"qc-{aid}-missing_source", "assertion_id": aid,
                "check_type": "missing_source", "severity": "error", "verdict": "fail",
                "basis": "at least one evidence binding lacks source_id/evidence_id or position",
                "detail": "evidence fragment cannot be traced back to an original position",
                "suggestion": "record source_id (pN-bM), page, bbox and char range for every binding",
            })

        # 5) relation_type_error: predicate not in the controlled vocabulary
        if predicate_raw and allowed and _pred_key(predicate_raw) not in allowed:
            checks.append({
                "id": f"qc-{aid}-relation_type_error", "assertion_id": aid,
                "check_type": "relation_type_error", "severity": "warn", "verdict": "fail",
                "basis": "predicate is not present in assets/relation-vocab.json",
                "detail": f"predicate={predicate_raw!r} outside the controlled relation vocabulary",
                "suggestion": "map the predicate to the closest controlled relation term and keep the raw wording in text",
            })

        # 6) subject/object conflation
        if subject and obj and subject == obj:
            checks.append({
                "id": f"qc-{aid}-subject_confusion", "assertion_id": aid,
                "check_type": "subject_confusion", "severity": "error", "verdict": "fail",
                "basis": "normalized subject equals normalized object; the triple has no direction",
                "detail": f"subject==object=={subject!r}",
                "suggestion": "separate the two entities or record the relation as a self-loop explicitly",
            })

    return checks


def compose(case: dict, material: list[dict], answers: dict, contract_values: dict,
            task_text: str, reuse: bool, relation_vocab: dict | None) -> tuple[dict, list[str]]:
    contract = case.get("output_contract") or case.get("output") or {}
    if isinstance(contract, list):
        contract = {k: "" for k in contract}
    if not isinstance(contract, dict):
        contract = {}

    values = {k: (contract_values.get(k) if isinstance(contract_values, dict) else MISSING)
              for k in contract}
    if not reuse:
        for key in contract:
            values[key] = MISSING

    # Auto-provenance is always available from the material; agent can override per key.
    auto_prov = auto_provenance(material)
    agent_prov = values.get("provenance") if isinstance(values.get("provenance"), dict) else None
    merged_prov = merge_provenance(auto_prov, agent_prov)
    if "provenance" in contract:
        values["provenance"] = merged_prov

    # Normalize assertion/binding inputs so downstream helpers never crash.
    assertions = values.get("assertions") if isinstance(values.get("assertions"), list) else []
    bindings = values.get("evidence_bindings") if isinstance(values.get("evidence_bindings"), list) else []
    if "assertions" in contract and not isinstance(values["assertions"], list):
        values["assertions"] = MISSING
        assertions = []
    if "evidence_bindings" in contract and not isinstance(values["evidence_bindings"], list):
        values["evidence_bindings"] = MISSING
        bindings = []

    # Reproducible programmatic checks run on top of whatever the agent supplied.
    auto_checks = auto_quality_checks(assertions, bindings, relation_vocab)
    agent_checks = values.get("quality_checks") if isinstance(values.get("quality_checks"), list) else []
    merged_checks = auto_checks + [c for c in agent_checks if isinstance(c, dict)]
    if "quality_checks" in contract:
        values["quality_checks"] = merged_checks

    # Machine-readable export is derived from the actual triple/binding/provenance data.
    if "machine_readable_export" in contract:
        agent_export = values.get("machine_readable_export")
        export = export_nanopub.build_export(
            str(case.get("case_id") or case.get("id") or "unknown"),
            assertions, bindings, merged_prov, merged_checks)
        if isinstance(agent_export, dict) and agent_export:
            export = {**export, **agent_export}
        values["machine_readable_export"] = export

    main_result = {
        "assertions": assertions if "assertions" in contract else values.get("assertions"),
        "evidence_bindings": bindings if "evidence_bindings" in contract else values.get("evidence_bindings"),
        "provenance": merged_prov,
        "quality_checks": merged_checks,
        "machine_readable_export": values.get("machine_readable_export"),
    }

    sources = paragraphs_from_material(material)
    missing = [k for k in contract if values.get(k) == MISSING]
    status = "partial" if missing else "success"
    result = {
        "case_id": str(case.get("case_id") or case.get("id") or "unknown"),
        "status": status,
        "task": task_text,
        "answers": answers,
        "main_result": main_result,
        "contract_fields": dict(values),
        "sources": sources,
        "uncertainty": [],
        "artifacts": {},
        "change_records": [],
        "generated_at": now(),
    }
    for key, value in values.items():
        result[key] = value
    return result, missing


def render_checklist_md(assertions: list, bindings: list, provenance: dict) -> str:
    by_assertion: dict[str, list] = {}
    for b in bindings:
        if not isinstance(b, dict):
            continue
        aid = str(b.get("assertion_id") or b.get("assertion") or "").strip()
        by_assertion.setdefault(aid, []).append(b)

    out = ["# Nanopublication assertion checklist", "",
           f"- Title: {provenance.get('title') or '(unreported)'}",
           f"- Authors: {', '.join(provenance.get('authors') or []) or '(unreported)'}",
           f"- Year: {provenance.get('year') or '(unreported)'} · "
           f"Version: {provenance.get('version') or '(unreported)'}",
           f"- DOI: {provenance.get('doi') or '(unreported)'} · "
           f"Identifier: {provenance.get('identifier') or '(unreported)'}",
           ""]
    for i, a in enumerate(assertions):
        if not isinstance(a, dict):
            continue
        aid = str(a.get("id") or a.get("assertion_id") or f"a{i + 1}")
        out.append(f"## {aid} · {a.get('subject') or '(subject)'} —{a.get('predicate') or '(predicate)'}→ "
                   f"{a.get('object') or '(object)'}")
        out.append("")
        out.append(f"- Subject: {a.get('subject') or '(missing)'}")
        out.append(f"- Predicate: {a.get('predicate') or '(missing)'}")
        out.append(f"- Object: {a.get('object') or '(missing)'}")
        out.append(f"- Condition: {a.get('condition') or '(none)'}")
        out.append(f"- Qualifier: {a.get('qualifier') or '(none)'}")
        out.append(f"- Direction: {a.get('direction') or 'subject_to_object'} · "
                   f"Negated: {bool(a.get('negated') or a.get('negation'))} · "
                   f"Confidence: {a.get('confidence') or '(unset)'}")
        out.append(f"- Text: {a.get('text') or '(missing)'}")
        for b in by_assertion.get(aid, []):
            pos = b.get("position") or {}
            page = pos.get("page") if isinstance(pos, dict) else ""
            out.append(f"  - Evidence `{b.get('source_id') or b.get('evidence_id') or '(missing)'}` "
                       f"(p.{page if page != '' else '?'}, "
                       f"{b.get('evidence_type') or b.get('type') or 'direct'}): "
                       f"“{(b.get('quote') or '')[:300]}”")
        out.append("")
    return "\n".join(out).strip() + "\n"


def render_document_md(material: list[dict]) -> str:
    out = ["# Parsed material", ""]
    for m in material:
        out.append(f"## {m['name']} (kind={m.get('kind')}, parsed={m.get('parsed')})")
        out.append("")
        if m.get("kind") == "pdf":
            meta = m.get("metadata") or {}
            if meta.get("title"):
                out.append(f"**Title:** {meta['title']}")
            authors = meta.get("authors") or []
            if authors:
                out.append("**Authors:** " + ", ".join(a.get("name", "") for a in authors))
            out.append(f"**SHA-256:** {m.get('sha256')}")
            out.append("")
            for b in m.get("blocks", []):
                text = (b.get("text") or "").strip()
                if not text:
                    continue
                anchor = f"`[{b.get('id')}]`" if b.get("id") else ""
                out.append(f"{text} {anchor}".rstrip())
                out.append("")
        elif m.get("paragraphs"):
            for i, para in enumerate(m["paragraphs"]):
                out.append(f"{para} `[{m['name']}#p{i + 1}]`")
                out.append("")
        else:
            out.append("(no paragraph text extracted)")
            out.append("")
    if not material:
        out.append("(no material found)")
    return "\n".join(out).strip() + "\n"


def build_docx_spec(assertions: list, bindings: list, provenance: dict) -> dict:
    by_assertion: dict[str, list] = {}
    for b in bindings:
        if not isinstance(b, dict):
            continue
        aid = str(b.get("assertion_id") or b.get("assertion") or "").strip()
        by_assertion.setdefault(aid, []).append(b)

    sections: list[dict] = []
    sections.append({
        "heading": "Provenance",
        "paragraphs": [
            f"Title: {provenance.get('title') or '(unreported)'}",
            f"Authors: {', '.join(provenance.get('authors') or []) or '(unreported)'}",
            f"Year: {provenance.get('year') or '(unreported)'} · Version: {provenance.get('version') or '(unreported)'}",
            f"DOI: {provenance.get('doi') or '(unreported)'} · Identifier: {provenance.get('identifier') or '(unreported)'}",
        ],
    })

    evidence_rows = []
    for i, a in enumerate(assertions):
        if not isinstance(a, dict):
            continue
        aid = str(a.get("id") or a.get("assertion_id") or f"a{i + 1}")
        text = " ".join(x for x in [a.get("subject"), a.get("predicate"), a.get("object")] if x)
        sections.append({
            "heading": f"{aid} · {text or '(empty triple)'}",
            "paragraphs": [
                f"Subject: {a.get('subject') or '(missing)'}",
                f"Predicate: {a.get('predicate') or '(missing)'}",
                f"Object: {a.get('object') or '(missing)'}",
                f"Condition: {a.get('condition') or '(none)'}",
                f"Qualifier: {a.get('qualifier') or '(none)'}",
                f"Direction: {a.get('direction') or 'subject_to_object'} · "
                f"Negated: {bool(a.get('negated') or a.get('negation'))} · "
                f"Confidence: {a.get('confidence') or '(unset)'}",
                f"Assertion text: {a.get('text') or '(missing)'}",
            ],
        })
        for b in by_assertion.get(aid, []):
            pos = b.get("position") or {}
            page = pos.get("page") if isinstance(pos, dict) else ""
            evidence_rows.append([
                aid,
                b.get("source_id") or b.get("evidence_id") or "(missing)",
                f"p.{page}" if page != "" else "(no page)",
                b.get("evidence_type") or b.get("type") or "direct",
                (b.get("quote") or "")[:400],
            ])

    if evidence_rows:
        sections.append({
            "heading": "Evidence bindings",
            "table": {
                "headers": ["Assertion", "Source", "Page", "Type", "Quote"],
                "rows": evidence_rows,
            },
        })
    return {
        "title": "Nanopublication assertion checklist",
        "meta": [f"Generated {now()}", "All values are extracted from the input material unless marked unreported."],
        "sections": sections,
    }


def audit(result: dict, output_dir: Path, contract_total: int, missing: list[str],
          artifact_names: list[str]) -> dict:
    checks = [
        {"name": "case_id", "status": "pass" if result.get("case_id") else "fail"},
        {"name": "main_result_object", "status": "pass" if isinstance(result.get("main_result"), dict) else "fail"},
        {"name": "output_contract_filled",
         "status": "pass" if not missing else "fail",
         "detail": f"filled={contract_total - len(missing)}/{contract_total} missing={missing}"},
        {"name": "answers_object",
         "status": "pass" if isinstance(result.get("answers"), (list, dict)) else "warn"},
        {"name": "sources_nonempty", "status": "pass" if result.get("sources") else "warn"},
    ]
    for name in artifact_names:
        checks.append({"name": f"artifact_{name}",
                       "status": "pass" if (output_dir / name).exists() else "warn",
                       "detail": name})
    failed = [c for c in checks if c["status"] == "fail"]
    warnings = [c for c in checks if c["status"] == "warn"]
    report = {
        "schema": "nanopub-extractor/delivery-report/1.0",
        "status": "complete" if not failed else "partial",
        "summary": {"checks": len(checks),
                    "passed": len(checks) - len(failed) - len(warnings),
                    "failed": len(failed), "warnings": len(warnings),
                    "contract_total": contract_total, "contract_missing": missing},
        "checks": checks,
        "limitations": [f"fields left {MISSING!r} were not supplied by the agent"] if missing else [],
    }
    (output_dir / "delivery_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def load_agent_values(work_dir: Path) -> tuple[dict, dict]:
    answers = load_json(work_dir / "answers.json", {})
    contract_values = load_json(work_dir / "contract_values.json", {})
    if not isinstance(answers, (list, dict)):
        answers = {}
    if not isinstance(contract_values, dict):
        contract_values = {}
    return answers, contract_values


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--ocr", choices=["auto", "never", "force"], default="never")
    ap.add_argument("--reuse", action="store_true", help="reuse work/parse.json and merge agent values")
    args = ap.parse_args(argv)

    input_dir = Path(args.input).resolve()
    output_dir = Path(args.output).resolve()
    work_dir = Path(args.work).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    relation_vocab = load_json(SCRIPTS_DIR.parent / "assets" / "relation-vocab.json", {})

    case_path = find_case(input_dir)
    if case_path is None:
        result = {"case_id": "unknown", "status": "failed",
                  "error": "no case.json/yaml under the input directory"}
        safe_write(output_dir / "result.json", result)
        print(f"FAILED: no case under {input_dir}; wrote result.json", file=sys.stderr)
        return 1
    case = load_json(case_path, {})
    if not isinstance(case, dict):
        case = {}
    task_path = input_dir / "task.md"
    task_text = task_path.read_text(encoding="utf-8") if task_path.is_file() else ""

    parse_cache = work_dir / "parse.json"
    if args.reuse and parse_cache.is_file():
        cached = load_json(parse_cache, {})
        material = cached.get("material", []) if isinstance(cached, dict) else []
    else:
        material = [ingest(p, args.ocr) for p in find_material(input_dir)]
        safe_write(parse_cache, {"case_id": case.get("case_id") or case.get("id"),
                                 "case": case, "material": material})

    answers, contract_values = load_agent_values(work_dir)
    try:
        result, missing = compose(case, material, answers, contract_values, task_text,
                                  args.reuse, relation_vocab)
    except Exception as exc:  # noqa: BLE001
        result = {"case_id": str(case.get("case_id") or case.get("id") or "unknown"),
                  "status": "failed", "error": f"{type(exc).__name__}: {exc}",
                  "traceback": traceback.format_exc(limit=3)}
        safe_write(output_dir / "result.json", result)
        print(f"FAILED: compose raised {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    # Uncertainties from material parsing and contract gaps.
    uncertainties: list[str] = []
    for m in material:
        if not m.get("parsed"):
            uncertainties.append(f"{m['name']}: not parsed ({m.get('error', 'unknown')})")
        if m.get("fallback"):
            uncertainties.append(f"{m['name']}: pdfdoc unavailable, used {m.get('parser')}")
        for u in (m.get("uncertainties") or []):
            uncertainties.append(f"{m['name']}: {u}")
    if missing:
        uncertainties.append("output_contract fields missing agent values: " + ", ".join(missing))
    if not material:
        uncertainties.append("no material found under the input directory")
        result["status"] = "failed"
    elif any(not m.get("parsed") for m in material):
        uncertainties.append("one or more materials could not be parsed; see document.json")
        result["status"] = "partial" if result.get("status") == "success" else result["status"]
    result["uncertainty"] = uncertainties

    # Honest change records.
    result["change_records"] = [
        {"at": now(), "event": "parse" if not args.reuse else "parse_reused",
         "detail": "first pass skeleton" if not args.reuse else "second pass composition"},
        {"at": now(), "event": "quality_checks_run",
         "detail": f"{len(result.get('main_result', {}).get('quality_checks', []))} checks total"},
    ]

    safe_write(output_dir / "result.json", result)
    safe_write(output_dir / "document.json", {"material": material})
    (output_dir / "document.md").write_text(render_document_md(material), encoding="utf-8")
    safe_write(output_dir / "quality.json", {
        "materials": len(material),
        "sources": len(result.get("sources", [])),
        "assertions": len(result.get("main_result", {}).get("assertions", [])),
        "evidence_bindings": len(result.get("main_result", {}).get("evidence_bindings", [])),
        "quality_checks": len(result.get("main_result", {}).get("quality_checks", [])),
        "contract_total": len(case.get("output_contract") or case.get("output") or {}),
        "contract_filled": (len(case.get("output_contract") or case.get("output") or {}) - len(missing)),
    })

    artifacts = {"document_json": "document.json", "document_markdown": "document.md",
                 "quality_json": "quality.json"}

    # Editable checklist: DOCX + Markdown from the same spec.
    try:
        import build_docx
        assertions = result.get("main_result", {}).get("assertions", [])
        bindings = result.get("main_result", {}).get("evidence_bindings", [])
        provenance = result.get("main_result", {}).get("provenance", {})
        spec = build_docx_spec(assertions, bindings, provenance)
        (output_dir / "assertion_list.md").write_text(
            render_checklist_md(assertions, bindings, provenance), encoding="utf-8")
        build_docx.build(spec, output_dir / "assertion_list.docx")
        artifacts["assertion_list_md"] = "assertion_list.md"
        artifacts["assertion_list_docx"] = "assertion_list.docx"
    except Exception as exc:  # noqa: BLE001
        uncertainties.append(f"DOCX checklist not built: {type(exc).__name__}: {exc}")

    # Normalized nanopublication export.
    try:
        export_nanopub.main(["--result", str(output_dir / "result.json"),
                             "--out", str(output_dir / "nanopublications.json")])
        artifacts["nanopublications_json"] = "nanopublications.json"
    except Exception as exc:  # noqa: BLE001
        uncertainties.append(f"nanopublications.json not exported: {type(exc).__name__}: {exc}")

    result["uncertainty"] = uncertainties
    result["artifacts"] = artifacts
    safe_write(output_dir / "result.json", result)

    contract_total = len(case.get("output_contract") or case.get("output") or {})
    report = audit(result, output_dir, contract_total, missing, list(artifacts.values()))
    result = load_json(output_dir / "result.json", result)
    result["delivery"] = report
    safe_write(output_dir / "result.json", result)

    print(f"status={result['status']} · contract={contract_total - len(missing)}/{contract_total} · "
          f"assertions={len(result.get('main_result', {}).get('assertions', []))} · "
          f"sources={len(result.get('sources', []))} · delivery={report['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
