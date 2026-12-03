#!/usr/bin/env python3
"""Normalize a literature library into ref records and grouping candidates.

This script never invents conclusions. It only reorganizes fields that are
already present in the input material, and proposes grouping candidates by the
dimensions that actually occur in the records. The final grouping, paraphrasing,
gap derivation and contribution mapping remain the Agent's semantic job and must
be checked against the original text.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True

REF_KEYS = ("title", "authors", "author", "year", "doi", "abstract", "conclusion",
            "summary", "finding", "limitation", "limitations")
DIM_FIELD_MAP = {
    "problem": ("问题设定", ("problem", "task", "research_question", "question", "setting")),
    "method": ("方法路线", ("method", "approach", "model", "technique", "pipeline")),
    "evaluation": ("数据与评价", ("evaluation", "dataset", "metrics", "benchmark", "evaluated_on")),
}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", s)


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return default


def first_nonempty(item: dict, keys: tuple[str, ...]):
    for k in keys:
        v = item.get(k)
        if v not in (None, "", [], {}):
            return v
    return None


def split_bib_entries(text: str) -> list[str]:
    """Very light BibTeX entry split; good enough for the common 'title/author/year/note' case."""
    entries, buf, depth = [], [], 0
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("@") and depth == 0 and buf:
            entries.append("\n".join(buf))
            buf = []
        buf.append(line)
        depth += stripped.count("{") - stripped.count("}")
        if depth == 0 and buf and stripped.endswith("}"):
            entries.append("\n".join(buf))
            buf = []
    if buf:
        entries.append("\n".join(buf))
    return [e for e in entries if e.strip().startswith("@")]


def parse_bib_entry(entry: str, idx: int, material_name: str) -> dict:
    citekey = ""
    m = re.match(r"\s*@\w+\s*\{([^,]+)", entry)
    if m:
        citekey = m.group(1).strip()
    fields = {}
    for fm in re.finditer(r"(\w+)\s*=\s*[{\"]([^}\"]*)[}\"]", entry, re.S):
        fields[fm.group(1).lower()] = fm.group(2).strip()
    return {
        "ref_id": citekey or f"{material_name}#b{idx + 1}",
        "title": fields.get("title", ""),
        "authors": fields.get("author", ""),
        "year": fields.get("year", ""),
        "doi": fields.get("doi", ""),
        "conclusion": fields.get("abstract") or fields.get("note") or "",
        "limitation": "",
        "applicability": "",
        "method": "",
        "problem": "",
        "evaluation": "",
        "raw": entry.strip(),
        "source_material": material_name,
    }


def split_text_entries(text: str) -> list[str]:
    """Split a markdown/txt literature library on headings or horizontal rules."""
    parts = re.split(r"(?m)^(?:#{2,4}\s+.+|\s*---\s*)$", text)
    out = []
    for p in parts:
        p = p.strip()
        if p:
            out.append(p)
    return out


def parse_text_entry(entry: str, idx: int, material_name: str) -> dict:
    first_line = entry.splitlines()[0].strip().lstrip("# ").strip() if entry else ""
    title = first_line[:200]
    year = ""
    m = re.search(r"\b(19|20)\d{2}\b", entry)
    if m:
        year = m.group(0)
    conclusion = entry.strip()
    return {
        "ref_id": f"{material_name}#r{idx + 1}",
        "title": title,
        "authors": "",
        "year": year,
        "doi": "",
        "conclusion": conclusion,
        "limitation": "",
        "applicability": "",
        "method": "",
        "problem": "",
        "evaluation": "",
        "raw": entry,
        "source_material": material_name,
    }


def extract_refs(material: dict) -> list[dict]:
    """Turn one ingested material record into normalized ref records."""
    name = material.get("name", "material")
    kind = material.get("kind", "text")
    refs: list[dict] = []
    if kind == "json":
        data = material.get("data")
        if isinstance(data, dict):
            bucket = next((data.get(k) for k in ("references", "papers", "items",
                                                 "literature", "related_work", "entries")
                           if isinstance(data.get(k), list)), None)
            data = bucket if bucket is not None else [data]
        if isinstance(data, list):
            for i, item in enumerate(data):
                if isinstance(item, dict):
                    ref_id = first_nonempty(item, ("id", "key", "ref_id", "citekey")) or f"{name}#r{i + 1}"
                    refs.append({
                        "ref_id": str(ref_id),
                        "title": item.get("title", ""),
                        "authors": first_nonempty(item, ("authors", "author")) or "",
                        "year": item.get("year", ""),
                        "doi": item.get("doi", ""),
                        "conclusion": first_nonempty(item, ("conclusion", "summary", "abstract", "finding")) or "",
                        "limitation": first_nonempty(item, ("limitation", "limitations")) or "",
                        "applicability": first_nonempty(item, ("applicability", "scope", "condition", "applicable_to")) or "",
                        "method": first_nonempty(item, ("method", "approach", "model", "technique")) or "",
                        "problem": first_nonempty(item, ("problem", "task", "research_question", "setting")) or "",
                        "evaluation": first_nonempty(item, ("evaluation", "dataset", "metrics", "benchmark")) or "",
                        "raw": json.dumps(item, ensure_ascii=False)[:800],
                        "source_material": name,
                    })
                elif isinstance(item, str):
                    refs.append(parse_text_entry(item, i, name))
    elif kind in ("bib",):
        for i, entry in enumerate(split_bib_entries(material.get("text", ""))):
            refs.append(parse_bib_entry(entry, i, name))
    else:
        entries = split_text_entries(material.get("text", ""))
        for i, entry in enumerate(entries):
            refs.append(parse_text_entry(entry, i, name))
    return refs


def group_candidates(refs: list[dict]) -> dict:
    """Propose grouping candidates only from fields that actually exist."""
    dimensions_present = []
    candidates = []
    for field, (dim_label, field_keys) in DIM_FIELD_MAP.items():
        groups: dict[str, list[str]] = {}
        for r in refs:
            value = str(r.get(field) or "").strip()
            if value:
                groups.setdefault(value, []).append(r["ref_id"])
        if groups:
            dimensions_present.append(dim_label)
            candidates.append({
                "dimension": dim_label,
                "groups": [
                    {"name": value, "ref_ids": ids,
                     "rationale": f"records sharing the same '{field}' field value"}
                    for value, ids in sorted(groups.items())
                ],
            })
    note = ("候选分组仅由字段名启发式生成。请 Agent 回到原文核对每条 ref 的结论、适用条件与局限，"
            "再在同一维度上归并/拆分/重命名；不得把字段名相同当作结论相同。")
    if not candidates:
        note = "未能从字段中识别出可自动分组的维度；请 Agent 通读文献库后按问题设定/方法路线/数据与评价手动分组。" + note
    return {"dimensions_present": dimensions_present, "candidates": candidates, "note": note}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--parse", default=None, help="path to work/parse.json")
    ap.add_argument("--out", default=None, help="output JSON path")
    args = ap.parse_args(argv)

    parse_path = Path(args.parse).resolve() if args.parse else None
    if parse_path is None or not parse_path.is_file():
        print("ERROR: missing work/parse.json (run main.py pass 1 first)", file=sys.stderr)
        return 1
    parsed = read_json(parse_path, {})
    material = parsed.get("material", [])
    refs: list[dict] = []
    for m in material:
        if m.get("role") == "literature" or m.get("kind") in ("json", "bib"):
            refs.extend(extract_refs(m))
    out = {"refs": refs, "grouping": group_candidates(refs),
           "counts": {"materials": len(material), "refs": len(refs)}}
    out_path = Path(args.out).resolve() if args.out else parse_path.parent / "related_work_candidates.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out_path} · refs={len(refs)} · dims={out['grouping']['dimensions_present']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
