#!/usr/bin/env python3
"""Contract-first kernel for the academic-polisher Skill.

Two-pass workflow:
  pass 1:  python scripts/main.py --input /input --output /app/output --work /app/work
           -> discover case.json + task.md + text material (Markdown/TXT/JSON
              fragments; PDFs are out of scope), ingest and sentence-split the
              material, write a contract-complete skeleton result.json and
              work/parse.json (material cache + protected-span scan).
  pass 2:  the Agent polishes sentence by sentence and writes
           work/answers.json + work/contract_values.json, then
           python scripts/main.py --input ... --output ... --work ... --reuse
           -> merge agent values, compose final result.json, build editable
              DOCX + CSV artifacts, and audit the delivery.

The kernel never fabricates scientific content: contract fields the Agent did not
supply stay "<MISSING>" and the delivery report marks them missing.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True

MISSING = "<MISSING>"

# Out-of-scope inputs are reported honestly instead of being silently converted.
PDF_SUFFIXES = {".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls"}

# Modification-type controlled vocabulary (kept in sync with assets/style-guide.json).
EDIT_TYPES = {"grammar", "terminology", "register", "clarity", "other"}

# Sentence-final punctuation; splitting keeps protected tokens intact.
_ABBR = re.compile(
    r"\b(e\.g\.|i\.e\.|et\s+al\.|vs\.|etc\.|cf\.|fig\.|eq\.|approx\.|ref\.|no\.|dr\.|"
    r"ca\.|ibid\.|op\.\s*cit\.|al\.|et\.?\s+al\.?)",
    re.IGNORECASE,
)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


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
            ext = p.suffix.lower()
            if ext in {".md", ".txt", ".json", ".xml", ".csv", ".bib", ".ris", ".tex"}:
                out.append(p)
    return out


def _normalize(text: str) -> str:
    """Mojibake is the most common encoding failure in pasted manuscripts."""
    issues = []
    if "\ufffd" in text:
        issues.append("replacement character (U+FFFD) present; source may be double-decoded")
    for marker in ("锟斤拷", "烫烫烫", "屯屯屯", "�"):
        if marker in text:
            issues.append(f"mojibake marker {marker!r} present; check original encoding (UTF-8/GBK)")
    # Lone surrogate handling is irrelevant for str, but control chars can break JSON.
    ctrl = sum(1 for ch in text if ord(ch) < 32 and ch not in "\n\t\r")
    if ctrl:
        issues.append(f"{ctrl} control characters found")
    return "; ".join(issues)


def split_sentences(text: str) -> list[str]:
    """Pragmatic sentence splitter that keeps decimals and abbreviations whole."""
    text = text.strip()
    if not text:
        return []
    protected = _ABBR.sub(lambda m: m.group(0).replace(".", "\u0000"), text)
    parts = re.split(r"(?<=[.!?。！？])\s+(?=[A-Z0-9\u4e00-\u9fff])", protected)
    out = []
    for part in parts:
        part = part.replace("\u0000", ".").strip()
        if part:
            out.append(part)
    return out


def extract_json_segments(data, prefix: str = "") -> list[tuple[str, str]]:
    """Collect human-readable text segments from a JSON fragment."""
    segments: list[tuple[str, str]] = []

    def label(key):
        return f"{prefix}.{key}" if prefix else str(key)

    if isinstance(data, dict):
        preferred = ("title", "abstract", "body", "text", "content", "paragraphs",
                     "sentences", "sections", "introduction", "methods", "results",
                     "discussion", "conclusion", "summary", "caption", "notes")
        keys = [k for k in preferred if k in data] + [k for k in data if k not in preferred]
        for key in keys:
            value = data[key]
            if isinstance(value, str):
                if value.strip():
                    segments.append((label(key), value))
            elif isinstance(value, (list, tuple)):
                for item in value:
                    if isinstance(item, str) and item.strip():
                        segments.append((label(key), item))
                    elif isinstance(item, (dict, list)):
                        segments.extend(extract_json_segments(item, label(key)))
            elif isinstance(value, (dict, list)):
                segments.extend(extract_json_segments(value, label(key)))
    elif isinstance(data, list):
        for i, item in enumerate(data):
            if isinstance(item, str) and item.strip():
                segments.append((f"{prefix}[{i}]" if prefix else str(i), item))
            elif isinstance(item, (dict, list)):
                segments.extend(extract_json_segments(item, f"{prefix}[{i}]" if prefix else str(i)))
    if not segments:
        segments.append((prefix or "json", json.dumps(data, ensure_ascii=False)))
    return segments


def ingest(path: Path) -> dict:
    ext = path.suffix.lower()
    rec = {"path": str(path), "name": path.name, "kind": ext.lstrip("."), "sha256": sha(path)}
    paragraphs: list[str] = []
    try:
        raw = path.read_text(encoding="utf-8")
        enc_issue = ""
    except UnicodeDecodeError:
        raw = path.read_text(encoding="utf-8", errors="replace")
        enc_issue = "UTF-8 decode failed; read with errors='replace' — verify the original encoding"
    except OSError as exc:
        rec["parsed"] = False
        rec["error"] = str(exc)
        return rec

    if ext == ".json":
        try:
            data = json.loads(raw)
            rec["parsed"] = True
            for label, seg in extract_json_segments(data):
                paragraphs.append(f"[{label}] {seg}")
        except json.JSONDecodeError as exc:
            rec["parsed"] = False
            rec["error"] = f"JSON decode failed: {exc}"
            paragraphs = [raw]
    else:
        rec["parsed"] = True
        paragraphs = [line.strip() for line in raw.split("\n")]
        paragraphs = [p for p in paragraphs if p]

    rec["text"] = "\n".join(paragraphs)
    rec["paragraphs"] = paragraphs
    issues = _normalize(rec["text"])
    if enc_issue:
        issues = (enc_issue + "; " + issues).strip("; ")
    rec["encoding_issues"] = issues

    sentences = []
    for pi, para in enumerate(paragraphs, 1):
        for si, sent in enumerate(split_sentences(para), 1):
            sentences.append({
                "id": f"{path.name}#p{pi}#s{si}",
                "paragraph": pi,
                "sentence": si,
                "text": sent,
            })
    rec["sentences"] = sentences
    rec["protected_spans"] = protected_scan(rec["text"])
    return rec


# Units and quantifier patterns are deliberately conservative; the list only seeds
# the Agent's semantic-conservation checklist, it never rewrites the text.
_UNIT_PATTERN = re.compile(
    r"-?\d+(?:\.\d+)?\s*(?:%|‰|ppm|ppb|ppt|mg|µg|μg|g|kg|mL|ml|L|l|μL|µL|mol|mmol|"
    r"mM|μM|µM|nM|M|°C|℃|K|Pa|kPa|MPa|GPa|bar|atm|Torr|mmHg|s|min|h|hr|d|day|"
    r"Hz|kHz|MHz|GHz|V|mV|A|mA|W|kW|J|kJ|nm|μm|µm|mm|cm|m|km|rad|°|eV|keV|MeV|"
    r"GeV|CFU|OD|a\.u\.|au)\b"
)
_CITATION_PATTERN = re.compile(r"\[(?:[0-9]+[,\-–]?[0-9]*|[A-Za-z][A-Za-z\-]*\s*\d{4}[a-z]?)\]")
_FIGREF_PATTERN = re.compile(
    r"(?:Fig\.?|Figure|Eq\.?|Equation|Table|Tab\.?|Scheme|Chart|Panel)\s*\d+[a-z]?(?:\s*[\(\),])?",
    re.IGNORECASE,
)
_HEDGE_PATTERN = re.compile(
    r"\b(?:may|might|could|can|possibly|likely|unlikely|probably|suggest|suggested|"
    r"indicate|indicated|imply|implied|consistent with|associated with|correlat\w+|"
    r"approximately|approx\.|about|around|roughly|up to|at least|at most|almost|"
    r"nearly|only|solely|primarily|mainly|mostly|partly|potentially|presumably|"
    r"或许|可能|大概|大约|约|左右|以上|以下|至少|至多|几乎|仅|主要|部分|可能地)\b",
    re.IGNORECASE,
)


def protected_scan(text: str) -> dict:
    """Seed checklist for semantic conservation; never an answer by itself."""
    return {
        "numbers_and_units": _dedup(_UNIT_PATTERN.findall(text))[:200],
        "citation_markers": _dedup(_CITATION_PATTERN.findall(text))[:200],
        "figure_table_refs": _dedup(_FIGREF_PATTERN.findall(text))[:200],
        "hedges_and_quantifiers": _dedup(_HEDGE_PATTERN.findall(text))[:200],
    }


def _dedup(items) -> list:
    seen, out = set(), []
    for it in items:
        key = (it or "").strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(it.strip())
    return out


def load_agent_values(work_dir: Path) -> tuple[dict, dict]:
    answers = {}
    contract_values = {}
    a = work_dir / "answers.json"
    c = work_dir / "contract_values.json"
    if a.is_file():
        try:
            answers = json.loads(a.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            answers = {"__error__": f"answers.json is not valid JSON: {exc}"}
    if c.is_file():
        try:
            contract_values = json.loads(c.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            contract_values = {"__error__": f"contract_values.json is not valid JSON: {exc}"}
    return answers, contract_values


def norm_key(key: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", str(key).lower())


def find_contract_value(contract_values: dict, patterns: tuple[str, ...]) -> object:
    """Locate a contract value by normalized key pattern (polished text, log, …)."""
    for key, value in contract_values.items():
        k = norm_key(key)
        if any(p in k for p in patterns):
            return value
    return None


def compose(case: dict, material: list[dict], answers: dict, contract_values: dict,
            task_text: str, reuse: bool) -> tuple[dict, list[str]]:
    contract = case.get("output_contract") or {}
    if isinstance(contract, list):
        contract = {k: "" for k in contract}
    elif not isinstance(contract, dict):
        contract = {}

    main_result: dict = {}
    for key in contract:
        value = contract_values.get(key, MISSING)
        if isinstance(value, dict) and "value" in value:
            value = value["value"]
        main_result[key] = value
        if not reuse:
            main_result[key] = MISSING

    sources = []
    for m in material:
        for s in m.get("sentences", []):
            sources.append({"source_id": s["id"], "kind": "text", "material": m["name"],
                            "paragraph": s.get("paragraph"), "sentence": s.get("sentence"),
                            "quote": s["text"][:300]})
        if not m.get("sentences"):
            for i, para in enumerate(m.get("paragraphs", []), 1):
                sources.append({"source_id": f"{m['name']}#p{i}", "kind": "text",
                                "material": m["name"], "quote": para[:300]})

    status = "partial" if any(v == MISSING for v in main_result.values()) else "success"
    missing = [k for k, v in main_result.items() if v == MISSING]

    uncertainty = list(case.get("uncertainty") or case.get("uncertainties") or [])
    if not isinstance(uncertainty, list):
        uncertainty = [str(uncertainty)]
    for m in material:
        if m.get("encoding_issues"):
            uncertainty.append(f"{m['name']}: {m['encoding_issues']}")
        if m.get("parsed") is False:
            uncertainty.append(f"{m['name']}: {m.get('error')}")

    result = {
        "case_id": case.get("case_id") or case.get("id") or "unknown",
        "status": status,
        "task": task_text,
        "answers": answers,
        "main_result": main_result,
        "contract_fields": main_result,
        "sources": sources,
        "uncertainty": uncertainty,
        "uncertainties": uncertainty,
        "change_records": [],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    # Echo every original contract key at the top level too (contract compatibility).
    for key, value in main_result.items():
        if key not in result:
            result[key] = value
    return result, missing


def build_polished_sections(text: str) -> list[dict]:
    """Minimal Markdown → DOCX section spec (headings + paragraphs only)."""
    sections: list[dict] = []
    current: dict | None = None
    for raw_line in text.split("\n"):
        line = raw_line.rstrip()
        if not line.strip():
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", line)
        if m:
            current = {"heading": m.group(2).strip(), "paragraphs": []}
            sections.append(current)
        else:
            if current is None:
                current = {"heading": "", "paragraphs": []}
                sections.append(current)
            current["paragraphs"].append(line.strip())
    if not sections:
        sections = [{"heading": "", "paragraphs": [t.strip() for t in text.split("\n") if t.strip()]}]
    return sections


def build_artifacts(out_dir: Path, result: dict, contract_values: dict,
                    case: dict) -> dict:
    """Write editable polished.md/CSV/DOCX artifacts; no local rendering."""
    artifacts: dict = {}
    import build_docx  # noqa: E402  (same scripts directory)

    polished = find_contract_value(contract_values, ("polish", "润色", "rewrit", "revised", "改写后", "修改后"))
    revision = find_contract_value(contract_values, ("revision", "修改", "log", "对照", "说明", "change"))

    if isinstance(polished, str) and polished.strip():
        (out_dir / "polished.md").write_text(polished, encoding="utf-8")
        artifacts["polished_markdown"] = "polished.md"
        spec = {
            "title": case.get("title") or "Polished manuscript",
            "meta": [f"case_id: {result.get('case_id')}", "Editable polished text (DOCX)"],
            "sections": build_polished_sections(polished),
        }
        try:
            build_docx.build(spec, out_dir / "polished.docx")
            artifacts["polished_docx"] = "polished.docx"
        except Exception as exc:  # noqa: BLE001
            result.setdefault("uncertainties", []).append(f"polished.docx build failed: {exc}")

    if isinstance(revision, list) and revision:
        rows = []
        for i, item in enumerate(revision, 1):
            if not isinstance(item, dict):
                item = {"note": str(item)}
            rows.append([
                str(item.get("source_id") or item.get("sentence_id") or i),
                str(item.get("before") or ""),
                str(item.get("after") or ""),
                str(item.get("type") or "other"),
                str(item.get("reason") or ""),
            ])
        try:
            with open(out_dir / "revision_log.csv", "w", newline="", encoding="utf-8-sig") as fh:
                writer = csv.writer(fh)
                writer.writerow(["source_id", "before", "after", "type", "reason"])
                writer.writerows(rows)
            artifacts["revision_log_csv"] = "revision_log.csv"
        except OSError as exc:
            result.setdefault("uncertainties", []).append(f"revision_log.csv write failed: {exc}")
        spec = {
            "title": "Revision log",
            "meta": [f"case_id: {result.get('case_id')}", "before / after / type / reason"],
            "sections": [{
                "heading": "",
                "table": {"headers": ["source_id", "before", "after", "type", "reason"], "rows": rows},
            }],
        }
        try:
            build_docx.build(spec, out_dir / "revision_log.docx")
            artifacts["revision_log_docx"] = "revision_log.docx"
        except Exception as exc:  # noqa: BLE001
            result.setdefault("uncertainties", []).append(f"revision_log.docx build failed: {exc}")

    return artifacts


def audit(result: dict, output_dir: Path, contract_total: int, missing: list[str],
          artifact_names: list[str]) -> dict:
    checks = []
    checks.append({"name": "case_id", "status": "pass" if result.get("case_id") else "fail"})
    checks.append({"name": "main_result_object", "status": "pass" if isinstance(result.get("main_result"), dict) else "fail"})
    filled = contract_total - len(missing)
    checks.append({"name": "output_contract_filled",
                   "status": "pass" if not missing else "fail",
                   "detail": f"filled={filled}/{contract_total} missing={missing}"})
    answers = result.get("answers")
    checks.append({"name": "answers_object", "status": "pass" if isinstance(answers, (list, dict)) else "warn"})
    checks.append({"name": "sources_nonempty", "status": "pass" if result.get("sources") else "warn"})
    for name in artifact_names:
        checks.append({"name": f"artifact_{name}",
                       "status": "pass" if (output_dir / name).exists() else "warn",
                       "detail": name})
    failed = [c for c in checks if c["status"] == "fail"]
    warnings = [c for c in checks if c["status"] == "warn"]
    report = {
        "schema": "academic-polisher/delivery-report/1.0",
        "status": "complete" if not failed else "partial",
        "summary": {"checks": len(checks), "passed": len(checks) - len(failed) - len(warnings),
                    "failed": len(failed), "warnings": len(warnings),
                    "contract_total": contract_total, "contract_missing": missing},
        "checks": checks,
        "limitations": ["fields left <MISSING> were not supplied by the agent"] if missing else [],
    }
    (output_dir / "delivery_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--reuse", action="store_true", help="merge agent values into the skeleton")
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
    case = json.loads(case_path.read_text(encoding="utf-8"))
    task_path = input_dir / "task.md"
    task_text = task_path.read_text(encoding="utf-8") if task_path.is_file() else ""

    parse_cache = work_dir / "parse.json"
    if args.reuse and parse_cache.is_file():
        cached = json.loads(parse_cache.read_text(encoding="utf-8"))
        material = cached.get("material", [])
    else:
        material = [ingest(p) for p in find_material(input_dir)]
        pdfs = [p for p in input_dir.rglob("*") if p.is_file() and p.suffix.lower() in PDF_SUFFIXES]
        note = []
        if pdfs:
            note.append(f"{len(pdfs)} binary/PDF/Office inputs found but out of scope for this text-only skill: "
                        + ", ".join(sorted({p.name for p in pdfs})))
        (work_dir / "parse.json").write_text(
            json.dumps({"case_id": case.get("case_id"), "case": case,
                        "material": material, "notes": note},
                       ensure_ascii=False, indent=2), encoding="utf-8")

    answers, contract_values = load_agent_values(work_dir)
    result, missing = compose(case, material, answers, contract_values, task_text, args.reuse)

    result["change_records"] = [{
        "at": result["generated_at"],
        "pass": "reuse" if args.reuse else "first-pass",
        "note": "synthetic/local kernel composition — not a formal case answer",
    }]

    artifacts = {}
    if args.reuse:
        artifacts = build_artifacts(output_dir, result, contract_values, case)
    if artifacts:
        result["artifacts"] = artifacts
    result.setdefault("artifacts", {})
    # Honest preview status: no LibreOffice available in the local authoring env.
    result["preview_status"] = ("not-rendered-locally (no LibreOffice); "
                                "runtime office-renderer is expected to produce the PDF/PNG preview")

    (output_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "document.json").write_text(
        json.dumps({"material": material}, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "quality.json").write_text(json.dumps({
        "materials": len(material), "sentences": sum(len(m.get("sentences", [])) for m in material),
        "sources": len(result["sources"]),
        "contract_total": len(case.get("output_contract") or {}),
        "contract_filled": len(case.get("output_contract") or {}) - len(missing),
        "edit_types_known": sorted(EDIT_TYPES),
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    contract_total = len(case.get("output_contract") or {})
    report = audit(result, output_dir, contract_total, missing, list(artifacts.values()))

    print(f"wrote {output_dir / 'result.json'} · status={result['status']} · "
          f"contract={contract_total - len(missing)}/{contract_total} · "
          f"sources={len(result['sources'])} · delivery={report['status']} · "
          f"artifacts={len(artifacts)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
