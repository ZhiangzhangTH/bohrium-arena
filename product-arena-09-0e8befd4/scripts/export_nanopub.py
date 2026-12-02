#!/usr/bin/env python3
"""Export normalized nanopublication JSON and standards-shaped RDF TriG.

The exporter is deterministic apart from generated_at. Assertion identifiers are
stable for the same case, agent assertion id, claim, evidence and provenance;
changing the scientific claim therefore creates a new identifier instead of
silently reusing an old one.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote as urlquote

NP = "http://www.nanopub.org/nschema#"
PROV = "http://www.w3.org/ns/prov#"
DCT = "http://purl.org/dc/terms/"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
XSD = "http://www.w3.org/2001/XMLSchema#"
NPX = "https://w3id.org/nanopub-x#"

CONTEXT = {
    "@vocab": NPX,
    "np": NP,
    "prov": PROV,
    "dct": DCT,
    "xsd": XSD,
    "assertion": "np:hasAssertion",
    "provenance": "np:hasProvenance",
    "publication_info": "np:hasPublicationInfo",
}


def norm(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def slug(value: object) -> str:
    return urlquote(norm(value) or "unknown", safe="-._~")


def stable_id(case_id: str, assertion_id: str, assertion: dict | None = None,
              evidence: list | None = None, provenance: dict | None = None) -> str:
    """Return a repeatable URN tied to scientific content, not list position."""
    a = assertion or {}
    identity = {
        "case_id": norm(case_id),
        "assertion_id": norm(assertion_id),
        "subject": norm(a.get("subject")),
        "predicate": norm(a.get("predicate")),
        "object": norm(a.get("object")),
        "condition": norm(a.get("condition")),
        "qualifier": norm(a.get("qualifier")),
        "negated": bool(a.get("negated") or a.get("negation", False)),
        "modality": norm(a.get("modality") or "assertion"),
        "evidence": [
            [norm(b.get("source_id") or b.get("evidence_id")), norm(b.get("quote"))]
            for b in (evidence or []) if isinstance(b, dict)
        ],
        "source_identifier": norm((provenance or {}).get("identifier")),
    }
    raw = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]
    return f"urn:nanopub:{slug(case_id)}:{slug(assertion_id)}:{digest}"


def normalized_provenance(provenance: dict) -> dict:
    p = provenance if isinstance(provenance, dict) else {}
    authors = p.get("authors") or []
    if isinstance(authors, str):
        authors = [authors]
    return {
        "title": norm(p.get("title")),
        "authors": [norm(a) for a in authors if norm(a)],
        "year": norm(p.get("year")),
        "version": norm(p.get("version")),
        "source_type": norm(p.get("source_type")),
        "doi": norm(p.get("doi")),
        "url": norm(p.get("url")),
        "identifier": norm(p.get("identifier") or p.get("source_id")),
        "input_path": norm(p.get("input_path")),
        "source_sha256": norm(p.get("source_sha256") or p.get("sha256")),
        "license": norm(p.get("license")),
    }


def build_export(case_id: str, assertions: list, bindings: list,
                 provenance: dict, quality_checks: list | None = None) -> dict:
    generated_at = datetime.now(timezone.utc).isoformat()
    assertions = assertions if isinstance(assertions, list) else []
    bindings = bindings if isinstance(bindings, list) else []
    prov = normalized_provenance(provenance)
    by_assertion: dict[str, list[dict]] = {}
    for index, binding in enumerate(bindings):
        if not isinstance(binding, dict):
            continue
        aid = norm(binding.get("assertion_id") or binding.get("assertion"))
        by_assertion.setdefault(aid, []).append(binding)

    ordered_assertions = sorted(
        (a for a in assertions if isinstance(a, dict)),
        key=lambda a: norm(a.get("id") or a.get("assertion_id")),
    )
    nanos = []
    for index, assertion in enumerate(ordered_assertions):
        aid = norm(assertion.get("id") or assertion.get("assertion_id") or f"a{index + 1}")
        raw_evidence = sorted(
            by_assertion.get(aid, []),
            key=lambda b: (norm(b.get("id")), norm(b.get("source_id")), norm(b.get("quote"))),
        )
        evidence = []
        for b_index, binding in enumerate(raw_evidence):
            bid = norm(binding.get("id") or f"b-{aid}-{b_index + 1}")
            evidence_type = norm(binding.get("evidence_type") or binding.get("type") or "direct")
            if evidence_type == "indirect":
                evidence_type = "inferred"
            evidence.append({
                "id": bid,
                "source_id": norm(binding.get("source_id") or binding.get("evidence_id")),
                "quote": norm(binding.get("quote")),
                "position": binding.get("position") or {},
                "evidence_type": evidence_type,
                "relation": norm(binding.get("relation") or "supports"),
                "minimality_rationale": norm(binding.get("minimality_rationale")),
                "verified": bool(binding.get("verified", False)),
                "verification": binding.get("verification") or {},
            })
        nano_id = stable_id(case_id, aid, assertion, raw_evidence, prov)
        nanos.append({
            "@id": nano_id,
            "identifier": nano_id,
            "assertion": {
                "@id": nano_id + "/assertion",
                "id": aid,
                "subject": norm(assertion.get("subject")),
                "predicate": norm(assertion.get("predicate")),
                "object": norm(assertion.get("object")),
                "condition": norm(assertion.get("condition")),
                "qualifier": norm(assertion.get("qualifier")),
                "scope": norm(assertion.get("scope")),
                "direction": norm(assertion.get("direction") or "subject_to_object"),
                "negated": bool(assertion.get("negated") or assertion.get("negation", False)),
                "modality": norm(assertion.get("modality") or "assertion"),
                "text": norm(assertion.get("text")),
            },
            "evidence": evidence,
            "provenance": {
                "@id": nano_id + "/provenance",
                **prov,
                "derived_from_source_ids": sorted({e["source_id"] for e in evidence if e["source_id"]}),
            },
            "publication_info": {
                "@id": nano_id + "/publication-info",
                "case_id": norm(case_id),
                "assertion_id": aid,
                "generator": "nanopub-extractor/2.0",
                "created": generated_at,
                "source_identifier": prov["identifier"],
                "license": prov["license"],
                "created_with_verified_quotes": all(e["verified"] for e in evidence) if evidence else False,
            },
            "confidence": {
                "level": norm(assertion.get("confidence") or assertion.get("confidence_level") or "unset"),
                "basis": assertion.get("confidence_basis") or assertion.get("confidenceBasis") or [],
            },
        })
    return {
        "@context": CONTEXT,
        "schema": "nanopub-extractor/2.0",
        "case_id": norm(case_id),
        "generated_at": generated_at,
        "count": len(nanos),
        "nanopublications": nanos,
        "quality_checks": quality_checks if isinstance(quality_checks, list) else [],
        "serializations": {"json": "nanopublications.json", "trig": "nanopublications.trig"},
    }


def literal(value: object) -> str:
    text = str(value or "")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r") + '"'


def iri(value: str) -> str:
    return "<" + str(value).replace(">", "%3E") + ">"


def to_trig(export: dict) -> str:
    """Serialize each nanopublication into assertion/provenance/pubinfo graphs."""
    lines = [
        f"@prefix np: <{NP}> .", f"@prefix prov: <{PROV}> .",
        f"@prefix dct: <{DCT}> .", f"@prefix rdf: <{RDF}> .",
        f"@prefix xsd: <{XSD}> .", f"@prefix npx: <{NPX}> .", "",
    ]
    for nano in export.get("nanopublications", []):
        nano_id = nano["@id"]
        assertion = nano["assertion"]
        aid = assertion["@id"]
        pid = nano["provenance"]["@id"]
        pubid = nano["publication_info"]["@id"]
        lines.extend([
            iri(nano_id) + " a np:Nanopublication ;",
            f"  np:hasAssertion {iri(aid)} ;",
            f"  np:hasProvenance {iri(pid)} ;",
            f"  np:hasPublicationInfo {iri(pubid)} .", "",
            iri(aid) + " {",
            f"  {iri(aid)} a npx:ScientificAssertion ;",
            f"    npx:subject {literal(assertion['subject'])} ;",
            f"    npx:predicate {literal(assertion['predicate'])} ;",
            f"    npx:object {literal(assertion['object'])} ;",
            f"    npx:condition {literal(assertion['condition'])} ;",
            f"    npx:qualifier {literal(assertion['qualifier'])} ;",
            f"    npx:direction {literal(assertion['direction'])} ;",
            f"    npx:modality {literal(assertion['modality'])} ;",
            f"    npx:negated {literal(str(assertion['negated']).lower())}^^xsd:boolean ;",
            f"    npx:text {literal(assertion['text'])} .",
        ])
        for evidence in nano["evidence"]:
            eid = nano_id + "/evidence/" + slug(evidence["id"])
            lines.extend([
                f"  {iri(eid)} a npx:EvidenceBinding ;",
                f"    npx:sourceId {literal(evidence['source_id'])} ;",
                f"    npx:quote {literal(evidence['quote'])} ;",
                f"    npx:evidenceType {literal(evidence['evidence_type'])} ;",
                f"    npx:relation {literal(evidence['relation'])} ;",
                f"    npx:verified {literal(str(evidence['verified']).lower())}^^xsd:boolean .",
                f"  {iri(aid)} npx:hasEvidence {iri(eid)} .",
            ])
        lines.extend(["}", "", iri(pid) + " {"])
        p = nano["provenance"]
        source_uri = "urn:source:" + slug(p.get("identifier") or export.get("case_id"))
        lines.append(f"  {iri(aid)} prov:wasDerivedFrom {iri(source_uri)} .")
        lines.append(f"  {iri(source_uri)} a prov:Entity ;")
        properties = [
            ("dct:title", p["title"]), ("dct:issued", p["year"]),
            ("npx:version", p["version"]), ("npx:sourceType", p["source_type"]),
            ("npx:doi", p["doi"]), ("npx:url", p["url"]),
            ("npx:identifier", p["identifier"]), ("npx:inputPath", p["input_path"]),
            ("npx:sourceSha256", p["source_sha256"]), ("npx:license", p["license"]),
        ]
        for predicate, value in properties:
            lines.append(f"    {predicate} {literal(value)} ;")
        for author in p["authors"]:
            lines.append(f"    dct:creator {literal(author)} ;")
        lines.append(f"    npx:sourceIdCount {literal(len(p['derived_from_source_ids']))}^^xsd:integer .")
        lines.extend([
            "}", "", iri(pubid) + " {",
            f"  {iri(nano_id)} dct:created {literal(export.get('generated_at', ''))} ;",
            f"    npx:caseId {literal(export.get('case_id', ''))} ;",
            f"    npx:generator {literal(nano['publication_info']['generator'])} ;",
            f"    npx:sourceIdentifier {literal(nano['publication_info']['source_identifier'])} ;",
            f"    npx:license {literal(nano['publication_info']['license'])} ;",
            f"    npx:allQuotesVerified {literal(str(nano['publication_info']['created_with_verified_quotes']).lower())}^^xsd:boolean .",
            "}", "",
        ])
    return "\n".join(lines).rstrip() + "\n"


def load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {} if default is None else default


def write_exports(export: dict, json_out: Path, trig_out: Path | None = None) -> None:
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(export, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    target = trig_out or json_out.with_suffix(".trig")
    target.write_text(to_trig(export), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--result")
    parser.add_argument("--contract-values")
    parser.add_argument("--case-id", default="unknown")
    parser.add_argument("--out", default="nanopublications.json")
    parser.add_argument("--trig", default=None)
    args = parser.parse_args(argv)
    if not args.result and not args.contract_values:
        print("ERROR: provide --result or --contract-values", file=sys.stderr)
        return 2
    if args.result:
        result = load_json(Path(args.result), {})
        case_id = str(result.get("case_id") or args.case_id)
        main_result = result.get("main_result") or {}
        assertions = main_result.get("assertions") or result.get("assertions") or []
        bindings = main_result.get("evidence_bindings") or result.get("evidence_bindings") or []
        provenance = main_result.get("provenance") or result.get("provenance") or {}
        quality = main_result.get("quality_checks") or result.get("quality_checks") or []
    else:
        values = load_json(Path(args.contract_values), {})
        case_id = args.case_id
        assertions = values.get("assertions") or []
        bindings = values.get("evidence_bindings") or []
        provenance = values.get("provenance") or {}
        quality = values.get("quality_checks") or []
    export = build_export(case_id, assertions, bindings, provenance, quality)
    out = Path(args.out)
    write_exports(export, out, Path(args.trig) if args.trig else None)
    print(f"wrote {out} and {out.with_suffix('.trig') if not args.trig else args.trig} · nanopublications={export['count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
