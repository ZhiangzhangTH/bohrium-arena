#!/usr/bin/env python3
"""CLI: parse one scientific PDF into evidence-anchored structured output.

    python parse_pdf.py --input paper.pdf --out out/ --case-id case01
    python parse_pdf.py --input scan.pdf --out out/ --ocr force
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.dont_write_bytecode = True  # keep the skill directory free of __pycache__ (sandbox rejects non-text files)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pdfdoc import build_result, parse, render_markdown  # noqa: E402


def failed_payload(case_id: str, contract: dict | None, error: str, reason: str) -> dict:
    import compose_result
    fields = (contract or {}).get("output_contract") or (contract or {}).get("output") or {}
    if not isinstance(fields, dict):
        fields = {}
    payload = {
        "case_id": case_id, "status": "failed", "case_status": "failed",
        "parse": {"status": "failed", "reason": reason}, "error": error, "reason": reason,
        "main_result": {"title": "", "authors": [], "abstract": "", "sections": [], "tables": [],
                        "logical_tables": [], "equations": [], "references": [], "figures": [],
                        "running_heads": [], "blocks": [], "markdown": ""},
        "sources": [], "uncertainties": [error], "uncertainty": [error],
        "missing_information": [{"field": "input_pdf", "reason": error,
                                 "needed": "a readable, unencrypted source PDF",
                                 "action": "correct the input and rerun"}],
        "change_records": [{"event": "parse_failed", "reason": reason}],
        "contract_fields": {},
    }
    for key, descriptor in fields.items():
        value = compose_result.empty_value(descriptor)
        payload["contract_fields"][key] = value
        if key not in payload:
            payload[key] = value
    return payload


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", required=True, help="input PDF")
    ap.add_argument("--out", required=True, help="output directory")
    ap.add_argument("--case-id", default=None, help="case identifier echoed in result.json")
    ap.add_argument("--contract", default=None, help="case.json providing output_contract fields")
    ap.add_argument("--ocr", choices=["auto", "never", "force"], default="auto")
    ap.add_argument("--pages", type=int, default=None, help="limit number of pages")
    ap.add_argument("--no-anchors", action="store_true", help="omit [pN·bM] anchors in Markdown")
    ap.add_argument("--overlay", action="store_true", help="write layout/reading-order PNGs")
    args = ap.parse_args(argv)

    src = Path(args.input)
    if not src.exists():
        print(f"ERROR: input not found: {src}", file=sys.stderr)
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    case_id = args.case_id or src.stem

    contract = None
    if args.contract:
        try:
            contract = json.loads(Path(args.contract).read_text(encoding="utf-8-sig"))
        except Exception as exc:  # contract is optional metadata
            print(f"WARN: contract unreadable ({exc}); skipping field mapping", file=sys.stderr)

    try:
        doc = parse(str(src), ocr_mode=args.ocr, max_pages=args.pages)
    except PermissionError as exc:
        payload = failed_payload(case_id, contract, str(exc), "encrypted_pdf")
        (out / "result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # malformed or unsupported file
        payload = failed_payload(case_id, contract, f"{type(exc).__name__}: {exc}", "unreadable_pdf")
        (out / "result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1

    (out / "document.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    md = render_markdown(doc, anchors=not args.no_anchors)
    (out / "document.md").write_text(md, encoding="utf-8")
    (out / "quality.json").write_text(json.dumps(doc["quality"], ensure_ascii=False, indent=2), encoding="utf-8")
    result = build_result(doc, case_id, contract)
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")

    if args.overlay:
        try:
            from render_overlay import render

            pngs = render(str(src), doc, str(out / "overlay"))
            result["artifacts"]["overlays"] = pngs
            (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception as exc:
            print(f"WARN: overlay rendering failed: {exc}", file=sys.stderr)

    q = doc["quality"]
    cov = q.get("char_coverage")
    cov_txt = f"{cov:.3f}" if isinstance(cov, (int, float)) else "n/a"
    print(
        f"status={doc['status']} pages={q['pages']} blocks={len(doc['blocks'])} "
        f"coverage={cov_txt} tables={q['tables']} eqs={q['equations']} "
        f"refs={q['references']} ocr_pages={q['ocr_pages']} time={doc['runtime_seconds']}s"
    )
    if doc["uncertainties"]:
        for u in doc["uncertainties"]:
            print("  ! " + u)
    return 0 if doc["status"] != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
