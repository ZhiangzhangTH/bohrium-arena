#!/usr/bin/env python3
"""Parse a reference library in BibTeX / RIS / JSON and normalize key fields.

The output (references_normalized.json) is a dedup-ready, format-independent view of
every entry. It keeps the raw fields (for provenance), a normalized title, normalized
DOI, an author list, and several candidate dedup keys. The Agent — not this parser —
decides which entries actually refer to the same work and records the basis.

Exit codes: 0 = written (even with per-entry warnings), 1 = no parseable input.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True

# ---- helpers ---------------------------------------------------------------

def strip_latex(value: str) -> str:
    """Remove LaTeX braces / accents / math wrappers without dropping inner text."""
    if not value:
        return ""
    value = value.replace(r"\&", "&").replace(r"\_", "_").replace(r"\%", "%")
    value = re.sub(r"\\[a-zA-Z]+\s*", "", value)  # \emph, \textit, ...
    # remove balanced {} groups while keeping inner content
    out, depth = [], 0
    for ch in value:
        if ch == "{":
            depth += 1
            continue
        if ch == "}":
            depth = max(0, depth - 1)
            continue
        if depth == 0:
            out.append(ch)
    return "".join(out)


def norm_text(value: str) -> str:
    """Normalized comparison key: NFKC, lowercase, punctuation -> single space."""
    value = unicodedata.normalize("NFKC", value or "")
    value = strip_latex(value).lower()
    value = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def norm_doi(value: str) -> str:
    value = (value or "").strip().lower()
    value = re.sub(r"^(https?://)?(dx\.)?doi\.org/", "", value)
    value = value.replace("doi:", "").strip()
    return value


def first_year(value) -> str:
    m = re.search(r"(1[89]\d{2}|20\d{2})", str(value or ""))
    return m.group(1) if m else ""


def clean_pages(value) -> str:
    return re.sub(r"\s+", "", str(value or "")).replace("--", "-").replace("\u2013", "-")


def split_top_level(text: str, sep: str = ",") -> list[str]:
    """Split on `sep` at depth 0, respecting {} and double quotes."""
    parts, depth, cur = [], 0, []
    in_quote = False
    for ch in text:
        if ch == '"' and depth == 0:
            in_quote = not in_quote
        if not in_quote:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth = max(0, depth - 1)
            elif ch == sep and depth == 0:
                parts.append("".join(cur))
                cur = []
                continue
        cur.append(ch)
    parts.append("".join(cur))
    return parts


def strip_braces(value: str) -> str:
    value = (value or "").strip()
    if value.startswith("{") and value.endswith("}"):
        value = value[1:-1]
    elif value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    return strip_latex(value).strip()


# ---- BibTeX ----------------------------------------------------------------

def parse_bibtex(text: str) -> list[dict]:
    entries = []
    i, n = 0, len(text)
    while i < n:
        at = text.find("@", i)
        if at < 0:
            break
        # entry type
        brace = text.find("{", at)
        paren = text.find("(", at)
        if brace < 0 and paren < 0:
            i = at + 1
            continue
        open_ch, close_ch = ("{", "}") if (brace >= 0 and (paren < 0 or brace < paren)) else ("(", ")")
        open_pos = brace if open_ch == "{" else paren
        head = text[at + 1:open_pos].strip().lower()
        m = re.match(r"([a-z]+)\s*(?:=\s*)?$", head)
        if not m:
            i = open_pos + 1
            continue
        entry_type = m.group(1)
        # find matching close brace/paren
        depth, j = 0, open_pos
        while j < n:
            c = text[j]
            if c == open_ch:
                depth += 1
            elif c == close_ch:
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if depth != 0:
            break
        body = text[open_pos + 1:j]
        i = j + 1
        # split head (key) and fields
        key_part, _, field_part = body.partition(",")
        key = strip_braces(key_part)
        fields = {}
        for chunk in split_top_level(field_part, ","):
            if "=" not in chunk:
                continue
            fname, _, fval = chunk.partition("=")
            fname = fname.strip().lower()
            fval = strip_braces(fval)
            if fname:
                fields[fname] = fval
        entries.append({"entry_type": entry_type, "key": key, "fields": fields})
    return entries


# ---- RIS -------------------------------------------------------------------

RIS_ALIASES = {
    "TY": "type", "TI": "title", "T1": "title", "CT": "title",
    "AU": "author", "A1": "author", "A2": "author",
    "PY": "year", "Y1": "year", "DA": "year",
    "JO": "journal", "JF": "journal", "JA": "journal", "T2": "journal",
    "VL": "volume", "IS": "issue", "SP": "pages_start", "EP": "pages_end",
    "DO": "doi", "UR": "url", "L1": "url", "L2": "url", "AB": "abstract",
}

RIS_TYPE = {"JOUR": "article", "CONF": "conference", "CPAPER": "conference",
            "BOOK": "book", "CHAP": "book_section", "THES": "thesis",
            "RPRT": "report", "ELEC": "web", "GEN": "misc", "STAND": "standard",
            "PAT": "patent", "MPCT": "patent", "DATA": "dataset"}


def parse_ris(text: str) -> list[dict]:
    entries, cur, in_record = [], {}, False
    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r")
        if len(line) < 2 or not line[2:].startswith("  - "):
            # tolerate missing dashes: "TY - JOUR" style is the norm, keep strict-ish
            if len(line) >= 2 and line[2] in " -":
                pass
            else:
                continue
        tag = line[:2].upper()
        value = line[6:] if len(line) >= 6 else line[2:]
        value = value.strip()
        if tag == "ER":
            if cur:
                entries.append(cur)
            cur, in_record = {}, False
            continue
        if tag not in RIS_ALIASES:
            continue
        in_record = True
        field = RIS_ALIASES[tag]
        if field == "author":
            cur.setdefault("authors", []).append(value)
        elif field == "title":
            cur["title"] = (cur.get("title", "") + " " + value).strip()
        else:
            cur[field] = value
    if in_record and cur:
        entries.append(cur)
    for e in entries:
        e["entry_type"] = e.pop("type", "misc")
        e["key"] = e.get("id", "") or norm_text(e.get("title", ""))[:40] or "ris"
    return entries


# ---- JSON ------------------------------------------------------------------

FIELD_ALIASES = {
    "title": ("title", "ti", "name", "题名", "标题"),
    "journal": ("journal", "journaltitle", "journal_name", "booktitle", "container", "source",
                "publication", "periodical", "刊名", "期刊", "出处"),
    "authors": ("authors", "author", "creators", "creator", "作者"),
    "year": ("year", "date", "pubdate", "published", "publication_year", "年份", "出版年"),
    "volume": ("volume", "vol", "卷"),
    "issue": ("issue", "number", "no", "期", "编号"),
    "pages": ("pages", "page", "spage", "页码", "起止页"),
    "doi": ("doi", "DOI"),
    "url": ("url", "link", "uri", "链接"),
    "abstract": ("abstract", "summary", "摘要"),
    "type": ("type", "entry_type", "doctype", "document_type", "文献类型"),
}


def _get(raw: dict, names) -> object:
    for k in raw:
        if k.lower() in names:
            return raw[k]
    return None


def parse_json(data) -> list[dict]:
    if isinstance(data, dict):
        if any(k in data for k in ("entries", "references", "records", "items", "bibliography")):
            for k in ("entries", "references", "records", "items", "bibliography"):
                if isinstance(data.get(k), list):
                    data = data[k]
                    break
            else:
                data = []
        elif _looks_like_record(data):
            data = [data]
        else:
            data = []
    if not isinstance(data, list):
        return []
    entries = []
    for idx, raw in enumerate(data):
        if not isinstance(raw, dict):
            continue
        if _get(raw, ("entries", "references", "records", "items")):
            continue
        if not _looks_like_record(raw):
            continue
        rec = {}
        for field, names in FIELD_ALIASES.items():
            value = _get(raw, names)
            if value is not None:
                rec[field] = value
        rec["key"] = _get(raw, ("key", "id", "citekey", "citation_key")) or f"json{idx + 1}"
        rec["entry_type"] = str(_get(raw, ("type", "entry_type", "doctype")) or "misc").lower()
        # a single nested "authors" object e.g. [{family, given}] is passed through
        if isinstance(rec.get("authors"), str):
            rec["authors"] = [rec["authors"]]
        entries.append(rec)
    return entries


def _looks_like_record(raw: dict) -> bool:
    keys = {str(k).lower() for k in raw}
    strong = {"title", "doi", "journal", "booktitle", "authors", "author", "year", "pages", "volume"}
    return bool(strong & keys) or ("title" in keys)


# ---- normalization ---------------------------------------------------------

def parse_authors(value) -> list[dict]:
    """Normalize a list, 'A and B' string, or 'A; B' string into person dicts."""
    if isinstance(value, dict):
        value = [value]
    if isinstance(value, list):
        raw_items = [x for x in value if x]
    elif isinstance(value, str):
        text = strip_latex(value)
        text = re.sub(r"\s+and\s+", ";", text, flags=re.I)
        raw_items = [x.strip() for x in text.split(";") if x.strip()]
    else:
        return []
    persons = []
    for item in raw_items:
        if isinstance(item, dict):
            family = str(item.get("family") or item.get("last") or item.get("surname") or "")
            given = str(item.get("given") or item.get("first") or item.get("forename") or "")
            full = str(item.get("name") or item.get("full") or "")
            if not family and not full:
                continue
        elif isinstance(item, str):
            family, given, full = split_name(item)
        else:
            continue
        full = full or f"{given} {family}".strip()
        persons.append({"family": family.strip(), "given": given.strip(), "full": full.strip()})
    return persons


def split_name(value: str) -> tuple[str, str, str]:
    value = strip_latex(value).strip()
    if "," in value:
        parts = [p.strip() for p in value.split(",") if p.strip()]
        family = parts[0]
        given = " ".join(parts[1:])
        return family, given, value
    toks = value.split()
    if not toks:
        return "", "", value
    if len(toks) == 1:
        return toks[0], "", value
    # assume "Given ... Family" for Western names without comma
    return toks[-1], " ".join(toks[:-1]), value


def normalize_entry(raw: dict, source_format: str, input_key: str) -> dict:
    fields = raw.get("fields", raw)
    title = str(fields.get("title") or raw.get("title") or "")
    authors_raw = fields.get("author") or fields.get("authors") or raw.get("authors") or []
    if isinstance(authors_raw, str) and source_format == "bibtex":
        authors_raw = authors_raw  # parse_authors handles "and"
    authors = parse_authors(authors_raw)
    year = first_year(fields.get("year") or raw.get("year") or "")
    journal = str(fields.get("journal") or fields.get("booktitle") or raw.get("journal") or "")
    doi = norm_doi(fields.get("doi") or raw.get("doi") or "")
    url = str(fields.get("url") or raw.get("url") or "")
    if doi and not url:
        url = f"https://doi.org/{doi}"
    volume = str(fields.get("volume") or raw.get("volume") or "")
    issue = str(fields.get("issue") or fields.get("number") or raw.get("issue") or "")
    pages = clean_pages(fields.get("pages") or raw.get("pages") or "")
    if not pages:
        sp = str(fields.get("pages_start") or raw.get("pages_start") or "")
        ep = str(fields.get("pages_end") or raw.get("pages_end") or "")
        pages = f"{sp}-{ep}" if sp or ep else ""
    entry_type = str(raw.get("entry_type") or fields.get("entry_type") or "misc").lower()
    if entry_type in ("article", "inproceedings"):
        entry_type = "article" if entry_type == "article" else "conference"

    title_key = norm_text(title)
    author_surnames = sorted({p["family"].lower() for p in authors if p.get("family")})
    author_year = "-".join(author_surnames) if author_surnames else ""
    journal_key = norm_text(journal)

    dedup = {}
    if doi:
        dedup["doi"] = doi
    if title_key:
        dedup["title"] = title_key
    if author_year and year:
        dedup["author_year"] = f"{author_year}|{year}"
        if journal_key:
            dedup["author_year_journal"] = f"{author_year}|{year}|{journal_key}"

    return {
        "id": f"{source_format}:{input_key}",
        "input_key": str(input_key),
        "source_format": source_format,
        "entry_type": entry_type,
        "title": title,
        "title_normalized": title_key,
        "authors": authors,
        "author_surnames": author_surnames,
        "year": year,
        "journal": journal,
        "journal_normalized": journal_key,
        "volume": volume,
        "issue": issue,
        "pages": pages,
        "doi": doi,
        "url": url,
        "abstract": str(fields.get("abstract") or raw.get("abstract") or "")[:2000],
        "raw": raw,
        "dedup_keys": dedup,
    }


# ---- CLI -------------------------------------------------------------------

def detect_format(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in (".bib", ".bibtex"):
        return "bibtex"
    if suffix in (".ris", ".endnote"):
        return "ris"
    if suffix == ".json":
        return "json"
    head = path.read_text(encoding="utf-8", errors="replace")[:400]
    if re.search(r"^@[a-z]+\s*[{(]", head, re.I | re.M):
        return "bibtex"
    if re.search(r"^TY\s{0,2}-\s", head, re.M):
        return "ris"
    return "json"


def load_records(path: Path) -> list[dict]:
    fmt = detect_format(path)
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if fmt == "bibtex":
        return [(e, "bibtex") for e in parse_bibtex(text)]
    if fmt == "ris":
        return [(e, "ris") for e in parse_ris(text)]
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        print(f"WARN: {path.name} has .json suffix but is not valid JSON: {exc}", file=sys.stderr)
        return []
    return [(e, "json") for e in parse_json(data)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", nargs="+", required=True, help="one or more .bib/.ris/.json library files")
    ap.add_argument("--out", required=True, help="output references_normalized.json path")
    args = ap.parse_args(argv)

    normalized, warnings = [], []
    for raw_path in args.input:
        path = Path(raw_path)
        if not path.is_file():
            warnings.append(f"missing input: {path}")
            continue
        for raw, fmt in load_records(path):
            if not isinstance(raw, dict):
                continue
            try:
                normalized.append(normalize_entry(raw, fmt, raw.get("key") or path.stem))
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"{path.name}: entry skipped ({type(exc).__name__}: {exc})")

    if not normalized and warnings and all(w.startswith("missing input") for w in warnings):
        out = {"entries": [], "warnings": warnings, "dedup_hints": []}
    else:
        out = {
            "entries": normalized,
            "warnings": warnings,
            "count": len(normalized),
            "dedup_hints": _build_dedup_hints(normalized),
        }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"bibparse: {len(normalized)} entries -> {out_path} ({len(warnings)} warnings)")
    return 0 if normalized else 1


def _build_dedup_hints(entries: list[dict]) -> list[dict]:
    """Candidate duplicate groups by DOI / normalized title / author+year+journal.

    This is a hint for the Agent, never an automatic merge: two different works by
    the same first-author surname in the same year are NOT merged by author_year alone.
    """
    groups: dict[str, list[str]] = {}
    for e in entries:
        for key, value in e.get("dedup_keys", {}).items():
            if value:
                groups.setdefault(f"{key}:{value}", []).append(e["id"])
    hints = []
    for key, ids in sorted(groups.items()):
        if len(set(ids)) > 1:
            hints.append({"dedup_key": key, "ids": sorted(set(ids)),
                          "confidence": "high" if key.startswith("doi") else "medium"})
    return hints


if __name__ == "__main__":
    raise SystemExit(main())
