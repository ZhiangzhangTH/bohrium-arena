#!/usr/bin/env python3
"""Retrieve evidence passages for a question, with page and bbox anchors.

A small BM25 index over parsed blocks and table rows.  The agent uses it to
answer questions about a paper without reading a spliced, linearised text.

    python find_evidence.py --document out/document.json --query "learning rate schedule" -k 5
"""
from __future__ import annotations

import argparse
import json
import sys

sys.dont_write_bytecode = True  # keep the skill directory free of __pycache__ (sandbox rejects non-text files)
import math
import re
from collections import Counter
from pathlib import Path

TOKEN_RE = re.compile(r"[\w\u4e00-\u9fff]+", re.UNICODE)


def tokenize(text: str) -> list[str]:
    out = []
    for tok in TOKEN_RE.findall((text or "").lower()):
        out.append(tok)
        if re.search(r"[\u4e00-\u9fff]", tok) and len(tok) > 2:
            # character bigrams give Chinese queries a usable recall floor
            out.extend(tok[i : i + 2] for i in range(len(tok) - 1))
    return out


class BM25:
    def __init__(self, docs: list[dict], k1: float = 1.4, b: float = 0.75):
        self.docs = docs
        self.k1, self.b = k1, b
        self.tfs = [Counter(tokenize(d["text"])) for d in docs]
        self.lengths = [sum(tf.values()) for tf in self.tfs]
        self.avg = sum(self.lengths) / max(len(self.lengths), 1)
        df = Counter()
        for tf in self.tfs:
            df.update(tf.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def search(self, query: str, k: int = 5) -> list[dict]:
        q = tokenize(query)
        scored = []
        for i, tf in enumerate(self.tfs):
            s = 0.0
            for term in q:
                if term not in tf:
                    continue
                f = tf[term]
                s += self.idf.get(term, 0) * f * (self.k1 + 1) / (
                    f + self.k1 * (1 - self.b + self.b * self.lengths[i] / self.avg)
                )
            if s > 0:
                scored.append((s, i))
        scored.sort(reverse=True)
        return [dict(self.docs[i], score=round(s, 3)) for s, i in scored[:k]]


def build_docs(document: dict) -> list[dict]:
    docs = []
    for b in document.get("blocks", []):
        if b.get("type") in ("title", "authors"):
            continue
        docs.append(
            {
                "source_id": b["id"],
                "kind": b.get("type", "body"),
                "page": b["page"],
                "bbox": b["bbox"],
                "section": b.get("section", ""),
                "text": b.get("text", ""),
            }
        )
    for t in document.get("tables", []):
        rows = t.get("markdown", "").splitlines()
        for i, row in enumerate(rows[2:], start=1):
            if row.strip("| "):
                docs.append(
                    {
                        "source_id": f"{t['id']}#row{i}",
                        "kind": "table_row",
                        "page": t["page"],
                        "bbox": t["bbox"],
                        "section": t.get("caption", ""),
                        "text": row.strip("| ").replace("|", " "),
                    }
                )
    return docs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--document", required=True)
    ap.add_argument("--query", required=True)
    ap.add_argument("-k", type=int, default=5)
    args = ap.parse_args(argv)

    doc = json.loads(Path(args.document).read_text(encoding="utf-8"))
    docs = build_docs(doc)
    if not docs:
        print(json.dumps({"query": args.query, "results": [], "note": "no text blocks"}, ensure_ascii=False, indent=1))
        return 1
    results = BM25(docs).search(args.query, args.k)
    payload = {
        "query": args.query,
        "results": [
            {
                "source_id": r["source_id"],
                "page": r["page"],
                "bbox": r["bbox"],
                "kind": r["kind"],
                "section": r["section"],
                "score": r["score"],
                "text": r["text"][:700],
            }
            for r in results
        ],
        "note": "answers must quote these passages; use verify.py --quote to confirm the wording",
    }
    print(json.dumps(payload, ensure_ascii=False, indent=1))
    return 0 if results else 1


if __name__ == "__main__":
    raise SystemExit(main())
