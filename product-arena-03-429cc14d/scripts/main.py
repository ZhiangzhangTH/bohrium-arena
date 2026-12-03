#!/usr/bin/env python3
"""Contract-first citation & reference management workflow (product-arena-03).

Two-pass workflow:
  pass 1:  python scripts/main.py --input /input --output /app/output --work /app/work
           -> discover case.json + task.md + material, ingest the manuscript and the
              reference library, run bibparse.py + cite_extract.py, and write a
              contract-complete skeleton result.json plus material caches.
  pass 2:  Agent reads /app/work/references_normalized.json and citation_sites.json,
           does citation placement / dedup / renumbering / formatting / consistency
           checks, writes work/answers.json + work/contract_values.json, then:
           python scripts/main.py --input ... --output ... --work ... --reuse
           -> merge agent values, build editable DOCX/BIB/CSV artifacts, audit.

The kernel never fabricates citation content: fields the Agent did not supply stay
<MISSING> and the delivery report marks them missing.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bibparse  # noqa: E402
import build_docx  # noqa: E402
import cite_extract  # noqa: E402

MISSING = "<MISSING>"
LIBRARY_SUFFIXES = {".bib", ".bibtex", ".ris", ".endnote"}
MANUSCRIPT_SUFFIXES = {".md", ".markdown", ".txt", ".text"}
SKIP_NAMES = {"case.json", "case.yaml", "case.yml", "task.md", "result.json",
              "delivery_report.json", "answers.json", "contract_values.json"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return default


def find_case(input_dir: Path) -> Path | None:
    for name in ("case.json", "case.yaml", "case.yml"):
        p = input_dir / name
        if p.is_file():
            return p
    return None


def json_is_library(data) -> bool:
    if isinstance(data, list):
        return any(isinstance(x, dict) and _looks_like_ref(x) for x in data[:5])
    if isinstance(data, dict):
        for key in ("entries", "references", "records", "items", "bibliography"):
            if isinstance(data.get(key), list):
                return True
        return _looks_like_ref(data)
    return False


def _looks_like_ref(raw: dict) -> bool:
    keys = {str(k).lower() for k in raw}
    return bool({"title", "doi", "journal", "booktitle", "authors", "author", "year", "pages", "volume"} & keys)


def find_material(input_dir: Path) -> tuple[list[Path], list[Path]]:
    """Split material into (library_files, manuscript_files)."""
    libraries, manuscripts = [], []
    for p in sorted(input_dir.rglob("*")):
        if not p.is_file() or p.name.lower() in SKIP_NAMES:
            continue
        suffix = p.suffix.lower()
        if suffix in LIBRARY_SUFFIXES:
            libraries.append(p)
        elif suffix in MANUSCRIPT_SUFFIXES:
            manuscripts.append(p)
        elif suffix == ".json":
            data = load_json(p, None)
            (libraries if json_is_library(data) else manuscripts).append(p)
        # other suffixes (.pdf/.docx/.xml) are left for the Agent to read manually
    return libraries, manuscripts


def material_record(path: Path) -> dict:
    suffix = path.suffix.lower()
    rec = {"path": str(path), "name": path.name, "kind": suffix.lstrip(".") or "file",
           "sha256": sha(path)}
    if suffix in MANUSCRIPT_SUFFIXES:
        rec["text"] = path.read_text(encoding="utf-8-sig", errors="replace")
    elif suffix == ".json":
        data = load_json(path, None)
        rec["data"] = data
        if isinstance(data, str):
            rec["text"] = data
    elif suffix in LIBRARY_SUFFIXES:
        rec["text"] = path.read_text(encoding="utf-8-sig", errors="replace")
    return rec


def discover_library_and_manuscript(input_dir: Path, work_dir: Path) -> dict:
    libraries, manuscripts = find_material(input_dir)
    library_records = [material_record(p) for p in libraries]
    manuscript_records = [material_record(p) for p in manuscripts]

    refs_out = work_dir / "references_normalized.json"
    bib_ok = False
    if libraries:
        rc = bibparse.main(["--input"] + [str(p) for p in libraries] + ["--out", str(refs_out)])
        bib_ok = rc == 0
    else:
        refs_out.write_text(json.dumps({"entries": [], "warnings": ["no reference library found"],
                                        "count": 0, "dedup_hints": []},
                                       ensure_ascii=False, indent=2), encoding="utf-8")

    cites_out = work_dir / "citation_sites.json"
    cite_ok = False
    if manuscripts:
        rc = cite_extract.main(["--input"] + [str(p) for p in manuscripts] + ["--out", str(cites_out)])
        cite_ok = rc == 0
    else:
        cites_out.write_text(json.dumps({"style": "unknown", "paragraphs": [], "sentences": [],
                                         "markers": [], "counts": {"paragraphs": 0, "sentences": 0, "markers": 0}},
                                        ensure_ascii=False, indent=2), encoding="utf-8")

    return {"libraries": library_records, "manuscripts": manuscript_records,
            "references_normalized": str(refs_out), "citation_sites": str(cites_out),
            "bib_ok": bib_ok, "cite_ok": cite_ok}


def compose(case: dict, material: dict, answers: dict, contract_values: dict,
            task_text: str, reuse: bool) -> tuple[dict, list[str]]:
    contract = case.get("output_contract") or {}
    if isinstance(contract, list):
        contract = {k: "" for k in contract}
    values: dict[str, object] = {}
    for key in contract:
        raw = contract_values.get(key, MISSING)
        if isinstance(raw, dict) and "value" in raw:
            values[key] = raw["value"]
        else:
            values[key] = raw
        if not reuse:
            values[key] = MISSING

    missing = [k for k, v in values.items() if v == MISSING or v is None or v == ""]
    status = "success" if not missing else "partial"

    references = load_json(Path(material["references_normalized"]), {})
    cites = load_json(Path(material["citation_sites"]), {})
    sources = build_sources(material, references, cites)

    result = {
        "case_id": str(case.get("case_id") or case.get("id") or "unknown"),
        "status": status,
        "task": task_text,
        "answers": answers,
        "main_result": dict(values),
        "contract_fields": dict(values),
        "sources": sources,
        "uncertainty": ["skeleton pass: contract fields pending Agent values"]
                       if not reuse else [],
        "uncertainties": [],
        "artifacts": {},
        "change_records": [],
        "generated_at": now(),
    }
    for key, value in values.items():
        result[key] = value
    return result, missing


def build_sources(material: dict, references: dict, cites: dict) -> list[dict]:
    sources = []
    for rec in material.get("libraries", []):
        sources.append({"source_id": f"library:{rec['name']}", "kind": "reference_library",
                        "material": rec["name"], "sha256": rec["sha256"]})
    for rec in material.get("manuscripts", []):
        sources.append({"source_id": f"manuscript:{rec['name']}", "kind": "manuscript",
                        "material": rec["name"], "sha256": rec["sha256"],
                        "quote": (rec.get("text") or "")[:300]})
    for entry in references.get("entries", []):
        sources.append({"source_id": entry.get("id", ""), "kind": "reference_entry",
                        "title": entry.get("title", ""), "doi": entry.get("doi", ""),
                        "year": entry.get("year", "")})
    for m in cites.get("markers", []):
        sources.append({"source_id": m.get("id", ""), "kind": "citation_marker",
                        "sentence": m.get("sentence", ""), "refs": m.get("refs", [])})
    return sources


# ---- artifact rendering -----------------------------------------------------

def key_hint(key: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", key.lower())


def as_text(value) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for k in ("markdown", "text", "content", "正文"):
            if isinstance(value.get(k), str):
                return value[k]
    return None


def render_manuscript(value, out_dir: Path) -> list[str]:
    """Return created file names. Accepts Markdown str/dict or build_docx spec."""
    artifacts = []
    md_text = as_text(value)
    if md_text is not None:
        md_path = out_dir / "corrected_manuscript.md"
        md_path.write_text(md_text, encoding="utf-8")
        docx_path = out_dir / "corrected_manuscript.docx"
        build_docx.build_markdown(md_text, docx_path)
        artifacts += [md_path.name, docx_path.name]
        return artifacts
    spec = value if isinstance(value, dict) else {"sections": [{"paragraphs": [str(value)]}]}
    spec_path = out_dir / "manuscript_spec.json"
    spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    docx_path = out_dir / "corrected_manuscript.docx"
    build_docx.build(spec, docx_path)
    return [spec_path.name, docx_path.name]


def entries_to_bibtex(entries: list[dict]) -> str:
    lines = []
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            continue
        key = e.get("input_key") or e.get("id") or f"ref{i + 1}"
        key = re.sub(r"[^A-Za-z0-9_.:/-]", "", str(key)) or f"ref{i + 1}"
        etype = str(e.get("entry_type") or "misc")
        bibtype = {"conference": "inproceedings", "thesis": "phdthesis",
                   "report": "techreport", "web": "misc"}.get(etype, etype)
        authors = e.get("authors") or []
        author_str = " and ".join(p.get("full", "") for p in authors if isinstance(p, dict))
        lines.append(f"@{bibtype}{{{key},")
        if author_str:
            lines.append(f"  author = {{{author_str}}},")
        if e.get("title"):
            lines.append(f"  title = {{{e['title']}}},")
        if e.get("journal"):
            lines.append(f"  journal = {{{e['journal']}}},")
        if e.get("year"):
            lines.append(f"  year = {{{e['year']}}},")
        if e.get("volume"):
            lines.append(f"  volume = {{{e['volume']}}},")
        if e.get("issue"):
            lines.append(f"  number = {{{e['issue']}}},")
        if e.get("pages"):
            lines.append(f"  pages = {{{e['pages']}}},")
        if e.get("doi"):
            lines.append(f"  doi = {{{e['doi']}}},")
        if e.get("url"):
            lines.append(f"  url = {{{e['url']}}},")
        lines.append("}")
        lines.append("")
    return "\n".join(lines)


def bibliography_entries(value) -> list[dict]:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        for k in ("entries", "references", "items", "bibliography"):
            if isinstance(value.get(k), list):
                return value[k]
    return []


def render_bibliography(value, out_dir: Path) -> list[str]:
    artifacts = []
    entries = bibliography_entries(value)
    if entries:
        bib_path = out_dir / "bibliography.bib"
        bib_path.write_text(entries_to_bibtex(entries), encoding="utf-8")
        artifacts.append(bib_path.name)
    # DOCX: one formatted entry per paragraph (fall back to JSON dump if unstructured)
    spec = {"title": "参考文献", "sections": [{"heading": "参考文献", "paragraphs": []}]}
    if entries:
        texts = []
        for e in entries:
            if isinstance(e, str):
                texts.append(e)
            elif isinstance(e, dict):
                txt = e.get("formatted") or e.get("text") or e.get("full_text")
                if not txt:
                    authors = "; ".join(p.get("full", "") for p in (e.get("authors") or []) if isinstance(p, dict))
                    parts = [authors, e.get("title"), e.get("journal"), e.get("year"),
                             f"{e.get('volume') or ''}({e.get('issue') or ''})", e.get("pages"),
                             e.get("doi")]
                    txt = ". ".join(str(p) for p in parts if p)
                texts.append(txt)
        spec["sections"][0]["paragraphs"] = [f"[{i + 1}] {t}" for i, t in enumerate(texts) if t]
    else:
        spec["sections"][0]["paragraphs"] = [json.dumps(value, ensure_ascii=False, indent=1)]
    docx_path = out_dir / "bibliography.docx"
    build_docx.build(spec, docx_path)
    artifacts.append(docx_path.name)
    return artifacts


def csv_rows(table: dict) -> tuple[list[str], list[list]]:
    headers = table.get("headers") or table.get("columns") or []
    rows = table.get("rows") or []
    return [str(h) for h in headers], [[str(c) for c in row] for row in rows]


def write_csv(name: str, headers: list[str], rows: list[list], out_dir: Path) -> str:
    path = out_dir / name
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        if headers:
            writer.writerow(headers)
        writer.writerows(rows)
    return path.name


def render_dedup(value, out_dir: Path) -> list[str]:
    artifacts = []
    records = value if isinstance(value, list) else []
    if not records:
        return artifacts
    headers = ["kept_id", "merged_ids", "basis", "reason", "note"]
    rows = []
    for r in records:
        if isinstance(r, dict):
            rows.append([r.get("kept_id") or r.get("kept") or "",
                         _join(r.get("merged_ids") or r.get("merged") or r.get("duplicates")),
                         r.get("basis") or r.get("criterion") or "",
                         r.get("reason") or r.get("explanation") or "",
                         r.get("note") or ""])
    artifacts.append(write_csv("dedup_records.csv", headers, rows, out_dir))
    return artifacts


def _join(value) -> str:
    if isinstance(value, list):
        return "; ".join(str(x) for x in value)
    return str(value or "")


def render_consistency(value, out_dir: Path) -> list[str]:
    artifacts = []
    spec = {"title": "正文—参考文献一致性报告", "sections": []}
    if isinstance(value, dict):
        if value.get("verdict") or value.get("summary"):
            spec["sections"].append({"heading": "总体结论",
                                     "paragraphs": [str(value.get("verdict") or value.get("summary"))]})
        for k in ("sections", "checks", "findings"):
            if isinstance(value.get(k), list):
                for item in value[k]:
                    if not isinstance(item, dict):
                        continue
                    spec["sections"].append({
                        "heading": item.get("heading") or item.get("title") or item.get("check") or k,
                        "paragraphs": item.get("paragraphs") or item.get("details") or [item.get("text", "")],
                        "table": item.get("table")})
        for t in value.get("tables") or []:
            if isinstance(t, dict) and (t.get("headers") or t.get("rows")):
                spec["sections"].append({"heading": t.get("heading") or "表格", "table": t})
    if not spec["sections"]:
        spec["sections"] = [{"heading": "一致性报告",
                             "paragraphs": [json.dumps(value, ensure_ascii=False, indent=1)]}]
    docx_path = out_dir / "consistency_report.docx"
    build_docx.build(spec, docx_path)
    artifacts.append(docx_path.name)

    # CSV export for machine checking: first table -> consistency_report.csv,
    # extra heterogeneous tables -> numbered CSVs (the DOCX keeps all tables).
    if isinstance(value, dict):
        tables = value.get("tables") or []
        if isinstance(tables, list):
            for idx, t in enumerate(tables, 1):
                if isinstance(t, dict) and (t.get("headers") or t.get("rows")):
                    h, rows = csv_rows(t)
                    if not rows:
                        continue
                    name = "consistency_report.csv" if idx == 1 else f"consistency_report_table{idx}.csv"
                    artifacts.append(write_csv(name, h, rows, out_dir))
    return artifacts


def render_artifacts(values: dict, out_dir: Path) -> tuple[dict, list[str]]:
    artifacts, notes = {}, []
    for key, value in values.items():
        hint = key_hint(key)
        try:
            if any(x in hint for x in ("manuscript", "corrected", "稿件", "correctedmanuscript")):
                artifacts.setdefault("corrected_manuscript", render_manuscript(value, out_dir))
            elif any(x in hint for x in ("bibliograph", "reference", "参考文献", "文献表", "references")):
                artifacts.setdefault("bibliography", render_bibliography(value, out_dir))
            elif any(x in hint for x in ("dedup", "去重", "归并", "deduprecord", "deduprecords")):
                artifacts.setdefault("dedup_records", render_dedup(value, out_dir))
            elif any(x in hint for x in ("consistenc", "一致性", "核验", "verification", "consistencyreport")):
                artifacts.setdefault("consistency_report", render_consistency(value, out_dir))
        except Exception as exc:  # noqa: BLE001
            notes.append(f"artifact render failed for '{key}': {type(exc).__name__}: {exc}")
    return artifacts, notes


def render_previews(output_dir: Path) -> dict:
    """Best-effort real DOCX -> PDF rendering; never fails the run.

    The platform runtime is expected to provide an office-renderer; this helper uses
    LibreOffice on PATH when available and honestly reports when it is not.
    """
    report = {"status": "skipped", "reason": "no LibreOffice (soffice/libreoffice) on PATH; "
                                             "runtime office-renderer handles DOCX->PDF preview",
              "pdfs": []}
    binary = shutil.which("soffice") or shutil.which("libreoffice")
    if not binary:
        (output_dir / "preview" / "render_report.json").parent.mkdir(parents=True, exist_ok=True)
        (output_dir / "preview" / "render_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report
    preview_dir = output_dir / "preview"
    preview_dir.mkdir(parents=True, exist_ok=True)
    pdfs = []
    try:
        docx_files = sorted(output_dir.glob("*.docx"))
        for docx in docx_files:
            cmd = [binary, "--headless", "--convert-to", "pdf", "--outdir", str(preview_dir), str(docx)]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            pdf = preview_dir / (docx.stem + ".pdf")
            if pdf.is_file() and pdf.stat().st_size > 0:
                pdfs.append(pdf.name)
    except Exception as exc:  # noqa: BLE001
        report = {"status": "failed", "reason": f"{type(exc).__name__}: {exc}", "pdfs": pdfs}
    else:
        report = {"status": "success" if pdfs else "failed",
                  "reason": "" if pdfs else "no PDF was produced",
                  "pdfs": pdfs}
    (preview_dir / "render_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def audit(result: dict, output_dir: Path, contract_total: int, missing: list[str]) -> dict:
    checks = []
    checks.append({"name": "case_id", "status": "pass" if result.get("case_id") else "fail"})
    checks.append({"name": "main_result_object", "status": "pass" if isinstance(result.get("main_result"), dict) else "fail"})
    filled = contract_total - len(missing)
    checks.append({"name": "output_contract_filled",
                   "status": "pass" if not missing else "fail",
                   "detail": f"filled={filled}/{contract_total} missing={missing}"})
    checks.append({"name": "answers_object", "status": "pass" if isinstance(result.get("answers"), (list, dict)) else "warn"})
    checks.append({"name": "sources_nonempty", "status": "pass" if result.get("sources") else "warn"})
    checks.append({"name": "change_records_present", "status": "pass" if result.get("change_records") else "warn"})
    for name in ("corrected_manuscript.docx", "bibliography.docx", "consistency_report.docx"):
        checks.append({"name": f"artifact_{name}",
                       "status": "pass" if (output_dir / name).exists() else "warn",
                       "detail": name})
    failed = [c for c in checks if c["status"] == "fail"]
    warnings = [c for c in checks if c["status"] == "warn"]
    report = {
        "schema": "citation-manager/delivery-report/1.0",
        "status": "complete" if not failed else "partial",
        "summary": {"checks": len(checks), "passed": len(checks) - len(failed) - len(warnings),
                    "failed": len(failed), "warnings": len(warnings),
                    "contract_total": contract_total, "contract_missing": missing},
        "checks": checks,
        "limitations": ([f"fields left {MISSING} were not supplied by the agent"] if missing else []),
    }
    (output_dir / "delivery_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--reuse", action="store_true")
    args = ap.parse_args(argv)

    input_dir = Path(args.input)
    output_dir = Path(args.output)
    work_dir = Path(args.work)
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    case_path = find_case(input_dir)
    if case_path is None:
        result = {"case_id": "unknown", "status": "failed",
                  "error": "no case.json/yaml under the input directory"}
        (output_dir / "result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"FAILED: no case under {input_dir}", file=sys.stderr)
        return 1

    case = load_json(case_path, {})
    if not isinstance(case, dict):
        case = {}
    task_path = input_dir / "task.md"
    task_text = task_path.read_text(encoding="utf-8") if task_path.is_file() else ""

    parse_cache = work_dir / "parse.json"
    if args.reuse and parse_cache.is_file():
        cached = load_json(parse_cache, {})
        material = cached.get("material", {})
    else:
        material = discover_library_and_manuscript(input_dir, work_dir)
        (work_dir / "parse.json").write_text(
            json.dumps({"case_id": case.get("case_id"), "case": case, "material": material},
                       ensure_ascii=False, indent=2), encoding="utf-8")

    answers = load_json(work_dir / "answers.json", [])
    contract_values = load_json(work_dir / "contract_values.json", {})
    if not isinstance(contract_values, dict):
        contract_values = {}

    result, missing = compose(case, material, answers, contract_values, task_text, args.reuse)

    if args.reuse:
        artifacts, render_notes = render_artifacts(result["contract_fields"], output_dir)
        result["artifacts"] = artifacts
        result["uncertainty"] = [u for u in result["uncertainty"]
                                 if "pending Agent values" not in u]
        for note in render_notes:
            result["uncertainty"].append(note)
        agent_uncertainty = contract_values.get("uncertainty")
        if isinstance(agent_uncertainty, list):
            result["uncertainty"].extend(str(x) for x in agent_uncertainty if x)
        elif isinstance(agent_uncertainty, str) and agent_uncertainty.strip():
            result["uncertainty"].append(agent_uncertainty)
        result["uncertainty"] = list(dict.fromkeys(result["uncertainty"]))
        result["uncertainties"] = list(result["uncertainty"])
        if render_notes:
            result["status"] = "partial"
        try:
            preview_report = render_previews(output_dir)
            if preview_report.get("status") == "success":
                result["artifacts"]["preview"] = "preview/"
                result["artifacts"]["render_report"] = "preview/render_report.json"
            elif preview_report.get("status") == "failed":
                result["uncertainty"].append(
                    f"DOCX->PDF preview failed locally: {preview_report.get('reason')}")
            else:
                result["uncertainty"].append(
                    "DOCX->PDF preview not rendered locally (no LibreOffice); runtime office-renderer expected")
            result["change_records"].append({"at": now(), "pass": "reuse",
                                             "event": "preview_rendered", **preview_report})
        except Exception as exc:  # noqa: BLE001
            result["uncertainty"].append(f"preview rendering raised: {type(exc).__name__}: {exc}")
        result["change_records"].append({
            "at": now(), "pass": "reuse",
            "event": "artifacts_rendered", "artifacts": list(artifacts.keys())})
    else:
        result["change_records"].append({
            "at": now(), "pass": "first-pass",
            "event": "skeleton_written",
            "notes": [f"references_normalized={material.get('references_normalized')}",
                      f"citation_sites={material.get('citation_sites')}"]})

    contract_total = len(case.get("output_contract") or {})
    result["change_records"].append({"at": now(), "pass": "reuse" if args.reuse else "first-pass",
                                     "event": "composed"})
    (output_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    report = audit(result, output_dir, contract_total, missing)
    result["delivery"] = {"status": report["status"], "contract_missing": missing,
                          "failed_checks": [c["name"] for c in report["checks"] if c["status"] == "fail"]}
    (output_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"wrote {output_dir / 'result.json'} · status={result['status']} · "
          f"contract={contract_total - len(missing)}/{contract_total} · "
          f"sources={len(result['sources'])} · delivery={report['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
