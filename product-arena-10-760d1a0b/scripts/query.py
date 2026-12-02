#!/usr/bin/env python3
"""Execute simple graph queries over graph.json and return subgraph + evidence.

Query types:
  entity_lookup   find a node by canonical name or alias (params.name)
  neighbors       one-hop neighborhood (params.entity_id or params.name)
  path            shortest directed path (params.from, params.to)
  type_filter     all nodes of an entity type (params.type)
  relation_filter all edges of a relation type (params.type)
  metric_report   subjects linked to a metric node (params.metric_id / params.name)

Each result carries status, a subgraph (nodes + edges) and evidence anchors so a
reviewer can go back to source_id/paragraph_id/quote. "undetermined" records
what the query could not determine instead of guessing.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import deque
from datetime import datetime, timezone
from pathlib import Path


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    s = s.replace("\u00ad", "-")
    return re.sub(r"\s+", " ", s).strip()


def _nodes(graph: dict) -> list[dict]:
    return graph.get("nodes", [])


def _edges(graph: dict) -> list[dict]:
    return graph.get("edges", [])


def _node_by_id(graph: dict, node_id: str) -> dict | None:
    for n in _nodes(graph):
        if str(n.get("id")) == str(node_id):
            return n
    return None


def _node_by_name(graph: dict, name: str) -> list[dict]:
    q = normalize(name)
    if not q:
        return []
    hits = []
    for n in _nodes(graph):
        canon = normalize(n.get("canonical", ""))
        aliases = [normalize(a) for a in (n.get("aliases") or [])]
        if canon == q or q in aliases:
            hits.append(n)
    if hits:
        return hits
    for n in _nodes(graph):
        canon = normalize(n.get("canonical", ""))
        if q in canon or canon in q:
            hits.append(n)
    return hits


def _node_evidence(node: dict | None) -> list[dict]:
    if not node:
        return []
    return [{"target_type": "entity", "target_id": node.get("id"),
             "source_id": node.get("source_id"), "paragraph_id": node.get("paragraph_id"),
             "quote": node.get("quote"), "verified": node.get("verified", False)}]


def _edge_evidence(edge: dict | None) -> list[dict]:
    if not edge:
        return []
    return [dict(e, target_type="relation", target_id=edge.get("id")) for e in (edge.get("evidence") or [])]


def _subgraph(graph: dict, node_ids: set, edge_ids: set) -> dict:
    """Return a closed subgraph: every edge endpoint is also present as a node."""
    node_ids = {str(value) for value in node_ids}
    edges = [e for e in _edges(graph) if str(e.get("id")) in edge_ids]
    for edge in edges:
        node_ids.update((str(edge.get("subject")), str(edge.get("object"))))
    nodes = [n for n in _nodes(graph) if str(n.get("id")) in node_ids]
    return {"nodes": nodes, "edges": edges}


def _complete_evidence(subgraph: dict) -> list[dict]:
    """Evidence covers every returned node and edge, not only the seed node."""
    evidence = []
    for node in subgraph.get("nodes", []):
        evidence.extend(_node_evidence(node))
    for edge in subgraph.get("edges", []):
        evidence.extend(_edge_evidence(edge))
    unique, seen = [], set()
    for item in evidence:
        key = (item.get("target_type"), str(item.get("target_id")),
               item.get("source_id"), item.get("paragraph_id"), item.get("quote"))
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def entity_lookup(graph: dict, params: dict) -> dict:
    name = params.get("name") or params.get("entity") or ""
    hits = _node_by_name(graph, name)
    if not hits:
        return {"status": "no_result", "subgraph": {"nodes": [], "edges": []},
                "evidence": [], "undetermined": f"未找到名称/别名匹配 {name!r} 的节点"}
    ids = {str(h.get("id")) for h in hits}
    edge_ids = {str(e.get("id")) for e in _edges(graph)
                if str(e.get("subject")) in ids or str(e.get("object")) in ids}
    sub = _subgraph(graph, ids, edge_ids)
    evidence = []
    for h in hits:
        evidence.extend(_node_evidence(h))
    return {"status": "ok", "subgraph": sub, "evidence": evidence, "undetermined": ""}


def neighbors(graph: dict, params: dict) -> dict:
    node_id = params.get("entity_id") or params.get("node_id") or ""
    node = _node_by_id(graph, node_id)
    if node is None and params.get("name"):
        hits = _node_by_name(graph, params["name"])
        node = hits[0] if hits else None
        node_id = node.get("id") if node else node_id
    if node is None:
        return {"status": "no_result", "subgraph": {"nodes": [], "edges": []},
                "evidence": [], "undetermined": f"节点 {node_id!r} 不存在"}
    node_id = str(node.get("id"))
    ids = {node_id}
    edge_ids = set()
    for e in _edges(graph):
        subj, obj = str(e.get("subject")), str(e.get("object"))
        if subj == node_id:
            ids.add(obj)
            edge_ids.add(str(e.get("id")))
        elif obj == node_id:
            ids.add(subj)
            edge_ids.add(str(e.get("id")))
    evidence = _node_evidence(node)
    for eid in edge_ids:
        edge = next((e for e in _edges(graph) if str(e.get("id")) == eid), None)
        evidence.extend(_edge_evidence(edge))
    return {"status": "ok", "subgraph": _subgraph(graph, ids, edge_ids),
            "evidence": evidence, "undetermined": ""}


def path(graph: dict, params: dict) -> dict:
    start = params.get("from") or params.get("start") or ""
    end = params.get("to") or params.get("end") or ""
    if not start or not end:
        return {"status": "error", "subgraph": {"nodes": [], "edges": []},
                "evidence": [], "undetermined": "path 查询需要 from 与 to"}
    node_ids = {str(n.get("id")) for n in _nodes(graph)}
    missing = [x for x in (start, end) if x not in node_ids]
    if missing:
        return {"status": "no_result", "subgraph": {"nodes": [], "edges": []},
                "evidence": [], "undetermined": f"节点 {missing!r} 不存在于图中"}
    adj: dict[str, list[tuple[str, str]]] = {}
    for e in _edges(graph):
        adj.setdefault(str(e.get("subject")), []).append((str(e.get("object")), str(e.get("id"))))
    q: deque[list[str]] = deque([[start]])
    seen = {start}
    found = None
    while q:
        path_nodes = q.popleft()
        cur = path_nodes[-1]
        if cur == end:
            found = path_nodes
            break
        for nxt, _eid in adj.get(cur, []):
            if nxt not in seen:
                seen.add(nxt)
                q.append(path_nodes + [nxt])
    if found is None:
        return {"status": "no_result", "subgraph": {"nodes": [], "edges": []},
                "evidence": [], "undetermined": f"从 {start!r} 到 {end!r} 不存在有向路径"}
    edge_ids = set()
    for i in range(len(found) - 1):
        for e in _edges(graph):
            if str(e.get("subject")) == found[i] and str(e.get("object")) == found[i + 1]:
                edge_ids.add(str(e.get("id")))
    evidence = []
    for nid in found:
        evidence.extend(_node_evidence(_node_by_id(graph, nid)))
    for eid in edge_ids:
        edge = next((e for e in _edges(graph) if str(e.get("id")) == eid), None)
        evidence.extend(_edge_evidence(edge))
    return {"status": "ok", "subgraph": _subgraph(graph, set(found), edge_ids),
            "evidence": evidence, "undetermined": ""}


def type_filter(graph: dict, params: dict) -> dict:
    etype = params.get("type") or ""
    nodes = [n for n in _nodes(graph) if str(n.get("type")) == str(etype)]
    ids = {str(n.get("id")) for n in nodes}
    edge_ids = {str(e.get("id")) for e in _edges(graph)
                if str(e.get("subject")) in ids and str(e.get("object")) in ids}
    evidence = []
    for n in nodes:
        evidence.extend(_node_evidence(n))
    if not nodes:
        return {"status": "no_result", "subgraph": {"nodes": [], "edges": []},
                "evidence": [], "undetermined": f"图中没有 type={etype!r} 的节点"}
    return {"status": "ok", "subgraph": _subgraph(graph, ids, edge_ids),
            "evidence": evidence, "undetermined": ""}


def relation_filter(graph: dict, params: dict) -> dict:
    rtype = params.get("type") or ""
    edges = [e for e in _edges(graph) if str(e.get("type")) == str(rtype)]
    edge_ids = {str(e.get("id")) for e in edges}
    ids: set[str] = set()
    for e in edges:
        ids.add(str(e.get("subject")))
        ids.add(str(e.get("object")))
    evidence = []
    for e in edges:
        evidence.extend(_edge_evidence(e))
    if not edges:
        return {"status": "no_result", "subgraph": {"nodes": [], "edges": []},
                "evidence": [], "undetermined": f"图中没有 type={rtype!r} 的边"}
    return {"status": "ok", "subgraph": _subgraph(graph, ids, edge_ids),
            "evidence": evidence, "undetermined": ""}


def metric_report(graph: dict, params: dict) -> dict:
    metric_id = params.get("metric_id") or params.get("node_id") or ""
    if not metric_id and params.get("name"):
        hits = _node_by_name(graph, params["name"])
        metric_id = hits[0].get("id") if hits else ""
    metric = _node_by_id(graph, metric_id)
    if metric is None:
        return {"status": "no_result", "subgraph": {"nodes": [], "edges": []},
                "evidence": [], "undetermined": f"指标节点 {metric_id!r} 不存在"}
    metric_id = str(metric.get("id"))
    edges = [e for e in _edges(graph) if str(e.get("object")) == metric_id]
    edge_ids = {str(e.get("id")) for e in edges}
    ids = {metric_id}
    for e in edges:
        ids.add(str(e.get("subject")))
    evidence = _node_evidence(metric)
    for e in edges:
        evidence.extend(_edge_evidence(e))
    if not edges:
        return {"status": "no_result", "subgraph": _subgraph(graph, ids, set()),
                "evidence": evidence, "undetermined": f"没有以 {metric_id!r} 为客体的边"}
    return {"status": "ok", "subgraph": _subgraph(graph, ids, edge_ids),
            "evidence": evidence, "undetermined": ""}


DISPATCH = {
    "entity_lookup": entity_lookup,
    "lookup": entity_lookup,
    "neighbors": neighbors,
    "neighbour": neighbors,
    "path": path,
    "type_filter": type_filter,
    "relation_filter": relation_filter,
    "metric_report": metric_report,
}


def run_query(graph: dict, qspec: dict) -> dict:
    fn = DISPATCH.get(str(qspec.get("type", "")))
    if fn is None:
        result = {"status": "error", "subgraph": {"nodes": [], "edges": []},
                  "evidence": [], "undetermined": f"未知查询类型 {qspec.get('type')!r}"}
    else:
        try:
            result = fn(graph, qspec.get("params") or {})
            result["evidence"] = _complete_evidence(result.get("subgraph") or {})
        except Exception as exc:  # noqa: BLE001
            result = {"status": "error", "subgraph": {"nodes": [], "edges": []},
                      "evidence": [], "undetermined": f"{type(exc).__name__}: {exc}"}
    subgraph = result.get("subgraph") or {}
    result.update({
        "executed_by": "scripts/query.py",
        "executed_at": datetime.now(timezone.utc).isoformat(),
        "node_count": len(subgraph.get("nodes", [])),
        "edge_count": len(subgraph.get("edges", [])),
    })
    return {**qspec, "result": result}


def run_all(graph: dict, queries: list) -> list[dict]:
    out = []
    for q in queries or []:
        if isinstance(q, dict):
            out.append(run_query(graph, q))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--graph", required=True)
    ap.add_argument("--queries", required=True, help="query spec JSON (without result)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    graph_path = Path(args.graph).resolve()
    if not graph_path.is_file():
        print(f"ERROR: graph.json not found: {graph_path}", file=sys.stderr)
        return 1
    graph = json.loads(graph_path.read_text(encoding="utf-8"))
    specs = json.loads(Path(args.queries).read_text(encoding="utf-8"))
    if isinstance(specs, dict):
        specs = specs.get("queries", [])
    if not isinstance(specs, list):
        print("ERROR: queries file must be a JSON array (or {queries:[...]})", file=sys.stderr)
        return 1
    results = run_all(graph, specs)
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = sum(1 for r in results if (r.get("result") or {}).get("status") == "ok")
    print(f"ran {len(results)} queries · ok={ok} · wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
