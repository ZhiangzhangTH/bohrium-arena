# literature-kg-builder 使用说明（2.0）

## 输入与环境

处理两篇独立结构化 JATS 论文，非 PDF：`corpus-manifest.json`、`material.json`、`primary-material.json`、`secondary-material.json`，以及可选 `secondary-publisher.xml`。根 case 的 DOI/title/authors 只属于 primary；secondary 元数据来自自身或 manifest。所有位置是各自 `source_id + paragraph_id`，没有 PDF 页码。

Python ≥3.10；DOCX 可选依赖见 `requirements.txt`。默认输入 `/input`、工作 `/app/work`、输出 `/app/output`。

## 两遍运行

```bash
python /skills/weekly-skill/scripts/main.py
# Agent 读 work/paragraph_index.json，按需读取 work/paragraphs.jsonl 的相关行，
# 不要一次性读入完整 work/parse.json；写 contract_values.json / answers.json
python /skills/weekly-skill/scripts/main.py --reuse
```

首遍在索引前先写检查点，随后写 `case_status=incomplete` 骨架及 JATS 段落索引，原始 `output_contract` 键在 result 根与 `contract_fields` 中都为 null。`work/paragraph_index.json` 是紧凑定位索引，`work/paragraphs.jsonl` 每行保留一条完整段落；`result.json.sources` 仅保留 300 字符短引。第二遍必填值缺失时写显式 `missing_information[]` 对象并 `blocked`；`parse.status=ok|partial|failed` 始终独立。

## contract_values.json 形状

以下为 SYNTHETIC 字段形状，不是正式案例答案；实际键名以 output_contract 为准：

```json
{
  "entities": [
    {"id":"e1","canonical":"SYNTHETIC method","aliases":["SYN-M"],"type":"method",
     "source_id":"primary","paragraph_id":"p1","quote":"actual source quote","note":"primary instance"}
  ],
  "relations": [
    {"id":"r1","subject":"e1","object":"e2","type":"use","direction":"subject_to_object",
     "condition":"SYNTHETIC primary condition only","evidence":[
       {"source_id":"primary","paragraph_id":"p2","quote":"actual relation quote","strength":"direct"}
     ]}
  ],
  "source_bindings": [
    {"target_type":"entity","target_id":"e1","source_id":"primary","paragraph_id":"p1",
     "quote":"actual source quote","strength":"direct"}
  ],
  "queries": [
    {"id":"q1","query":"SYNTHETIC lookup","type":"entity_lookup","params":{"name":"SYN-M"}},
    {"id":"q2","query":"SYNTHETIC neighbors","type":"neighbors","params":{"entity_id":"e1"}},
    {"id":"q3","query":"SYNTHETIC use edges","type":"relation_filter","params":{"type":"use"}}
  ],
  "merge_conflict_records": [
    {"id":"m1","kind":"no_merge","entity_ids":["e1","e5"],"decision":"keep_separate",
     "basis":"different sample instances and conditions","evidence":[
       {"source_id":"secondary","paragraph_id":"s2","quote":"actual distinguishing quote","strength":"direct"}
     ],"notes":"same generic label is insufficient"}
  ],
  "graph_export": {}
}
```

脚本会从实体和边已有证据派生扁平 source_bindings，再与显式绑定去重；它不会创造引文或替 Agent 合并对象。合并后的图只保留规范节点，merge record 保存候选 ID、basis 和 evidence。不同样品/模型实例/数据集实例/条件/数值保持独立，不能跨篇合成结论。

## 查询与证据子图

| type | params | 语义 |
|---|---|---|
| entity_lookup | name | canonical/别名精确匹配，必要时子串匹配 |
| neighbors | entity_id 或 name | 一跳邻域 |
| path | from, to | 有向最短路径 |
| type_filter | type | 指定实体类型 |
| relation_filter | type | 指定关系类型 |
| metric_report | metric_id 或 name | 以指标为客体的报告 |

`scripts/query.py` 真正执行每个规格，写 `executed_by/executed_at/status/node_count/edge_count`。子图是闭合的：每条返回边的两个端点节点均返回。evidence 覆盖子图中的全部节点和边。`no_result/error` 保留 undetermined，但不满足至少3个 ok 证据子图的完成检查。

## 导出与独立复验

- `graph.json`：完整机器图谱，含 `meta.papers`、nodes、edges、source_bindings、merge_conflict_records；
- `graph.graphml`：XML 图导入格式，完整证据仍以 graph.json 为准；
- `query_results.json`：实际查询及证据子图；
- `graph.md`、可选 `graph.docx`：可读副本。

```bash
python /skills/weekly-skill/scripts/query.py \
  --graph /app/output/graph.json --queries /app/work/query_specs.json \
  --out /app/output/query_results.recheck.json
python /skills/weekly-skill/scripts/kg_export.py \
  --graph /app/output/graph.json --queries /app/output/query_results.json \
  --out-dir /app/output/recheck
```

## 验证与限制

检查双 source_id、第二篇元数据独立、节点/边无重复或悬空、全部 quote 在声明段落命中、merge/no-merge 均有依据、至少3个真实 ok 证据查询、根契约镜像和 GraphML 可解析。`result.json.verification` 与 `delivery_report.json` 同步列出实际执行的检查及 pass/fail。部分解析、未命中、查询不足或图完整性问题至多 incomplete；第二遍必填缺失 blocked；顶层异常 failed 且退出1。

不解析 PDF 像素，不推断未提供图片、补充附件或底层实验/临床数据。行内公式与上下标可能线性化，应用 publisher XML 核对。DOCX 的 PDF/PNG 预览由运行时渲染器实际生成；脚本不伪造预览。
