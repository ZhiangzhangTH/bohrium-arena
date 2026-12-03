---
name: literature-kg-builder
description: 从两篇独立、真实、许可可再分发的论文文本（结构化 JSON/Markdown，非 PDF）构建可查询的文献知识图谱：抽取实体与关系、受控类型约束、别名对齐与跨篇合并/冲突判定、来源证据绑定（JATS 段落 ID + 原文短引）、执行查询并导出 graph.json / GraphML / 可读 Markdown 与 DOCX。用户提供 corpus-manifest.json、material.json、primary-material.json、secondary-material.json（可选 secondary-publisher.xml）并要求文献知识图谱构建、实体关系抽取、证据回链、图谱查询或跨篇对齐时使用。不用于无源文件的凭记忆写作、纯 PDF 像素解析、语言润色、参考文献格式转换或伪造答案/分数。
---

# 文献知识图谱构建（evidence-backed literature KG）

本技能从实际输入的两篇论文文本中构建带证据的知识图谱，并把每个节点、每条边回连到原文 `source_id` + `paragraph_id` + 原文短引。默认产物：`result.json`、`graph.json`、`graph.graphml`、`graph.md`、`graph.docx`、`delivery_report.json`。不凭常识补全实体，不把共现/综述转述/推测当直接证据，不把不同论文的样本、条件、数值合成一个结论。

## 0. 输入与边界（本题特殊，必须先读）

正式输入是**两篇独立、真实、许可可再分发的论文文本（结构化 JSON/Markdown），不是 PDF**：

| 文件 | 含义 |
|---|---|
| `corpus-manifest.json` | 各篇 DOI / 作者 / 来源哈希 / 许可证 |
| `material.json` | 两篇正文段落的汇总索引 |
| `primary-material.json` | 第一篇原论文 |
| `secondary-material.json` | 第二篇新增论文 |
| `secondary-publisher.xml`（可选） | 留供核对正文线性化公式/上下标 |

硬性规则：

1. 位置用 **JATS 段落 ID**（`source_id` + `paragraph_id` + 原文短引），不是 PDF 页码。本包无 PDF 页码，不得把自建页 1 称为原 PDF 页。
2. 根 DOI / title / authors 属第一篇，不得套到第二篇。第二篇的元数据以 `corpus-manifest.json` 与 `secondary-material.json` 为准。
3. 正文行内公式/上下标已线性化；不提供图像像素、补充附件、底层临床/实验数据，不推断其中数值。
4. 未报告与源内冲突要明确保留（写入 `uncertainty` 与 `merge_conflict_records`）。
5. 两篇节点/关系/来源在同一图谱；同篇多格式不算跨篇证据。

## 1. Harbor 运行契约（必须遵守）

- 评测器把本 Skill 装到 `/skills/weekly-skill`，用官方 DeepSeek Harness 跑 3 个固定案例，每条件 3 次重复。
- 运行期输入 `/input/case.json` + `task.md`；材料按题给（结构化 JSON/Markdown）。工作目录 `/app/work`，真实产物写 `/app/output`，含 `result.json`（全部原始 `output_contract` 字段 + `case_id`）。
- `result.json` 必须含诚实 `status`、`sources`、`uncertainty`、`change_records`。
- 可编辑 Office/图产物配真实渲染 PDF/PNG 预览（运行时 office-renderer 负责；本地无 LibreOffice 时如实标注，不得伪造预览）。
- Skill 资源 ≤50 个 UTF-8 文本文件、单文件 ≤500KB、总量 ≤2MB、无软链接；Skill 内不放 `.log`、二进制、缓存、测试夹具。
- 不伪造正式案例答案、分数或日志。

## 2. 标准执行流程（两遍）

`SKILL_DIR` 表示已加载技能目录；平台安装位置为 `/skills/weekly-skill`。所有运行产物写 `/app/output`，中间文件写 `/app/work`。

### 第一步：写骨架与材料缓存

```bash
python /skills/weekly-skill/scripts/main.py
```

该命令完成：发现 `case.json` + `task.md`；摄取 `corpus-manifest.json`、`material.json`、`primary-material.json`、`secondary-material.json`（及可选 XML）；构建 JATS 段落索引；写 `work/parse.json`；先写一版含全部 `output_contract` 键的 partial `result.json` 骨架（值为 `<MISSING>`）。材料缺失时写 failed 并说明，不猜正文。

### 第二步：Agent 抽实体/关系、对齐、绑证据、执行查询

读取 `work/parse.json` 与四份材料，逐段做：

1. **抽实体**：只抽论文真实出现的科研对象，用 `assets/entity-vocab.json` 受控类型；不凭常识补全。每个实体含 `id/canonical/aliases/type/source_id/paragraph_id/quote`。
2. **抽关系**：只建 `assets/relation-vocab.json` 中类型、方向与原文一致的关系；每条边写 `subject/object/type/direction/condition/evidence`。
3. **别名对齐与合并判定**：同篇与跨篇的别名/缩写/大小写/全简称处理写入节点 `aliases`；合并/不合并依据写入 `merge_conflict_records`。
4. **绑来源**：节点、边都写 `source_bindings`（`target_type/target_id/source_id/paragraph_id/quote/strength`）。
5. **执行查询**：写 ≥3 个真实查询规格（`id/query/type/params`），脚本真实执行后回填结果子图与证据。
6. 写 `work/answers.json`（回答 `case.json` 的问题）与 `work/contract_values.json`（键名 = `case.json` 的 `output_contract` 键名）。

`contract_values.json` 值可以是数组/对象，也可以包 `{"value": ...}`；脚本会解包并校验。示例见 `references/usage.md`。

### 第三步：合成、验证、导出

```bash
python /skills/weekly-skill/scripts/main.py --reuse
```

- 每条 `quote` 在段落索引做规范化回读，写 `verified`；找不到的保留并标 `verified:false`。
- 由 `kg_export.py` 生成 `graph.json`（主，机器可读）、`graph.graphml`、`graph.md`、`graph.docx`。
- 由 `query.py` 对 `graph.json` 真实执行全部查询，结果写入 `queries[].result`（`status/subgraph/evidence/undetermined`）。
- 合成 `result.json`：全部原始 `output_contract` 字段顶层 + `contract_fields` 双份保留，含 `case_id/status/sources/uncertainty/change_records`；再写 `delivery_report.json`。

### 第四步：交付前检查

阅读 `delivery_report.json`：`complete` 只表示公开契约与文件覆盖通过。检查每节点/边可回原文、查询有结果或诚实 `no_result`、冲突与不确定项保留。

## 3. 实体类型受控词表（assets/entity-vocab.json）

`researcher`（研究者/作者）、`material`（材料/数据集/样本/设备/队列）、`method`（方法/算法/模型/流程）、`task`（任务/问题/场景）、`metric`（指标/测量量）、`conclusion`（结论/断言）、`other`（须在 note 说明）。实体必须来自论文真实出现的对象；综述转述的结论 type 可为 conclusion，但 note/strength 标注转述；同名冲突不凭名称合并。

## 4. 关系类型受控词表（assets/relation-vocab.json）

| type | 方向 | 适用条件 |
|---|---|---|
| `use` | subject → object | 原文直接陈述 subject 使用/采用 object，非共现 |
| `compare` | subject → object | 原文明确对照（基线/组间比较） |
| `outperform` | subject → object | 原文报告在具体指标、样本、条件下 subject 优于 object |
| `support` | subject → object | 原文陈述 subject 支持/验证/确认 object |
| `contradict` | subject ↔ object | 原文报告不一致/矛盾；源内冲突明确保留 |
| `propose` | subject → object | 原文陈述 subject 提出/引入/设计 object |
| `evaluate` | subject → object | 原文报告 subject 在 object（任务/指标）上被评估 |
| `achieves` | subject → object | 原文报告 subject 在指标上取得具体数值 |

证据强度：`direct`（直接陈述）/`indirect`（多处间接支持）/`review_statement`（转述他人结论）/`hypothesis`（原文假设）。不得把共现、综述转述、推测写成直接证据。

## 5. 别名对齐与合并规则

1. 大小写、缩写、全称简称变体 → 并入同一节点的 `aliases`，不新建节点。
2. 合并必须写 `merge_conflict_records`：`kind=merge`，`decision=merged`，`basis`（为什么是同一对象），`evidence`（回原文）。
3. 同名冲突/不同对象 → `kind=no_merge`，`decision=keep_separate`，写清区别。
4. 不强迫每个别名都合并；跨篇只有原文证据表明同一物理样品/模型实例/数据集/实验条件才合并。
5. 相同通用方法/材料术语不代表用了相同物理样品、模型实例、数据集或实验条件；不同论文的条件/样本/数值不合成一个结论。

## 6. 证据绑定格式

每个实质节点/边使用独立论文 `source_id` + `paragraph_id` + 原文短引：

```json
{"source_id": "primary", "paragraph_id": "p3", "quote": "逐字摘录的原文短引", "strength": "direct"}
```

`source_bindings` 是节点/边↔证据的扁平索引：`{"target_type":"entity|relation","target_id":"e1","source_id":"…","paragraph_id":"…","quote":"…","strength":"…"}`。

## 7. 查询要求

≥3 个真实执行查询，每个含 `id/query/type/params`，执行后回填 `result.status`、`result.subgraph`（nodes+edges）、`result.evidence`、`result.undetermined`（无法确定关系时诚实写明）。查询类型：`entity_lookup`、`neighbors`、`path`、`type_filter`、`relation_filter`、`metric_report`。无结果用 `no_result`，不编造子图。

## 8. 增量更新说明

新论文加入时：保留既有节点 id 与编号；新增节点/边写入新增 `source_id`；跨篇候选同一概念按第 5 节判定合并或保持分离；冲突关系保留为 `contradict` 或 `no_merge` 记录；`graph.json` 的 `meta.papers` 追加新论文元数据。既有关键字不变，避免编号漂移。

## 9. 异常处理

| 情况 | 处置 |
|---|---|
| 文献缺失/JSON 损坏 | 写 failed 与具体原因，不猜正文 |
| 实体同名 | 写 `no_merge` 记录，保留为不同节点 |
| 关系证据冲突/源内矛盾 | 保留 `contradict` 或 `no_merge`，写进 `uncertainty` |
| 查询无结果 | `status=no_result` + `undetermined`，不编造子图 |
| quote 找不到 | 保留并标 `verified:false`，写进 `uncertainty` |
| 契约字段无 Agent 值 | 该键留 `<MISSING>`，status=partial，不省略键 |
| DOCX 生成失败 | 保留 graph.json/graphml/md，status=partial 并说明 |
| 无 LibreOffice/渲染器 | DOCX→PDF/PNG 预览如实标注未生成，非零退出 |

## 10. 最小调用示例（仅说明接口，标注为示例）

输入目录含 `case.json`、`task.md` 与四份材料（示例，非正式案例）：

```bash
python "$SKILL_DIR/scripts/main.py" --input ./demo-input --output ./demo-output --work ./demo-work
# Agent 写 demo-work/contract_values.json 与 demo-work/answers.json 后：
python "$SKILL_DIR/scripts/main.py" --input ./demo-input --output ./demo-output --work ./demo-work --reuse
```

示意输出形状（数值与 ID 不是正式案例结果）：

```json
{"case_id":"demo","status":"success","entities":[{"id":"e1","canonical":"示例方法","type":"method","source_id":"primary","paragraph_id":"p3","quote":"示例短引"}],"relations":[{"id":"r1","subject":"e1","object":"e2","type":"use"}],"source_bindings":[{"target_type":"entity","target_id":"e1","source_id":"primary","paragraph_id":"p3","quote":"示例短引"}],"queries":[{"id":"q1","query":"示例查询","type":"neighbors","params":{"entity_id":"e1"},"result":{"status":"ok","subgraph":{"nodes":[],"edges":[]}}}],"merge_conflict_records":[{"id":"m1","kind":"merge","entity_ids":["e1","e5"],"decision":"merged","basis":"示例依据"}],"graph_export":{"files":["graph.json","graph.graphml","graph.md","graph.docx"],"node_count":1,"edge_count":1}}
```

## 11. 提交资源约束

提交包只含 `SKILL.md` 及必要文本资源，不含论文、预制答案、正式案例输出、缓存或测试镜像。最多 50 个 UTF-8 文本文件，单文件 500 KB、总量 2 MB，无符号链接。不要使用 `.log`、PDF/PNG、`.pyc`、`__pycache__`、`.git`、`results/` 或 `outputs/` 作为 Skill 资源；运行时产物由平台独立保留。`SKILL.md` 首字节为 `---`，frontmatter 仅含 `name` 和 `description`。

## 12. 方法与已知限制

采用受控实体/关系词表、规范化别名匹配、跨篇合并判定记录、段落级 quote 回读验证、graph.json + GraphML 双导出与真实查询执行。结构化 JSON/Markdown 之外的 PDF 像素、图像、补充附件、底层临床/实验数据不在本技能解析范围内，不推断其中数值；行内公式/上下标已线性化，以 `secondary-publisher.xml` 核对。结构合法、文件可打开和公开检查通过都不证明所有科学语义正确。
