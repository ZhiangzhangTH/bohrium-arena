# literature-kg-builder 使用说明

## 适用场景

从两篇（或一篇）独立、真实、许可可再分发的论文文本（结构化 JSON/Markdown，非 PDF）构建一个可查询的文献知识图谱。输入材料包括：

- `corpus-manifest.json`：各篇 DOI / 作者 / 来源哈希 / 许可证；
- `material.json`：两篇正文段落汇总索引；
- `primary-material.json`：第一篇原论文；
- `secondary-material.json`：第二篇新增论文；
- `secondary-publisher.xml`（可选）：留供核对正文线性化公式/上下标。

位置全部使用 **JATS 段落 ID**（`source_id` + `paragraph_id` + 原文短引），不是 PDF 页码。本包无 PDF 页码，不得把自建页 1 称为原 PDF 页。

## 运行环境

- Python ≥ 3.10；
- 依赖：`python-docx`（见 `requirements.txt`）；
- 平台安装位置：`/skills/weekly-skill`；
- 输入目录 `/input`，工作目录 `/app/work`，输出目录 `/app/output`。

```bash
python -m pip install -r /skills/weekly-skill/requirements.txt
```

## 两遍工作流

### 第一遍：写骨架与材料缓存

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work
```

- 发现 `case.json` + `task.md`；
- 摄取四份材料，构建 JATS 段落索引；
- 写入 `work/parse.json`（段落索引 + 论文元数据）与 `output/result.json` 骨架（含全部 `output_contract` 键，值为 `<MISSING>`）。

### 中间：Agent 抽取与对齐

读取 `work/parse.json`、`corpus-manifest.json`、`material.json`、`primary-material.json`、`secondary-material.json`，完成：

1. 抽实体（`assets/entity-vocab.json` 受控类型）；
2. 抽关系（`assets/relation-vocab.json` 受控类型、方向、适用条件、证据强度）；
3. 别名对齐与跨篇合并判定（写入 `merge_conflict_records`；同名冲突/不同样本/不同数值不合并）；
4. 绑定来源（`source_id` + `paragraph_id` + `quote` + `strength`）；
5. 写 `work/contract_values.json`（键名 = `case.json` 的 `output_contract` 键名）与 `work/answers.json`。

`contract_values.json` 示意（键名以实际 `output_contract` 为准）：

```json
{
  "entities": [
    {"id": "e1", "canonical": "方法名", "aliases": ["缩写"],
     "type": "method", "source_id": "primary", "paragraph_id": "p3",
     "quote": "原文短引"}
  ],
  "relations": [
    {"id": "r1", "subject": "e1", "object": "e2", "type": "use",
     "direction": "e1 使用 e2", "condition": "在数据集 X 上",
     "evidence": [{"source_id": "primary", "paragraph_id": "p4",
                   "quote": "原文短引", "strength": "direct"}]}
  ],
  "source_bindings": [
    {"target_type": "entity", "target_id": "e1", "source_id": "primary",
     "paragraph_id": "p3", "quote": "原文短引", "strength": "direct"}
  ],
  "queries": [
    {"id": "q1", "query": "方法 X 与什么比较？", "type": "neighbors",
     "params": {"entity_id": "e1"}}
  ],
  "merge_conflict_records": [
    {"id": "m1", "kind": "merge", "entity_ids": ["e1", "e5"],
     "decision": "merged", "basis": "两篇指同一方法：……",
     "evidence": [{"source_id": "secondary", "paragraph_id": "p2", "quote": "原文短引"}],
     "notes": ""}
  ],
  "graph_export": {"files": ["graph.json", "graph.graphml", "graph.md", "graph.docx"]}
}
```

### 第二遍：合成、验证、导出与查询

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
```

- 对每条 `quote` 在段落索引中做规范化子串回读，写入 `verified`；
- 由 `kg_export.py` 生成 `graph.json`（主）、`graph.graphml`、`graph.md`、`graph.docx`；
- 由 `query.py` 真实执行全部查询（≥3），结果子图 + 证据写入 `queries`；
- 合成 `result.json`：保留全部原始 `output_contract` 字段（顶层 + `contract_fields`），含 `case_id`、`status`、`sources`、`uncertainty`、`change_records`；
- 生成 `delivery_report.json` 审计。

## 单独使用脚本

```bash
# 从已有 graph.json 重新导出 GraphML/Markdown/DOCX
python scripts/kg_export.py --graph output/graph.json --out-dir output

# 对 graph.json 执行查询（queries 为不含 result 的规格数组）
python scripts/query.py --graph output/graph.json --queries work/query_specs.json --out output/query_results.json

# 用 JSON spec 构建 DOCX（通用）
python scripts/build_docx.py --spec work/docx_spec.json --out output/graph.docx
```

## 查询类型

| type | 参数 | 说明 |
|---|---|---|
| `entity_lookup` | `name` | 按 canonical/别名查节点 |
| `neighbors` | `entity_id` 或 `name` | 一跳邻域 |
| `path` | `from`, `to` | 有向最短路径 |
| `type_filter` | `type` | 某类实体全部节点 |
| `relation_filter` | `type` | 某类关系全部边 |
| `metric_report` | `metric_id` 或 `name` | 以某指标为客体的边 |

每个查询结果都带 `status`（`ok`/`no_result`/`error`）、`subgraph`（nodes + edges）、`evidence`（回源锚点）和 `undetermined`（无法确定的说明）。

## 已知限制

- 只处理结构化 JSON/Markdown 文本，不解析 PDF 像素；
- 不提供图像像素、补充附件、底层临床/实验数据时，不推断其中数值；
- DOCX 本机生成；DOCX→PDF/PNG 预览由运行时 office-renderer 负责，本机无 LibreOffice 时如实标注；
- 行内公式/上下标已线性化，以 `secondary-publisher.xml` 为核对依据。
