#!/usr/bin/env python3
"""Extract a terminology skeleton from parsed source text.

The output `terms.json` is a SKELETON, never a translation: it collects
candidate domain terms and normalised abbreviations together with occurrence
paragraph ids, and leaves `translation`/`note` empty for the Agent to fill.
The Agent edits `work/terms.json` into `work/terms_final.json`, or writes the
final `terminology_table` directly into `work/contract_values.json`.

Detection is deliberately conservative:
  * acronyms with an inline expansion, e.g. ``BERT (Bidirectional Encoder ...)``
  * expanded forms with a trailing acronym, e.g. ``Bidirectional Encoder ... (BERT)``
  * recurring title-case multi-word phrases
  * recurring hyphenated compounds
  * recurring single-word capitalised nouns

No external model or network is used; results are heuristics that the Agent
must confirm against the actual paper.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

# Terms that are presentation/structural tokens, not translatable domain terms.
_IGNORED_ACRONYMS = {
    "PDF", "DOI", "URL", "HTTP", "HTTPS", "HTML", "XML", "CSV", "JSON", "API",
    "GPU", "CPU", "RAM", "OS", "ID", "USA", "UK", "EU", "IEEE", "ACM", "LNCS",
    "Fig", "FIGS", "Tab", "Eq", "Eqs", "Sec", "No", "Vol", "PP", "ET", "AL",
    "A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N",
    "O", "P", "Q", "R", "S", "T", "U", "V", "W", "X", "Y", "Z",
}

_STOP = {
    "the", "and", "for", "with", "from", "this", "that", "these", "those",
    "was", "were", "are", "has", "have", "had", "not", "but", "its", "their",
    "our", "his", "her", "each", "all", "any", "some", "such", "into", "over",
    "under", "between", "among", "using", "used", "based", "also", "then",
    "than", "when", "where", "which", "while", "after", "before", "both",
    "one", "two", "three", "first", "second", "third", "can", "may", "will",
    "should", "could", "would", "there", "here", "how", "what", "why", "who",
    "we", "they", "it", "as", "by", "in", "on", "at", "of", "to", "a", "an",
    "is", "be", "been", "being", "do", "does", "did", "method", "methods",
    "results", "result", "paper", "work", "study", "section", "table",
    "figure", "fig", "et", "al", "proposed", "novel", "new", "via", "per",
}

_ACRONYM_EXP_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,9})\s*\(([^()\n]{3,160})\)")
_EXP_ACRONYM_RE = re.compile(
    r"([A-Z][A-Za-z0-9]*(?:[\s-][A-Za-z][A-Za-z0-9]*){1,6})\s*\(([A-Z][A-Z0-9]{1,9})\)"
)
_TITLE_PHRASE_RE = re.compile(
    r"\b(?:[A-Z][a-z]+(?:-[A-Z][a-z]+)*\s+){1,4}[A-Z][a-z]+(?:-[A-Z][a-z]+)*\b"
)
_HYPHEN_RE = re.compile(r"\b[a-z]+(?:-[a-z]+){1,3}\b")
_SINGLE_CAP_RE = re.compile(r"\b[A-Z][a-z]{3,}\b")


def _norm_term(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip()).lower()


def _first_letter_word(s: str) -> str:
    return next((w for w in s.split() if re.search(r"[A-Za-z]", w)), "").lower()


def paragraphs_from_material(material: list[dict]) -> list[dict]:
    """Flatten parsed material into (id, page, section, text) records."""
    out: list[dict] = []
    for m in material or []:
        for b in m.get("blocks", []):
            text = (b.get("text") or "").strip()
            if not text:
                continue
            t = b.get("type") or b.get("kind")
            if t in ("reference", "equation_number"):
                continue
            out.append({
                "id": b.get("id") or f"{m.get('name', 'mat')}#{len(out)}",
                "page": b.get("page"),
                "section": b.get("section", ""),
                "text": text,
            })
        for t in m.get("tables", []):
            cap = (t.get("caption") or "").strip()
            md = (t.get("markdown") or "").strip()
            text = (cap + "\n" + md).strip() if (cap or md) else ""
            if text:
                out.append({
                    "id": t.get("id") or f"{m.get('name', 'mat')}#t{len(out)}",
                    "page": t.get("page"),
                    "section": "",
                    "text": text,
                })
        for p in m.get("paragraphs", []):
            if p.strip():
                out.append({
                    "id": f"{m.get('name', 'mat')}#p{len(out)}",
                    "page": None,
                    "section": "",
                    "text": p.strip(),
                })
    return out


def extract_terms(material: list[dict], max_terms: int = 200) -> list[dict]:
    """Return candidate term entries (skeleton; translations stay empty)."""
    paras = paragraphs_from_material(material)
    corpus = "\n".join(p["text"] for p in paras)

    # acronym -> expansion and occurrences
    acro: dict[str, dict] = {}
    for p in paras:
        for m in _ACRONYM_EXP_RE.finditer(p["text"]):
            acro_name = m.group(1)
            if acro_name in _IGNORED_ACRONYMS or acro_name.lower() in _STOP:
                continue
            exp = re.sub(r"\s+", " ", m.group(2)).strip()
            if len(exp) < 3:
                continue
            slot = acro.setdefault(acro_name, {
                "term": acro_name, "abbreviation": acro_name,
                "full_form": exp, "paragraph_ids": [], "freq": 0,
            })
            if p["id"] not in slot["paragraph_ids"]:
                slot["paragraph_ids"].append(p["id"])
        for m in _EXP_ACRONYM_RE.finditer(p["text"]):
            exp = re.sub(r"\s+", " ", m.group(1)).strip()
            acro_name = m.group(2)
            if acro_name in _IGNORED_ACRONYMS or acro_name.lower() in _STOP:
                continue
            if len(exp) < 3:
                continue
            slot = acro.setdefault(acro_name, {
                "term": acro_name, "abbreviation": acro_name,
                "full_form": exp, "paragraph_ids": [], "freq": 0,
            })
            if not slot.get("full_form") or len(exp) > len(slot["full_form"]):
                slot["full_form"] = exp
            if p["id"] not in slot["paragraph_ids"]:
                slot["paragraph_ids"].append(p["id"])

    # frequency of candidate phrases
    phrase_freq: Counter = Counter()
    for m in _TITLE_PHRASE_RE.finditer(corpus):
        phrase = re.sub(r"\s+", " ", m.group(0)).strip()
        if len(phrase) < 6:
            continue
        words = phrase.split()
        if _first_letter_word(phrase) in _STOP:
            continue
        if all(w.lower() in _STOP for w in words):
            continue
        phrase_freq[phrase] += 1

    hyphen_freq: Counter = Counter()
    for m in _HYPHEN_RE.finditer(corpus):
        token = m.group(0).strip().lower()
        if token in _STOP or len(token) < 5:
            continue
        hyphen_freq[token] += 1

    single_freq: Counter = Counter()
    for m in _SINGLE_CAP_RE.finditer(corpus):
        token = m.group(0)
        if token.lower() in _STOP or len(token) < 4:
            continue
        single_freq[token] += 1

    terms: list[dict] = []
    seen: set[str] = set()

    def add(term: str, abbrev: str, full_form: str, freq: int, para_ids: list[str],
            source: str) -> None:
        key = _norm_term(term)
        if not key or key in seen:
            return
        seen.add(key)
        terms.append({
            "term_id": "",  # assigned by caller
            "term": term,
            "abbreviation": abbrev,
            "full_form": full_form,
            "domain": "",
            "frequency": freq,
            "occurrence_paragraph_ids": para_ids[:20],
            "translation": "",
            "locked": False,
            "translation_basis": "",
            "note": "",
            "source": source,
        })

    for name, slot in acro.items():
        add(name, name, slot.get("full_form", ""), slot["freq"], slot["paragraph_ids"], "acronym")
    for phrase, freq in phrase_freq.most_common():
        if freq < 2:
            break
        add(phrase, "", "", freq, [], "title_phrase")
    for token, freq in hyphen_freq.most_common():
        if freq < 2:
            break
        add(token, "", "", freq, [], "hyphenated_compound")
    for token, freq in single_freq.most_common():
        if freq < 3:
            break
        add(token, "", "", freq, [], "capitalised_noun")

    # Sort: acronyms first, then by frequency; cap to max_terms.
    terms.sort(key=lambda t: (0 if t["abbreviation"] else 1, -t["frequency"], t["term"].lower()))
    terms = terms[:max_terms]
    for i, t in enumerate(terms, 1):
        t["term_id"] = f"T{i}"
    return terms


def build_term_record(material: list[dict], max_terms: int = 200) -> dict:
    return {
        "schema": "literature-translator/terms/1.0",
        "note": "skeleton only; translations are empty and must be filled by the Agent",
        "terms": extract_terms(material, max_terms),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--material", required=True, help="parsed material JSON (work/parse.json)")
    ap.add_argument("--out", required=True, help="output terms.json path")
    ap.add_argument("--max-terms", type=int, default=200)
    args = ap.parse_args(argv)

    material_path = Path(args.material)
    payload = json.loads(material_path.read_text(encoding="utf-8"))
    material = payload.get("material", payload) if isinstance(payload, dict) else payload
    if not isinstance(material, list):
        material = [{"name": material_path.stem, "paragraphs": []}]

    record = build_term_record(material, args.max_terms)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out} · terms={len(record['terms'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
