#!/usr/bin/env python3
"""Normalize supplied literature records; never add bibliographic facts.

The output is a review aid, not evidence by itself. Every record retains its
material, locator and raw text so the Agent can verify claims against the input.
External metadata, when needed, must be supplied explicitly through
literature_overrides.json with verification URLs.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return default


def first(item: dict, keys):
    for key in keys:
        value = item.get(key)
        if value not in (None, "", [], {}):
            return value
    return ""


def text(value) -> str:
    if isinstance(value, list):
        return "; ".join(str(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value or "").strip()


def split_bib_entries(source: str) -> list[str]:
    entries, buf, depth = [], [], 0
    for line in source.splitlines():
        if line.lstrip().startswith("@") and depth == 0 and buf:
            entries.append("\n".join(buf))
            buf = []
        buf.append(line)
        depth += line.count("{") - line.count("}")
        if depth == 0 and buf and line.strip().endswith("}"):
            entries.append("\n".join(buf))
            buf = []
    if buf:
        entries.append("\n".join(buf))
    return [entry for entry in entries if entry.lstrip().startswith("@")]


def parse_bib(entry: str, index: int, material: str) -> dict:
    match = re.match(r"\s*@\w+\s*\{([^,]+)", entry)
    ref_id = match.group(1).strip() if match else f"{material}#bib{index + 1}"
    fields = {}
    for match in re.finditer(r"(?ms)^\s*(\w+)\s*=\s*[\{\"](.*?)[\}\"]\s*,?\s*$", entry):
        fields[match.group(1).lower()] = re.sub(r"\s+", " ", match.group(2)).strip()
    return {
        "ref_id": ref_id,
        "title": fields.get("title", ""),
        "authors": fields.get("author", ""),
        "year": fields.get("year", ""),
        "venue": fields.get("journal") or fields.get("booktitle") or fields.get("publisher") or "",
        "doi": fields.get("doi", ""),
        "url": fields.get("url", ""),
        "conclusion": fields.get("abstract") or fields.get("note") or "",
        "applicability": "",
        "limitation": "",
        "problem": "",
        "method": "",
        "evaluation": "",
        "metadata_verification": "source_only",
        "metadata_sources": [material],
        "source_material": material,
        "source_id": f"{material}#bib{index + 1}",
        "raw": entry.strip(),
    }


def parse_labeled_text(entry: str, index: int, material: str) -> dict:
    labels = {}
    for line in entry.splitlines():
        match = re.match(r"\s*(?:[-*]\s*)?(title|authors?|year|venue|journal|booktitle|doi|url|method|problem|evaluation|conclusion|summary|limitation|applicability)\s*[:：]\s*(.+)", line, re.I)
        if match:
            labels[match.group(1).lower()] = match.group(2).strip()
    first_line = next((line.strip().lstrip("# ") for line in entry.splitlines() if line.strip()), "")
    year = labels.get("year", "")
    if not year:
        match = re.search(r"\b(?:19|20)\d{2}\b", entry)
        year = match.group(0) if match else ""
    return {
        "ref_id": labels.get("id", "") or f"{material}#text{index + 1}",
        "title": labels.get("title", "") or first_line[:300],
        "authors": labels.get("authors") or labels.get("author") or "",
        "year": year,
        "venue": labels.get("venue") or labels.get("journal") or labels.get("booktitle") or "",
        "doi": labels.get("doi", ""),
        "url": labels.get("url", ""),
        "conclusion": labels.get("conclusion") or labels.get("summary") or entry.strip(),
        "applicability": labels.get("applicability", ""),
        "limitation": labels.get("limitation", ""),
        "problem": labels.get("problem", ""),
        "method": labels.get("method", ""),
        "evaluation": labels.get("evaluation", ""),
        "metadata_verification": "source_only",
        "metadata_sources": [material],
        "source_material": material,
        "source_id": f"{material}#text{index + 1}",
        "raw": entry.strip(),
    }


def from_json(item: dict, index: int, material: str) -> dict:
    ref_id = first(item, ("ref_id", "id", "key", "citekey")) or f"{material}#json{index + 1}"
    record = {
        "ref_id": str(ref_id),
        "title": text(item.get("title")),
        "authors": text(first(item, ("authors", "author"))),
        "year": text(item.get("year")),
        "venue": text(first(item, ("venue", "journal", "booktitle", "conference", "publisher", "source"))),
        "doi": text(item.get("doi")),
        "url": text(item.get("url")),
        "conclusion": text(first(item, ("conclusion", "finding", "summary", "abstract"))),
        "applicability": text(first(item, ("applicability", "scope", "condition", "applicable_to"))),
        "limitation": text(first(item, ("limitation", "limitations"))),
        "problem": text(first(item, ("problem", "task", "research_question", "setting"))),
        "method": text(first(item, ("method", "approach", "model", "technique", "pipeline"))),
        "evaluation": text(first(item, ("evaluation", "dataset", "metrics", "benchmark"))),
        "metadata_verification": text(item.get("metadata_verification")) or "source_only",
        "metadata_sources": item.get("metadata_sources") or [material],
        "source_material": material,
        "source_id": text(item.get("source_id")) or f"{material}#json{index + 1}",
        "raw": json.dumps(item, ensure_ascii=False),
    }
    return record


def parse_ris(entry: str, index: int, material: str) -> dict:
    fields = {}
    for line in entry.splitlines():
        match = re.match(r"^([A-Z0-9]{2})\s{2}-\s?(.*)$", line)
        if match:
            fields.setdefault(match.group(1), []).append(match.group(2).strip())
    year_value = (fields.get("PY") or fields.get("Y1") or [""])[0]
    year_match = re.search(r"(?:19|20)\d{2}", year_value)
    item = {"ref_id": (fields.get("ID") or [f"{material}#ris{index + 1}"])[0],
            "title": " ".join(fields.get("TI") or fields.get("T1") or []),
            "authors": fields.get("AU") or fields.get("A1") or [],
            "year": year_match.group(0) if year_match else year_value,
            "venue": (fields.get("JO") or fields.get("JF") or fields.get("T2") or [""])[0],
            "doi": (fields.get("DO") or [""])[0], "url": (fields.get("UR") or [""])[0],
            "conclusion": " ".join(fields.get("AB") or fields.get("N2") or [])}
    record = from_json(item, index, material)
    record.update({"source_id": f"{material}#ris{index + 1}", "raw": entry.strip()})
    return record


def extract_refs(material: dict) -> list[dict]:
    name = material.get("name", "material")
    kind = material.get("kind", "text")
    refs = []
    if kind == "json":
        data = material.get("data")
        if isinstance(data, dict):
            bucket = next((data.get(key) for key in ("references", "papers", "items", "literature", "related_work", "entries") if isinstance(data.get(key), list)), None)
            data = bucket if bucket is not None else [data]
        if isinstance(data, list):
            for index, item in enumerate(data):
                if isinstance(item, dict):
                    refs.append(from_json(item, index, name))
                elif isinstance(item, str):
                    refs.append(parse_labeled_text(item, index, name))
    elif kind == "bib":
        refs = [parse_bib(entry, index, name) for index, entry in enumerate(split_bib_entries(material.get("text", "")))]
    elif kind == "ris":
        entries = [part for part in re.split(r"(?m)(?=^TY\s{2}-)", material.get("text", "")) if part.strip()]
        refs = [parse_ris(entry, index, name) for index, entry in enumerate(entries)]
    elif kind == "csv" and material.get("role") == "literature":
        refs = [from_json(item, index, name) for index, item in enumerate(csv.DictReader(material.get("text", "").splitlines()))]
    elif material.get("role") == "literature":
        entries = [part.strip() for part in re.split(r"(?m)^(?=#{2,4}\s+)|^\s*---\s*$", material.get("text", "")) if part.strip()]
        refs = [parse_labeled_text(entry, index, name) for index, entry in enumerate(entries)]
    return refs


def group_candidates(refs: list[dict]) -> dict:
    candidates = []
    for field, label in (("problem", "问题设定"), ("method", "方法路线"), ("evaluation", "数据与评价")):
        groups = {}
        for ref in refs:
            value = text(ref.get(field))
            if value:
                groups.setdefault(value, []).append(ref["ref_id"])
        if groups:
            candidates.append({"dimension": label, "groups": [
                {"name": value, "ref_ids": ids, "rationale": f"shared supplied {field} field; semantic review required"}
                for value, ids in sorted(groups.items())]})
    return {"candidates": candidates, "note": "候选仅重排已给字段；Agent 必须核对原文后按路线比较，不得把候选当作结论。"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parse", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    parse_path = Path(args.parse).resolve()
    if not parse_path.is_file():
        print("ERROR: parse.json not found", file=sys.stderr)
        return 2
    parsed = read_json(parse_path, {})
    refs = []
    for material in parsed.get("material", []):
        if material.get("parsed") and (material.get("role") == "literature" or material.get("kind") in ("bib", "ris")):
            refs.extend(extract_refs(material))
    # Duplicate citekeys are ambiguous, not silently overwritten.
    seen, unique = set(), []
    for ref in refs:
        if ref["ref_id"] in seen:
            ref["ref_id"] = f"{ref['ref_id']}@{ref['source_id']}"
            ref["metadata_verification"] = "unverified_duplicate_id"
        seen.add(ref["ref_id"])
        unique.append(ref)
    output = {"refs": unique, "grouping": group_candidates(unique),
              "counts": {"materials": len(parsed.get("material", [])), "refs": len(unique)}}
    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out_path} · refs={len(unique)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
