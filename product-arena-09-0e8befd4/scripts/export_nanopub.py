#!/usr/bin/env python3
"""Export an assertion checklist as normalized JSON / JSON-LD-style nanopublications.

Two input modes:
  --result PATH              read a composed result.json (preferred)
  --contract-values PATH     read work/contract_values.json directly (needs --case-id)

The output is a single `nanopublications.json` with a stable @id per assertion,
the subject/predicate/object triple, minimal evidence bindings, shared provenance
and a confidence block whose basis is recorded verbatim (never invented).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

CONTEXT = {
    "nanopub": "https://nanopub.example/schema/1.0#",
    "assertion": "nanopub:assertion",
    "evidence": "nanopub:evidence",
    "provenance": "nanopub:provenance",
    "confidence": "nanopub:confidence",
    "subject": "nanopub:subject",
    "predicate": "nanopub:predicate",
    "object": "nanopub:object",
    "condition": "nanopub:condition",
    "qualifier": "nanopub:qualifier",
    "quote": "nanopub:quote",
    "position": "nanopub:position",
}


def _norm(text: object) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def stable_id(case_id: str, assertion_id: str) -> str:
    key = f"{case_id}::{assertion_id}"
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    return f"urn:nanopub:{case_id}:{assertion_id}:{digest}"


def _first(items: list, default=None):
    for it in items:
        if it:
            return it
    return default


def build_export(case_id: str, assertions: list, bindings: list,
                 provenance: dict, quality_checks: list | None = None) -> dict:
    assertions = assertions if isinstance(assertions, list) else []
    bindings = bindings if isinstance(bindings, list) else []
    provenance = provenance if isinstance(provenance, dict) else {}
    by_assertion: dict[str, list] = {}
    for b in bindings:
        if not isinstance(b, dict):
            continue
        aid = str(b.get("assertion_id") or b.get("assertion") or "").strip()
        by_assertion.setdefault(aid, []).append(b)

    nanos = []
    for i, a in enumerate(assertions):
        if not isinstance(a, dict):
            continue
        aid = str(a.get("id") or a.get("assertion_id") or f"a{i + 1}").strip()
        evidence = []
        for b in by_assertion.get(aid, []):
            evidence.append({
                "source_id": _norm(b.get("source_id") or b.get("evidence_id")),
                "quote": _norm(b.get("quote")),
                "position": b.get("position") or {},
                "evidence_type": b.get("evidence_type") or b.get("type") or "direct",
                "relation": b.get("relation") or "supports",
            })
        nanos.append({
            "@id": stable_id(case_id, aid),
            "identifier": str(a.get("identifier") or aid),
            "assertion": {
                "subject": _norm(a.get("subject")),
                "predicate": _norm(a.get("predicate")),
                "object": _norm(a.get("object")),
                "condition": _norm(a.get("condition")),
                "qualifier": _norm(a.get("qualifier")),
                "direction": a.get("direction") or "subject_to_object",
                "negated": bool(a.get("negated") or a.get("negation", False)),
                "modality": _norm(a.get("modality") or "assertion"),
                "text": _norm(a.get("text")),
            },
            "evidence": evidence,
            "provenance": {
                "title": _norm(provenance.get("title")),
                "authors": provenance.get("authors") or [],
                "year": provenance.get("year") or "",
                "version": _norm(provenance.get("version")),
                "source_type": _norm(provenance.get("source_type") or "pdf"),
                "doi": _norm(provenance.get("doi")),
                "url": _norm(provenance.get("url")),
                "identifier": _norm(provenance.get("identifier") or provenance.get("source_id")),
                "input_path": _norm(provenance.get("input_path")),
            },
            "confidence": {
                "level": _norm(a.get("confidence") or a.get("confidence_level")),
                "basis": a.get("confidence_basis") or a.get("confidenceBasis") or [],
            },
        })
    return {
        "@context": CONTEXT,
        "schema": "nanopub-extractor/1.0",
        "case_id": case_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(nanos),
        "nanopublications": nanos,
        "quality_checks": quality_checks if isinstance(quality_checks, list) else [],
    }


def load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {} if default is None else default


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--result", default=None, help="composed result.json")
    ap.add_argument("--contract-values", default=None, help="work/contract_values.json")
    ap.add_argument("--case-id", default="unknown")
    ap.add_argument("--out", default="nanopublications.json")
    args = ap.parse_args(argv)

    if args.result:
        result = load_json(Path(args.result), {})
        case_id = str(result.get("case_id") or args.case_id)
        main_result = result.get("main_result") or {}
        assertions = main_result.get("assertions") or result.get("assertions") or []
        bindings = main_result.get("evidence_bindings") or result.get("evidence_bindings") or []
        provenance = main_result.get("provenance") or result.get("provenance") or {}
        quality = main_result.get("quality_checks") or result.get("quality_checks") or []
    else:
        values = load_json(Path(args.contract_values), {}) if args.contract_values else {}
        case_id = args.case_id
        assertions = values.get("assertions") or []
        bindings = values.get("evidence_bindings") or []
        provenance = values.get("provenance") or {}
        quality = values.get("quality_checks") or []

    payload = build_export(case_id, assertions, bindings, provenance, quality)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out} · nanopublications={payload['count']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
