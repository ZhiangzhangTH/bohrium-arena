#!/usr/bin/env python3
"""Extract citation markers and claim sentences from a manuscript (Markdown/TXT/JSON).

Writes citation_sites.json with:
  - style           numeric / author_year / footnote / unknown
  - paragraphs      paragraph inventory with stable ids
  - sentences       sentence inventory with stable ids (the Agent places citations here,
                    not at the paragraph tail)
  - markers         every in-text citation marker with its refs and enclosing sentence

No citation is inserted by this script. It only inventories what exists and gives the
Agent a sentence-level coordinate system so that "挂得对" (attach to the claim, not the
paragraph end) can be executed and checked deterministically.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

# numeric markers: [1] [1,2] [1, 2] [1-3] [1–3] [1、2] [1，2] [12]
NUM_MARKER = re.compile(
    r"\[\s*(\d+)\s*(?:(?:[-,，、–]\s*(\d+)\s*)*)\]"
)
# range like [1-3] or [1–3]: capture both ends
NUM_RANGE = re.compile(r"\[\s*(\d+)\s*[-–]\s*(\d+)\s*\]")
# plain comma/Chinese separator list
NUM_LIST = re.compile(r"\[\s*(\d+(?:\s*[,，、]\s*\d+)*)\s*\]")
# Markdown footnote refs [^1]
FOOTNOTE = re.compile(r"\[\^(\d+)\]")
# author-year: (Smith, 2020), (Smith et al., 2019), Smith (2020), (张, 2020)
AUTHOR_YEAR = re.compile(
    r"\(\s*([^()]{1,80}?)\s*,\s*(1[89]\d{2}|20\d{2}[a-z]?)\s*\)"
    r"|\b([A-Z\u4e00-\u9fff][A-Za-z\u4e00-\u9fff\-']{1,30})\s+\((1[89]\d{2}|20\d{2}[a-z]?)\)"
)

_SENT_SPLIT = re.compile(r"(?<=[。！？!?；;])\s*|(?<=[.])\s+(?=[A-Z0-9])|\n+")


def extract_text(path: Path) -> str:
    suffix = path.suffix.lower()
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if suffix == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return text
        if isinstance(data, str):
            return data
        if isinstance(data, dict):
            for key in ("text", "content", "manuscript", "body", "markdown", "全文", "正文"):
                value = data.get(key)
                if isinstance(value, str):
                    return value
            # paragraphs as list
            for key in ("paragraphs", "sections", "正文", "段落"):
                value = data.get(key)
                if isinstance(value, list):
                    chunks = []
                    for item in value:
                        if isinstance(item, str):
                            chunks.append(item)
                        elif isinstance(item, dict):
                            chunks.append(item.get("text") or item.get("content") or "")
                    return "\n\n".join(c for c in chunks if c)
        return json.dumps(data, ensure_ascii=False)
    return text


def _para_id(i: int) -> str:
    return f"p{i}"


def _sent_id(i: int) -> str:
    return f"s{i}"


def strip_markdown(text: str) -> str:
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)          # images
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)        # links
    text = re.sub(r"[*_~`#>]", "", text)                        # emphasis / fences / headers
    return text.strip()


def analyze(text: str) -> dict:
    paragraphs = [p for p in (strip_markdown(x) for x in text.split("\n")) if p]
    sentences: list[dict] = []
    markers: list[dict] = []
    styles: set[str] = set()

    para_records = []
    for pi, para in enumerate(paragraphs, 1):
        pid = _para_id(pi)
        para_records.append({"id": pid, "text": para, "char_length": len(para)})
        base = sum(len(x) + 1 for x in paragraphs[:pi - 1])
        for si, raw in enumerate(_SENT_SPLIT.split(para), 1):
            sent = raw.strip()
            if not sent:
                continue
            # approximate char offsets within the full source text
            char_start = base + para.find(sent)
            if char_start < base:
                char_start = base
            sid = _sent_id(len(sentences) + 1)
            sentences.append({"id": sid, "paragraph": pid, "text": sent,
                              "char_start": char_start, "char_end": char_start + len(sent)})

            # numeric range [1-3]
            for m in NUM_RANGE.finditer(sent):
                start, end = int(m.group(1)), int(m.group(2))
                refs = list(range(start, end + 1)) if end >= start else [start]
                markers.append(_mk(markers, sid, pid, m.group(0), refs, "numeric",
                                   m.start(), m.end(), sent))
                styles.add("numeric")
            # numeric lists [1,2] / [1、2]
            for m in NUM_LIST.finditer(sent):
                if NUM_RANGE.fullmatch(m.group(0)):
                    continue
                refs = [int(x) for x in re.split(r"[,，、]", m.group(1)) if x.strip().isdigit()]
                markers.append(_mk(markers, sid, pid, m.group(0), refs, "numeric",
                                   m.start(), m.end(), sent))
                styles.add("numeric")
            # footnotes [^1]
            for m in FOOTNOTE.finditer(sent):
                markers.append(_mk(markers, sid, pid, m.group(0), [int(m.group(1))],
                                   "footnote", m.start(), m.end(), sent))
                styles.add("footnote")
            # author-year
            for m in AUTHOR_YEAR.finditer(sent):
                if m.group(1) or m.group(2):
                    label, year = m.group(1), m.group(2)
                else:
                    label, year = m.group(3), m.group(4)
                if not label or not year:
                    continue
                markers.append(_mk(markers, sid, pid, m.group(0),
                                   [{"label": label.strip(), "year": year}], "author_year",
                                   m.start(), m.end(), sent))
                styles.add("author_year")

    style = "mixed" if len(styles) > 1 else (next(iter(styles)) if styles else "unknown")
    return {"status": "ok", "warnings": [], "style": style, "paragraphs": para_records, "sentences": sentences,
            "markers": markers, "counts": {"paragraphs": len(para_records),
                                           "sentences": len(sentences),
                                           "markers": len(markers)}}


def _mk(markers, sid, pid, marker_text, refs, style, start, end, sent):
    mk_id = f"m{len(markers) + 1}"
    return {"id": mk_id, "paragraph": pid, "sentence": sid, "marker": marker_text,
            "refs": refs, "style": style, "char_start": start, "char_end": end,
            "sentence_text": sent}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", nargs="+", required=True, help="one or more manuscript files")
    ap.add_argument("--out", required=True, help="output citation_sites.json path")
    args = ap.parse_args(argv)

    results = []
    for raw_path in args.input:
        path = Path(raw_path)
        if not path.is_file():
            continue
        text = extract_text(path)
        if not text.strip():
            continue
        doc = analyze(text)
        doc["path"] = str(path)
        doc["name"] = path.name
        results.append(doc)

    merged = results[0] if len(results) == 1 else _merge(results)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"cite_extract: {merged['counts']['sentences']} sentences, "
          f"{merged['counts']['markers']} markers -> {out_path}")
    return 0


def _merge(results: list[dict]) -> dict:
    style = "mixed"
    paragraphs, sentences, markers = [], [], []
    p_off = s_off = m_off = 0
    for doc in results:
        doc_p_off = p_off
        for p in doc["paragraphs"]:
            paragraphs.append({"id": f"p{p_off + int(p['id'][1:])}", "text": p["text"],
                               "file": doc["name"]})
        p_off += doc["counts"]["paragraphs"]
        doc_s_off = s_off
        for s in doc["sentences"]:
            local_p = int(s["paragraph"][1:])
            sentences.append({**s, "id": f"s{s_off + int(s['id'][1:])}",
                              "paragraph": f"p{doc_p_off + local_p}", "file": doc["name"]})
        s_off += doc["counts"]["sentences"]
        for m in doc["markers"]:
            local_p = int(m["paragraph"][1:])
            local_s = int(m["sentence"][1:])
            markers.append({**m, "id": f"m{m_off + int(m['id'][1:])}",
                            "paragraph": f"p{doc_p_off + local_p}",
                            "sentence": f"s{doc_s_off + local_s}",
                            "file": doc["name"]})
        m_off += doc["counts"]["markers"]
    return {"status": "ok" if results else "failed", "warnings": [] if results else ["no parseable manuscript"],
            "style": style, "paragraphs": paragraphs, "sentences": sentences,
            "markers": markers, "counts": {"paragraphs": len(paragraphs),
                                           "sentences": len(sentences),
                                           "markers": len(markers)}}


if __name__ == "__main__":
    raise SystemExit(main())
