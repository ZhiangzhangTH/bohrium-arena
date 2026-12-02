#!/usr/bin/env python3
"""Build and export the literature knowledge graph.

Canonical machine artifact is graph.json. This module also emits:
  - graph.graphml (editable/importable GraphML)
  - graph.md      (readable Markdown: nodes / edges / queries)
  - graph.docx    (editable DOCX via build_docx.py)

It never invents entities or edges: everything comes from the agent-supplied
contract values, and every anchor is expected to carry source_id + paragraph_id
+ quote (JATS paragraph IDs, not PDF page numbers).
"""
from __future__ import annotations

import argparse
import json
import sys
import unicodedata
import re
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

GRAPH_SCHEMA = "literature-kg/graph/1.0"


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    s = s.replace("\u00ad", "-")
    return re.sub(r"\s+", " ", s).strip()


def _first(items, key, default=""):
    for it in items or []:
        if isinstance(it, dict) and it.get(key):
            return str(it.get(key))
    return default


def build_graph(entities: list, relations: list, source_bindings: list,
                merge_records: list, papers: list | None = None) -> dict:
    nodes = [dict(e) for e in (entities or []) if isinstance(e, dict)]
    edges = [dict(r) for r in (relations or []) if isinstance(r, dict)]
    node_ids = {n.get("id") for n in nodes if n.get("id")}
    dangling = []
    for e in edges:
        for role in ("subject", "object"):
            if e.get(role) and e.get(role) not in node_ids:
                dangling.append({"edge": e.get("id"), "role": role, "missing": e.get(role)})
    graph = {
        "schema": GRAPH_SCHEMA,
        "meta": {
            "node_count": len(nodes),
            "edge_count": len(edges),
            "papers": papers or [],
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "dangling_edge_refs": dangling,
        },
        "nodes": nodes,
        "edges": edges,
        "source_bindings": list(source_bindings or []),
        "merge_conflict_records": list(merge_records or []),
    }
    return graph


def export_graphml(graph: dict, out: Path) -> None:
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    lines = ['<?xml version="1.0" encoding="UTF-8"?>']
    lines.append('<graphml xmlns="http://graphml.graphdrawing.org/xmlns">')
    keys = [
        ("d0", "node", "canonical", "string"),
        ("d1", "node", "type", "string"),
        ("d2", "node", "source_id", "string"),
        ("d3", "node", "paragraph_id", "string"),
        ("d4", "node", "aliases", "string"),
        ("e0", "edge", "type", "string"),
        ("e1", "edge", "condition", "string"),
        ("e2", "edge", "source_id", "string"),
        ("e3", "edge", "paragraph_id", "string"),
        ("e4", "edge", "strength", "string"),
    ]
    for kid, scope, name, kind in keys:
        lines.append(f'  <key id="{kid}" for="{scope}" attr.name="{name}" attr.type="{kind}"/>')
    lines.append('  <graph id="G" edgedefault="directed">')
    for n in nodes:
        nid = escape(str(n.get("id", "")))
        lines.append(f'    <node id="{nid}">')
        data = [
            ("d0", n.get("canonical", "")),
            ("d1", n.get("type", "")),
            ("d2", n.get("source_id", "")),
            ("d3", n.get("paragraph_id", "")),
            ("d4", "; ".join(n.get("aliases") or [])),
        ]
        for key, value in data:
            lines.append(f'      <data key="{key}">{escape(str(value))}</data>')
        lines.append('    </node>')
    for e in edges:
        eid = escape(str(e.get("id", "")))
        lines.append(f'    <edge id="{eid}" source="{escape(str(e.get("subject", "")))}" target="{escape(str(e.get("object", "")))}">')
        ev = (e.get("evidence") or [{}])
        ev0 = ev[0] if isinstance(ev[0], dict) else {}
        data = [
            ("e0", e.get("type", "")),
            ("e1", e.get("condition", "")),
            ("e2", ev0.get("source_id", "")),
            ("e3", ev0.get("paragraph_id", "")),
            ("e4", ev0.get("strength", "")),
        ]
        for key, value in data:
            lines.append(f'      <data key="{key}">{escape(str(value))}</data>')
        lines.append('    </edge>')
    lines.append('  </graph>')
    lines.append('</graphml>')
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _node_label(graph: dict, node_id: str) -> str:
    for n in graph.get("nodes", []):
        if n.get("id") == node_id:
            return str(n.get("canonical") or node_id)
    return str(node_id)


def export_markdown(graph: dict, queries: list, out: Path) -> None:
    L: list[str] = []
    meta = graph.get("meta", {})
    L.append(f"# 文献知识图谱（可读导出）")
    L.append("")
    L.append(f"- 节点数：{meta.get('node_count', len(graph.get('nodes', [])))}")
    L.append(f"- 边数：{meta.get('edge_count', len(graph.get('edges', [])))}")
    L.append(f"- 生成时间：{meta.get('generated_at', '')}")
    papers = meta.get("papers") or []
    if papers:
        L.append("- 论文：")
        for p in papers:
            title = p.get("title") or p.get("source_id") or ""
            L.append(f"  - `{p.get('source_id', '')}` {title}（DOI: {p.get('doi', '未提供')}）")
    L.append("")
    L.append("## 节点（entities）")
    L.append("")
    L.append("| id | canonical | type | source_id | paragraph_id | aliases | quote |")
    L.append("|---|---|---|---|---|---|---|")
    for n in graph.get("nodes", []):
        q = (n.get("quote") or "").replace("|", "\\|")
        L.append(f"| {n.get('id','')} | {n.get('canonical','')} | {n.get('type','')} | "
                 f"{n.get('source_id','')} | {n.get('paragraph_id','')} | "
                 f"{'; '.join(n.get('aliases') or [])} | {q} |")
    L.append("")
    L.append("## 边（relations）")
    L.append("")
    L.append("| id | subject | type | object | condition | evidence(source_id/paragraph_id/quote) |")
    L.append("|---|---|---|---|---|---|")
    for e in graph.get("edges", []):
        ev_parts = []
        for x in (e.get("evidence") or []):
            if isinstance(x, dict):
                ev_parts.append(f"{x.get('source_id','')}/{x.get('paragraph_id','')}/"
                                f"{str(x.get('quote','')).replace('|', '/')}")
        ev = "; ".join(ev_parts)
        cond = str(e.get("condition", "")).replace("|", "/")
        L.append(f"| {e.get('id','')} | {_node_label(graph, e.get('subject',''))} | {e.get('type','')} | "
                 f"{_node_label(graph, e.get('object',''))} | {cond} | {ev} |")
    L.append("")
    L.append("## 跨篇合并与冲突（merge_conflict_records）")
    L.append("")
    for m in graph.get("merge_conflict_records", []):
        L.append(f"- `{m.get('id','')}` kind={m.get('kind','')} decision={m.get('decision','')} "
                 f"entity_ids={m.get('entity_ids', [])}")
        if m.get("basis"):
            L.append(f"  - 依据：{m.get('basis')}")
        if m.get("notes"):
            L.append(f"  - 说明：{m.get('notes')}")
    L.append("")
    L.append("## 查询（queries）")
    L.append("")
    for q in queries or []:
        res = q.get("result") or {}
        L.append(f"### {q.get('id','')}：{q.get('query','')}")
        L.append(f"- 类型：{q.get('type','')}；状态：{res.get('status','未执行')}")
        sub = res.get("subgraph") or {}
        for n in sub.get("nodes", []):
            L.append(f"  - 节点 {n.get('id','')} {n.get('canonical','')} [{n.get('source_id','')}/{n.get('paragraph_id','')}]")
        for e in sub.get("edges", []):
            L.append(f"  - 边 {e.get('id','')} {_node_label(graph, e.get('subject',''))} --{e.get('type','')}--> {_node_label(graph, e.get('object',''))}")
        if res.get("undetermined"):
            L.append(f"- 无法确定：{res.get('undetermined')}")
        L.append("")
    out.write_text("\n".join(L) + "\n", encoding="utf-8")


def build_docx_spec(graph: dict, queries: list) -> dict:
    node_rows = []
    for n in graph.get("nodes", []):
        node_rows.append([n.get("id", ""), n.get("canonical", ""), n.get("type", ""),
                          n.get("source_id", ""), n.get("paragraph_id", ""),
                          (n.get("quote") or "")[:120]])
    edge_rows = []
    for e in graph.get("edges", []):
        ev = (e.get("evidence") or [{}])
        ev0 = ev[0] if isinstance(ev[0], dict) else {}
        edge_rows.append([e.get("id", ""), _node_label(graph, e.get("subject", "")),
                          e.get("type", ""), _node_label(graph, e.get("object", "")),
                          (e.get("condition") or "")[:120],
                          f"{ev0.get('source_id','')}/{ev0.get('paragraph_id','')}"])
    merge_rows = []
    for m in graph.get("merge_conflict_records", []):
        merge_rows.append([m.get("id", ""), m.get("kind", ""), m.get("decision", ""),
                           ", ".join(m.get("entity_ids") or []), (m.get("basis") or "")[:120]])
    sections = [
        {"heading": "节点（entities）",
         "table": {"headers": ["id", "canonical", "type", "source_id", "paragraph_id", "quote"],
                   "rows": node_rows}},
        {"heading": "边（relations）",
         "table": {"headers": ["id", "subject", "type", "object", "condition", "evidence"],
                   "rows": edge_rows}},
        {"heading": "跨篇合并与冲突",
         "table": {"headers": ["id", "kind", "decision", "entity_ids", "basis"],
                   "rows": merge_rows}},
        {"heading": "查询",
         "paragraphs": [f"{q.get('id','')}：{q.get('query','')}（{(q.get('result') or {}).get('status','未执行')}）"
                        for q in (queries or [])]},
    ]
    return {"title": "文献知识图谱",
            "meta": [f"nodes={graph.get('meta', {}).get('node_count', 0)} "
                     f"edges={graph.get('meta', {}).get('edge_count', 0)}"],
            "sections": sections}


def export_docx(graph: dict, queries: list, out: Path) -> None:
    import build_docx
    spec = build_docx_spec(graph, queries)
    build_docx.build(spec, out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--graph", required=True, help="graph.json path")
    ap.add_argument("--queries", default=None, help="optional queries JSON (executed results)")
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args(argv)

    graph_path = Path(args.graph).resolve()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if not graph_path.is_file():
        print(f"ERROR: graph.json not found: {graph_path}", file=sys.stderr)
        return 1
    graph = json.loads(graph_path.read_text(encoding="utf-8"))
    queries = []
    if args.queries and Path(args.queries).is_file():
        queries = json.loads(Path(args.queries).read_text(encoding="utf-8"))
    export_graphml(graph, out_dir / "graph.graphml")
    export_markdown(graph, queries, out_dir / "graph.md")
    try:
        export_docx(graph, queries, out_dir / "graph.docx")
    except Exception as exc:  # noqa: BLE001
        print(f"WARN: DOCX export failed ({type(exc).__name__}: {exc}); graph.md still written",
              file=sys.stderr)
    print(f"wrote graph.graphml, graph.md, graph.docx under {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
