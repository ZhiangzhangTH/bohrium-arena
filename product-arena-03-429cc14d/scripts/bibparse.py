#!/usr/bin/env python3
"""Deterministic offline BibTeX/RIS/JSON parser and normalizer.

No network requests or fuzzy title merging are performed. Output entry order is
input-path order followed by record order. Exit codes: 0=ok, 1=failed,
2=partial (some inputs/records failed).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True


def strip_latex(value: str) -> str:
    value = str(value or "")
    replacements = {r"\&": "&", r"\_": "_", r"\%": "%", r"\#": "#", r"\$": "$"}
    for old, new in replacements.items():
        value = value.replace(old, new)
    value = re.sub(r"\\(?:emph|textit|textbf|mathrm|text|mbox)\s*", "", value)
    value = re.sub(r"\\[a-zA-Z]+\s*", "", value)
    return "".join(ch for ch in value if ch not in "{}$").strip()


def norm_text(value) -> str:
    value = unicodedata.normalize("NFKC", strip_latex(str(value or ""))).lower()
    value = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def norm_doi(value) -> str:
    value = str(value or "").strip().lower().rstrip(".")
    value = re.sub(r"^(?:doi:\s*)?(?:https?://)?(?:dx\.)?doi\.org/", "", value)
    value = re.sub(r"^doi:\s*", "", value)
    return value.strip()


def first_year(value) -> str:
    match = re.search(r"(?:1[89]\d{2}|20\d{2})", str(value or ""))
    return match.group(0) if match else ""


def clean_pages(value) -> str:
    return re.sub(r"\s+", "", str(value or "")).replace("--", "-").replace("–", "-").replace("—", "-")


def strip_outer(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and ((value[0] == "{" and value[-1] == "}") or (value[0] == '"' and value[-1] == '"')):
        value = value[1:-1]
    return strip_latex(value).strip()


def split_top_level(text: str, sep: str = ",") -> list[str]:
    parts, current, depth, quoted, escaped = [], [], 0, False, False
    for ch in text:
        if escaped:
            current.append(ch)
            escaped = False
            continue
        if ch == "\\":
            current.append(ch)
            escaped = True
            continue
        if ch == '"' and depth == 0:
            quoted = not quoted
        if not quoted:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth = max(0, depth - 1)
            elif ch == sep and depth == 0:
                parts.append("".join(current))
                current = []
                continue
        current.append(ch)
    parts.append("".join(current))
    return parts


def matching_delimiter(text: str, open_pos: int, open_ch: str, close_ch: str) -> int:
    depth, quoted, escaped = 0, False, False
    for pos in range(open_pos, len(text)):
        ch = text[pos]
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == '"':
            quoted = not quoted
        if quoted and open_ch == "{":
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return pos
    return -1


def parse_bibtex(text: str) -> tuple[list[dict], list[str]]:
    entries, warnings = [], []
    pos = 0
    while True:
        at = text.find("@", pos)
        if at < 0:
            break
        match = re.match(r"@\s*([A-Za-z]+)\s*([{(])", text[at:])
        if not match:
            warnings.append(f"invalid BibTeX entry header near character {at}")
            pos = at + 1
            continue
        entry_type = match.group(1).lower()
        open_ch = match.group(2)
        close_ch = "}" if open_ch == "{" else ")"
        open_pos = at + match.end() - 1
        close_pos = matching_delimiter(text, open_pos, open_ch, close_ch)
        if close_pos < 0:
            warnings.append(f"unclosed {entry_type} entry near character {at}")
            break
        body = text[open_pos + 1:close_pos]
        pos = close_pos + 1
        if entry_type in {"comment", "string", "preamble"}:
            continue
        key_part, comma, field_part = body.partition(",")
        if not comma:
            warnings.append(f"entry {key_part.strip() or at} has no fields")
            continue
        fields = {}
        for chunk in split_top_level(field_part):
            if "=" not in chunk:
                if chunk.strip():
                    warnings.append(f"entry {key_part.strip()}: ignored malformed field {chunk.strip()[:40]}")
                continue
            name, _, value = chunk.partition("=")
            name = name.strip().lower()
            if not name:
                continue
            # Preserve deterministic content even when concatenation is used.
            value = " ".join(strip_outer(part) for part in split_top_level(value, "#") if part.strip())
            fields[name] = value
        entries.append({"entry_type": entry_type, "key": strip_outer(key_part), "fields": fields})
    return entries, warnings


RIS_ALIASES = {
    "TY": "type", "TI": "title", "T1": "title", "CT": "title",
    "AU": "author", "A1": "author", "A2": "author", "PY": "year", "Y1": "year", "DA": "year",
    "JO": "journal", "JF": "journal", "JA": "journal", "T2": "journal",
    "VL": "volume", "IS": "issue", "SP": "pages_start", "EP": "pages_end",
    "DO": "doi", "UR": "url", "L1": "url", "L2": "url", "AB": "abstract",
    "PB": "publisher", "CY": "address", "SN": "issn", "ID": "id",
}
RIS_TYPE = {"JOUR": "article", "CONF": "conference", "CPAPER": "conference", "BOOK": "book",
            "CHAP": "book_section", "THES": "thesis", "RPRT": "report", "ELEC": "web",
            "GEN": "misc", "STAND": "standard", "PAT": "patent", "MPCT": "patent", "DATA": "dataset"}


def parse_ris(text: str) -> tuple[list[dict], list[str]]:
    entries, current, warnings, last_field = [], {}, [], None
    started = False
    for line_no, line in enumerate(text.splitlines(), 1):
        match = re.match(r"^([A-Z][A-Z0-9])\s*-\s?(.*)$", line)
        if not match:
            if line.strip() and started and last_field:
                continuation = line.strip()
                if last_field == "author":
                    if current.get("authors"):
                        current["authors"][-1] += " " + continuation
                else:
                    current[last_field] = str(current.get(last_field, "")) + " " + continuation
            elif line.strip():
                warnings.append(f"RIS line {line_no} ignored: invalid tag")
            continue
        tag, value = match.group(1), match.group(2).strip()
        if tag == "TY":
            if current:
                warnings.append(f"RIS line {line_no}: new record before ER; previous record retained")
                entries.append(current)
            current, started, last_field = {}, True, None
        if tag == "ER":
            if current:
                entries.append(current)
            current, started, last_field = {}, False, None
            continue
        if tag not in RIS_ALIASES:
            last_field = None
            continue
        if not started:
            warnings.append(f"RIS line {line_no}: field before TY ignored")
            continue
        field = RIS_ALIASES[tag]
        last_field = field
        if field == "author":
            current.setdefault("authors", []).append(value)
        elif field == "title":
            current["title"] = (current.get("title", "") + " " + value).strip()
        else:
            current[field] = value
    if current:
        warnings.append("RIS final record missing ER; record retained with partial status")
        entries.append(current)
    for entry in entries:
        entry["entry_type"] = RIS_TYPE.get(str(entry.pop("type", "GEN")).upper(), "misc")
        entry["key"] = entry.get("id", "")
    return entries, warnings


FIELD_ALIASES = {
    "title": ("title", "ti", "name", "题名", "标题"),
    "journal": ("journal", "journaltitle", "journal_name", "booktitle", "container", "source", "publication", "periodical", "刊名", "期刊", "出处"),
    "authors": ("authors", "author", "creators", "creator", "作者"),
    "year": ("year", "date", "pubdate", "published", "publication_year", "年份", "出版年"),
    "volume": ("volume", "vol", "卷"), "issue": ("issue", "number", "no", "期", "编号"),
    "pages": ("pages", "page", "spage", "页码", "起止页"), "doi": ("doi",),
    "url": ("url", "link", "uri", "链接"), "abstract": ("abstract", "summary", "摘要"),
    "publisher": ("publisher", "出版者"), "address": ("address", "place", "出版地"),
}


def _get(raw: dict, names):
    lowered = {str(k).lower(): v for k, v in raw.items()}
    for name in names:
        if name.lower() in lowered:
            return lowered[name.lower()]
    return None


def looks_like_record(raw: dict) -> bool:
    keys = {str(k).lower() for k in raw}
    return bool({"title", "doi", "journal", "booktitle", "authors", "author", "year", "pages", "volume", "题名", "作者"} & keys)


def parse_json(data) -> list[dict]:
    if isinstance(data, dict):
        for key in ("entries", "references", "records", "items", "bibliography"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            data = [data] if looks_like_record(data) else []
    if not isinstance(data, list):
        return []
    entries = []
    for index, raw in enumerate(data):
        if not isinstance(raw, dict) or not looks_like_record(raw):
            continue
        rec = {field: value for field, names in FIELD_ALIASES.items() if (value := _get(raw, names)) is not None}
        rec["key"] = str(_get(raw, ("key", "id", "citekey", "citation_key")) or f"json{index + 1}")
        rec["entry_type"] = str(_get(raw, ("type", "entry_type", "doctype", "文献类型")) or "misc").lower()
        # Keep author strings intact; parse_authors deterministically handles "and"/semicolons.
        entries.append(rec)
    return entries


def split_name(value: str) -> tuple[str, str, str]:
    value = strip_latex(value)
    if "," in value:
        parts = [p.strip() for p in value.split(",") if p.strip()]
        return parts[0], " ".join(parts[1:]), value
    if re.search(r"[\u4e00-\u9fff]", value) and len(value.replace(" ", "")) <= 4:
        compact = value.replace(" ", "")
        return compact[:1], compact[1:], compact
    tokens = value.split()
    if len(tokens) <= 1:
        return (tokens[0] if tokens else ""), "", value
    return tokens[-1], " ".join(tokens[:-1]), value


def parse_authors(value) -> list[dict]:
    if isinstance(value, dict):
        items = [value]
    elif isinstance(value, list):
        items = value
    elif isinstance(value, str):
        items = [x.strip() for x in re.sub(r"\s+and\s+", ";", strip_latex(value), flags=re.I).split(";") if x.strip()]
    else:
        return []
    people = []
    for item in items:
        if isinstance(item, dict):
            family = str(item.get("family") or item.get("last") or item.get("surname") or "")
            given = str(item.get("given") or item.get("first") or item.get("forename") or "")
            full = str(item.get("name") or item.get("full") or "") or f"{given} {family}".strip()
            if full and not family and not given:
                family, given, full = split_name(full)
        elif isinstance(item, str):
            family, given, full = split_name(item)
        else:
            continue
        if full or family:
            people.append({"family": family.strip(), "given": given.strip(), "full": full.strip()})
    return people


def normalize_entry(raw: dict, source_format: str, input_key: str, locator: str = "") -> dict:
    fields = raw.get("fields", raw)
    title = str(fields.get("title") or raw.get("title") or "").strip()
    authors = parse_authors(fields.get("author") or fields.get("authors") or raw.get("authors") or [])
    year = first_year(fields.get("year") or raw.get("year"))
    journal = str(fields.get("journal") or fields.get("booktitle") or raw.get("journal") or "").strip()
    doi = norm_doi(fields.get("doi") or raw.get("doi"))
    url = str(fields.get("url") or raw.get("url") or "").strip()
    volume = str(fields.get("volume") or raw.get("volume") or "").strip()
    issue = str(fields.get("issue") or fields.get("number") or raw.get("issue") or "").strip()
    pages = clean_pages(fields.get("pages") or raw.get("pages"))
    if not pages:
        start, end = clean_pages(fields.get("pages_start")), clean_pages(fields.get("pages_end"))
        pages = f"{start}-{end}" if start or end else ""
    entry_type = str(raw.get("entry_type") or fields.get("entry_type") or "misc").lower()
    entry_type = {"inproceedings": "conference", "proceedings": "conference", "phdthesis": "thesis", "mastersthesis": "thesis"}.get(entry_type, entry_type)
    title_key = norm_text(title)
    surnames = [p["family"].lower() for p in authors if p.get("family")]
    journal_key = norm_text(journal)
    keys = {}
    if doi:
        keys["doi"] = doi
    if title_key:
        keys["title"] = title_key
    if surnames and year and journal_key:
        keys["author_year_journal"] = f"{'|'.join(surnames)}|{year}|{journal_key}"
    return {
        "id": f"{source_format}:{input_key}", "input_key": str(input_key), "source_locator": locator,
        "source_format": source_format, "entry_type": entry_type, "title": title,
        "title_normalized": title_key, "authors": authors, "author_surnames": sorted(set(surnames)),
        "year": year, "journal": journal, "journal_normalized": journal_key,
        "volume": volume, "issue": issue, "pages": pages, "doi": doi, "url": url,
        "publisher": str(fields.get("publisher") or fields.get("school") or fields.get("institution") or raw.get("publisher") or ""),
        "address": str(fields.get("address") or raw.get("address") or ""),
        "abstract": str(fields.get("abstract") or raw.get("abstract") or "")[:2000],
        "raw": raw, "dedup_keys": keys,
    }


def load_records(path: Path) -> tuple[list[dict], list[str]]:
    text = path.read_text(encoding="utf-8-sig")
    suffix = path.suffix.lower()
    if suffix in {".bib", ".bibtex"}:
        raw_entries, warnings = parse_bibtex(text)
        fmt = "bibtex"
    elif suffix in {".ris", ".endnote"}:
        raw_entries, warnings = parse_ris(text)
        fmt = "ris"
    elif suffix == ".json":
        raw_entries, fmt = parse_json(json.loads(text)), "json"
        warnings = [] if raw_entries else ["JSON contained no recognizable reference records"]
    else:
        raise ValueError(f"unsupported library suffix: {suffix}")
    records = []
    for index, raw in enumerate(raw_entries, 1):
        raw_key = str(raw.get("key") or f"record{index}")
        unique_key = f"{path.stem}:{index}:{raw_key}"
        records.append(normalize_entry(raw, fmt, unique_key, f"{path.name}#record{index}"))
    return records, warnings


def build_dedup_hints(entries: list[dict]) -> list[dict]:
    groups = {}
    for entry in entries:
        for kind, value in entry.get("dedup_keys", {}).items():
            groups.setdefault(f"{kind}:{value}", []).append(entry["id"])
    return [{"dedup_key": key, "ids": sorted(set(ids)), "decision": "candidate_only"}
            for key, ids in sorted(groups.items()) if len(set(ids)) > 1]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", nargs="+", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    entries, warnings, file_records = [], [], []
    for raw_path in sorted(args.input):
        path = Path(raw_path)
        try:
            loaded, file_warnings = load_records(path)
            entries.extend(loaded)
            warnings.extend(f"{path.name}: {w}" for w in file_warnings)
            file_records.append({"path": str(path), "status": "partial" if file_warnings else "ok", "entries": len(loaded), "warnings": file_warnings})
        except Exception as exc:
            warnings.append(f"{path.name}: {type(exc).__name__}: {exc}")
            file_records.append({"path": str(path), "status": "failed", "entries": 0, "error": str(exc)})
    ok_files = sum(f["status"] == "ok" for f in file_records)
    partial_files = sum(f["status"] == "partial" for f in file_records)
    status = "failed" if not entries else ("partial" if warnings or partial_files or ok_files != len(file_records) else "ok")
    out = {"schema": "citation-manager/normalized-references/2.0", "status": status,
           "entries": entries, "count": len(entries), "warnings": warnings, "files": file_records,
           "dedup_hints": build_dedup_hints(entries),
           "verification_scope": "offline_parse_only_no_external_metadata_verification"}
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"bibparse: status={status}; entries={len(entries)}; warnings={len(warnings)}")
    return 0 if status == "ok" else (2 if status == "partial" else 1)


if __name__ == "__main__":
    raise SystemExit(main())
