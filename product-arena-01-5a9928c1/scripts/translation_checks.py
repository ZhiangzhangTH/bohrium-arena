#!/usr/bin/env python3
"""Deterministic terminology locking and translation fidelity checks.

The module does not translate. It makes an Agent-supplied glossary executable:
locked source variants must have one approved target surface in every translated
paragraph where the source variant occurs. Numeric, citation, equation,
negation, modality and logical-relation checks report counterexamples instead
of silently declaring a translation correct.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import re

NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_])[-+−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
    r"(?:[eE][-+]?\d+)?\s*(?:%|‰|°C|°F|K|kDa|Da|mg/mL|g/L|mmol/L|mol/L|mM|µM|μM|nM|"
    r"mm|cm|nm|µm|μm|ms|min|mg|kg|mL|µL|μL|Hz|kHz|MHz|GHz|h|s|g|m|L|M)?(?![A-Za-z])"
)
BRACKET_CITATION_RE = re.compile(r"\[\s*\d{1,3}(?:\s*[-–—,;]\s*\d{1,3})*\s*\]")
AUTHOR_YEAR_RE = re.compile(r"\([^()\n]{1,100}?(?:19|20)\d{2}[a-z]?\)")
OBJECT_REF_RE = re.compile(r"\b(?:Eq(?:uation)?s?\.?|Fig(?:ure)?s?\.?|Tables?|Sections?)\s*\(?\d+[A-Za-z]?(?:\.\d+)*\)?", re.I)

NEGATION = {
    "not": ("不", "并非", "不是", "not"), "no": ("无", "没有", "不", "no"),
    "never": ("从未", "从不", "决不", "never"), "without": ("没有", "无", "不", "without"),
    "neither": ("两者都不", "既不", "neither"), "nor": ("也不", "nor"),
    "hardly": ("几乎不", "hardly"), "rarely": ("很少", "罕见", "rarely"),
}
QUALIFIERS = {
    "only": ("仅", "只", "only"), "at least": ("至少", "at least"),
    "at most": ("至多", "最多", "不超过", "at most"), "up to": ("至多", "最多", "高达", "up to"),
    "except": ("除了", "除…外", "除外", "except"), "unlike": ("不同", "不同于", "与…不同", "unlike"),
}
MODALITY = {
    "may": ("可能", "可以", "may"), "might": ("可能", "或许", "might"),
    "could": ("可能", "可以", "could"), "suggest": ("提示", "表明", "可能", "suggest"),
    "approximately": ("约", "大约", "approximately"), "about": ("约", "大约", "about"),
}
LOGIC = {
    "because": ("因为", "由于", "because"), "therefore": ("因此", "所以", "therefore"),
    "thus": ("因此", "从而", "thus"), "however": ("然而", "但是", "不过", "however"),
    "although": ("尽管", "虽然", "although"), "whereas": ("而", "然而", "相比之下", "whereas"),
}


def _variants(entry: dict) -> list[str]:
    vals = [entry.get("term", ""), entry.get("abbreviation", ""), entry.get("full_form", "")]
    vals += list(entry.get("source_variants") or [])
    return sorted({re.sub(r"\s+", " ", str(v)).strip() for v in vals if str(v).strip()},
                  key=len, reverse=True)


def _targets(entry: dict) -> list[str]:
    vals = list(entry.get("target_surface_forms") or []) + [entry.get("translation", "")]
    return sorted({re.sub(r"\s+", " ", str(v)).strip() for v in vals if str(v).strip()},
                  key=len, reverse=True)


def _contains_source(text: str, variant: str) -> bool:
    if re.fullmatch(r"[\w -]+", variant, re.I):
        return re.search(r"(?<![\w-])" + re.escape(variant) + r"(?![\w-])", text, re.I) is not None
    return variant.casefold() in text.casefold()


def lock_terminology(entries, plan: list[dict]) -> tuple[list[dict], list[dict], dict]:
    """Validate and materialize the executable lock; never invent a target term."""
    clean: list[dict] = []
    issues: list[dict] = []
    seen_ids: dict[str, str] = {}
    canonical: dict[str, str] = {}
    if not isinstance(entries, list):
        entries = []
    for i, raw in enumerate(entries, 1):
        if not isinstance(raw, dict):
            issues.append({"code": "invalid_term_entry", "term_index": i})
            continue
        item = dict(raw)
        item["term_id"] = str(item.get("term_id") or f"T{i}")
        item["term"] = str(item.get("term") or "").strip()
        item["translation"] = str(item.get("translation") or "").strip()
        if not item["term"]:
            issues.append({"code": "missing_source_term", "term_id": item["term_id"]})
        if not item["translation"]:
            issues.append({"code": "missing_locked_translation", "term_id": item["term_id"],
                           "term": item["term"]})
        if item["term_id"] in seen_ids:
            issues.append({"code": "duplicate_term_id", "term_id": item["term_id"]})
        seen_ids[item["term_id"]] = item["term"]
        key = re.sub(r"\s+", " ", item["term"]).strip().casefold()
        if key and key in canonical and canonical[key] != item["translation"]:
            issues.append({"code": "conflicting_translation", "term_id": item["term_id"],
                           "term": item["term"], "other_translation": canonical[key]})
        if key:
            canonical[key] = item["translation"]
        if item.get("locked") is not True:
            issues.append({"code": "term_not_locked", "term_id": item["term_id"], "term": item["term"]})
        item["source_variants"] = _variants(item)
        item["target_surface_forms"] = _targets(item)
        item["locked"] = item.get("locked") is True
        clean.append(item)

    occurrences: dict[str, list[str]] = {t["term_id"]: [] for t in clean}
    for p in plan:
        pid = p.get("paragraph_id", "")
        source = p.get("source_text", "")
        translation = p.get("translation", "")
        for t in clean:
            matched = [v for v in t["source_variants"] if _contains_source(source, v)]
            if not matched:
                continue
            occurrences[t["term_id"]].append(pid)
            if not translation:
                continue
            targets = t["target_surface_forms"]
            if t.get("keep_original") is True:
                targets = targets + matched
            if not targets or not any(surface in translation for surface in targets):
                issues.append({"code": "locked_term_not_used", "term_id": t["term_id"],
                               "paragraph_id": pid, "source_variants": matched,
                               "required_target_surface_forms": t["target_surface_forms"]})
    for t in clean:
        t["occurrence_paragraph_ids"] = occurrences.get(t["term_id"], [])
    lock_payload = {
        "schema": "literature-translator/terminology-lock/2.0",
        "enforcement": "every matched source variant must contain an approved target surface in its paragraph translation",
        "terms": clean,
    }
    digest = hashlib.sha256(json.dumps(lock_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    lock_payload["lock_sha256"] = digest
    return clean, issues, lock_payload


def _counter(pattern: re.Pattern, text: str) -> Counter:
    return Counter(re.sub(r"\s+", " ", m.group(0)).strip() for m in pattern.finditer(text or ""))


def _counter_check(kind: str, pattern: re.Pattern, source: str, target: str) -> dict:
    src, dst = _counter(pattern, source), _counter(pattern, target)
    missing = list((src - dst).elements())
    extra = list((dst - src).elements())
    return {"check": kind, "status": "pass" if not missing and not extra else "fail",
            "missing": missing, "extra": extra}


def _semantic_check(kind: str, lexicon: dict[str, tuple[str, ...]], source: str, target: str) -> dict:
    missing = []
    low = source.lower()
    for cue, surfaces in lexicon.items():
        if re.search(r"(?<![a-z])" + re.escape(cue) + r"(?![a-z])", low):
            if not any(surface.lower() in target.lower() for surface in surfaces):
                missing.append({"cue": cue, "accepted_surfaces": list(surfaces)})
    return {"check": kind, "status": "pass" if not missing else "fail", "missing_cues": missing}


def check_paragraph(paragraph: dict) -> list[dict]:
    source = paragraph.get("source_text", "")
    target = paragraph.get("translation", "")
    if not target.strip():
        return [{"check": "translation_present", "status": "fail", "reason": "empty translation"}]
    checks = [
        _counter_check("numbers_and_units", NUMBER_RE, source, target),
        _counter_check("bracket_citations", BRACKET_CITATION_RE, source, target),
        _counter_check("author_year_citations", AUTHOR_YEAR_RE, source, target),
        _counter_check("object_and_equation_references", OBJECT_REF_RE, source, target),
        _semantic_check("negation", NEGATION, source, target),
        _semantic_check("qualifiers", QUALIFIERS, source, target),
        _semantic_check("certainty_and_modality", MODALITY, source, target),
        _semantic_check("causal_and_concessive_relations", LOGIC, source, target),
    ]
    protected = re.findall(r"\$[^$\n]+\$|\\\([^\\\n]+\\\)|\\\[[^\\\n]+\\\]", source)
    missing_math = [x for x in protected if x not in target]
    equation_required = paragraph.get("type") == "equation"
    equation_ok = (not equation_required) or re.sub(r"\s+", " ", source).strip() == re.sub(r"\s+", " ", target).strip()
    checks.append({"check": "formulas", "status": "pass" if not missing_math and equation_ok else "fail",
                   "missing_protected_spans": missing_math,
                   "equation_requires_verbatim_source": equation_required,
                   "equation_verbatim": equation_ok})
    return checks


def check_bilingual(paragraphs: list[dict]) -> tuple[list[dict], dict]:
    out = []
    failed = []
    counts = Counter()
    for raw in paragraphs:
        p = dict(raw)
        checks = check_paragraph(p)
        p["fidelity_checks"] = checks
        bad = [c["check"] for c in checks if c.get("status") == "fail"]
        p["fidelity_status"] = "failed" if bad else "ok"
        if bad:
            failed.append({"paragraph_id": p.get("paragraph_id"), "checks": bad})
        for c in checks:
            counts[c["check"] + ":" + c["status"]] += 1
        out.append(p)
    return out, {"schema": "literature-translator/fidelity/2.0", "paragraphs": len(out),
                 "failed_paragraphs": failed, "check_counts": dict(counts)}
