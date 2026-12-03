---
name: literature-kg-builder
description: 从两篇独立结构化 JATS 论文（primary-material.json 与 secondary-material.json，非 PDF）构建可机器读取、可查询、可回源的文献知识图谱；按各自 source_id+paragraph_id+quote 绑定节点和边，谨慎记录别名合并/不合并依据，真实执行至少3个查询并返回证据子图，导出 graph.json、GraphML 和查询结果。适用于双论文实体关系抽取、跨篇对齐和图谱查询，不用于 PDF 像素解析或无原文推断。
---

# 双论文证据知识图谱

同一图谱保留两篇独立论文，而不是把同篇 JSON/Markdown 当作两篇。核心闭包是 `entity/relation → source_id + paragraph_id + quote → paper metadata`，以及 `query → executed result → evidence subgraph`。Agent 判断科学语义与指代；脚本执行回源、图完整性检查、GraphML/JSON 导出和查询。

## Runtime contract

- 先读 `/input/case.json`、`task.md`、`corpus-manifest.json`、`material.json`、`primary-material.json`、`secondary-material.json`，可选 `secondary-publisher.xml` 仅用于核对线性化公式/上下标。输入是结构化 JATS 文本，不是 PDF。
- 根 `case.json` 的 DOI/title/authors **只属于第一篇**。第一篇缺元数据时可用根值补齐；第二篇只能使用自己的 secondary 数据或 manifest，绝不能继承根值。
- 所有实质节点/边使用其论文自己的 `source_id`、组织方 JATS `paragraph_id` 和原文短引。没有 PDF 页码；不得创建“第1页”冒充原文位置，同篇多格式也不算跨篇证据。
- 技能位于 `/skills/weekly-skill`；中间文件在 `/app/work`，实际交付在 `/app/output`。`result.json` 含 `case_id/status/case_status/parse/sources/uncertainty/change_records`，每个原始 `output_contract` 键在根与 `contract_fields` 中同值镜像。
- `parse.status=ok|partial|failed`，与 `status/case_status=complete|incomplete|blocked|failed` 分离。首遍骨架为 `incomplete`；第二遍必填值为 null/空时写 `missing_information[]` 对象（`field/required/phase/reason/action`）并 `blocked`。顶层异常写含契约键的 `failed result.json`，退出码 1。
- 预算为 900 秒、64 次模型请求、单次响应含推理最多 16384 tokens。先保证双篇来源、节点边、3个真实查询及机器导出，再考虑 DOCX。
- Skill 资源至多 50 个 UTF-8 文本文件，单文件至多 500KB、总计至多 2MB；不得含二进制、软链接、`.log`、`.pyc`、`__pycache__`、测试夹具、`results/` 或 `outputs/`。

## Workflow

1. **第一遍建立双论文索引与骨架**

   ```bash
   python /skills/weekly-skill/scripts/main.py
   ```

   读取 `/app/work/paragraph_index.json`、按需选取的 `work/paragraphs.jsonl` 行、材料哈希与 `/app/output/result.json`。脚本在索引前先写全键检查点；`result.json.sources` 仅保留定位与 300 字符短引。不要一次性读取体量较大的 `work/parse.json`；先按 source_id、paragraph_id 和章节选择段落，再回读必要原文。核对恰好两个独立 `source_id` 的覆盖情况；若只有一篇可解析，`parse.status=partial`，不得用另一篇补齐。段落位置是 JATS ID，不创建页码。

2. **抽取有原文依据的节点与边**

   节点字段：`id/canonical/aliases/type/source_id/paragraph_id/quote`，类型限 `assets/entity-vocab.json`。不同论文的物理样品、模型实例、数据集实例、实验条件和数值结果分别建节点；可用 `note` 记录 sample/instance/condition 范围。相同通用术语不证明是同一实例。

   边字段：`id/subject/object/type/direction/condition/evidence[]`，类型限 `assets/relation-vocab.json`。`outperform` 与 `achieves` 的引文须含相应对象、指标、条件和数值；共现不等于 use/compare，综述转述标 `review_statement`，假设标 `hypothesis`，多步支持标 `indirect` 并解释。不同样品、条件、数值不得合并成一条结论或一条边。

3. **做别名对齐，但保留合并证据链**

   同一概念的大小写、缩写、全简称可放在一个节点的 `aliases`；最终图只保留合并后的规范节点。每个真实合并写 `merge_conflict_records[]`：`kind=merge`、`decision=merged`、`entity_ids`、具体 `basis`、双篇或同篇 `evidence`。候选但应保持分离时写 `kind=no_merge`、`decision=keep_separate`，依据须指出不同样品、实例、数据集、条件、数值或原文指代。不得仅因字符串相同而 merged，也不得为凑记录强行合并。

4. **绑定并回读全部来源**

   `source_bindings[]` 是扁平索引：`target_type=entity|relation`、`target_id`、`source_id`、`paragraph_id`、`quote`、`strength`。脚本会从节点/边已有证据派生缺失的扁平绑定，但不会创造引文。每条 quote 只在声明的 source 和段落内做规范化子串匹配；段落填错不会被其他段落的相同文字“救援”。未命中写 `verified=false` 并降低完成度。

5. **写第二遍数据与至少3个查询规格**

   `/app/work/contract_values.json` 的键逐字使用当前 `output_contract`，典型键为 `entities/relations/source_bindings/queries/merge_conflict_records/graph_export`；`graph_export` 可留 `{}` 由脚本生成。`/app/work/answers.json` 逐项写 `question/answer/evidence/uncertainty`，答案证据也使用双篇各自锚点。

   `queries` 至少3项，每项 `id/query/type/params`；不要把执行结果手工写进规格。支持：
   - `entity_lookup`：`params.name`；
   - `neighbors`：`params.entity_id` 或 `name`；
   - `path`：`params.from/to`，有向最短路径；
   - `type_filter` / `relation_filter`：`params.type`；
   - `metric_report`：`params.metric_id` 或 `name`。

   至少设计3个预计有答案且可展示证据的查询；无结果可以诚实报告，但不计入“3个有证据结果子图”的完成检查。

6. **第二遍真实执行、导出并交付**

   ```bash
   python /skills/weekly-skill/scripts/main.py --reuse
   ```

   脚本调用 `scripts/query.py` 逐条执行，写入 `executed_by/executed_at/status/node_count/edge_count`，输出闭合 `subgraph`（所有边端点都存在）及覆盖返回节点和边的 `evidence`。生成：
   - `graph.json`：完整机器图谱，含双篇 `meta.papers`、nodes、edges、bindings、merge/no-merge records；
   - `graph.graphml`：可导入图工具的 XML；
   - `query_results.json`：机器可读的真实执行结果；
   - `graph.md` 与可选 `graph.docx`：可读版本；
   - `result.json`、`delivery_report.json`：契约镜像、状态和审计。

   可单独复验：

   ```bash
   python /skills/weekly-skill/scripts/query.py \
     --graph /app/output/graph.json \
     --queries /app/work/query_specs.json \
     --out /app/output/query_results.recheck.json
   python /skills/weekly-skill/scripts/kg_export.py \
     --graph /app/output/graph.json --queries /app/output/query_results.json \
     --out-dir /app/output/recheck
   ```

## Validation

1. **双篇隔离**：papers 与 sources 至少覆盖两个独立 source_id；逐条核对第二篇 DOI/title/authors 没有继承根值，所有位置均为 JATS paragraph_id 而非页码。
2. **实体与关系忠实**：节点确在原文出现，边类型/方向/条件与引文一致；review、hypothesis、indirect 不冒充 direct， dangling endpoint、重复 ID 和未验证证据必须清零。
3. **对齐不滥用**：每个 merged/keep_separate 都有 basis 和已验证 evidence；不同样品、条件、数据集实例或数值仍保持不同节点/边，通用术语不被当成同一物理实例。
4. **证据闭环**：每个实质节点/边至少有对应 source_binding，`source_id+paragraph_id+quote` 均非空且 `verified=true`；抽查原文短引确实支持目标而非仅共现。
5. **查询真实执行**：至少3条结果同时满足 `executed_by=scripts/query.py`、`status=ok`、非空 evidence、闭合 nodes+edges 子图；实际解析 `query_results.json`，路径方向和 metric 条件人工抽查。
6. **契约与机器导出**：根与 `contract_fields` 深相等，缺失对象与 blocked 一致；实际解析 graph.json 和 GraphML，文件计数与 nodes/edges/queries 一致。首遍 incomplete、部分解析或查询/回源问题 incomplete，不得假报 complete。`result.json.verification` 逐项列出实际检查、pass/fail 与统计，和 `delivery_report.json` 一致。
7. **可重复与增量**：同一输入重跑保留既有节点/边 ID；新增论文追加 source_id 与 papers，新增、merged、keep_separate 和冲突均写 change/merge 记录，不为整洁而删除冲突。

## Failure modes

| 症状 | 动作 |
|---|---|
| case 不存在、全部材料损坏或无法形成段落索引 | 写 `failed result.json`、`parse.status=failed`、error 和缺失对象，退出 1；不猜正文。 |
| 只有一篇可解析或第二篇元数据缺失 | 保留可用部分，`parse.status=partial`、case 至多 incomplete；第二篇元数据标未报告，不复制第一篇根字段。 |
| quote 在声明段落找不到 | 标 `verified=false`，回到该 source_id/paragraph_id 复制短引或纠正位置；不得跨段自动换锚。 |
| 同名但样品/条件/数值不同 | 建 `no_merge + keep_separate`，列具体区别和证据；不同实例不得共享结论边。 |
| 别名确属同一对象 | 合并 aliases，保留规范 ID，写 `merge + merged` 的 basis/evidence；不能只留下一句“名称相同”。 |
| 查询 no_result/error 或不足3个证据子图 | 检查 ID、方向、类型和参数后真实重跑；仍无答案则保留 undetermined，case 至多 incomplete，不伪造结果。 |
| 必填契约键仍为空 | 根与 contract_fields 均保留键，写 missing_information 对象并 blocked；不写占位字符串。 |
| DOCX/预览失败或预算将尽 | 保留 graph.json、GraphML、query_results.json 和诚实结果，记录异常/未覆盖范围；优先完成核心交付。 |

## Minimal SYNTHETIC call

以下只说明接口，不是正式答案：准备两篇各含一个 `paragraphs:[{paragraph_id,text}]` 的 JSON，manifest 给出不同 `source_id` 和不同 DOI；case 根元数据只描述 primary。第一遍后，为两篇分别抽取真实出现于合成段落的实体，写一个有依据的 merge 或 no_merge，再写 `entity_lookup`、`neighbors`、`relation_filter` 三个规格并运行 `--reuse`。期望 query_results.json 由脚本产生，第二篇元数据保持独立；故意把一条 quote 改词或错填 paragraph_id，应出现 `verified=false` 且不能 complete。

## Limits

本技能不解析 PDF 像素，不恢复未提供的图片、补充附件或底层实验/临床数据，不推断其中数值。行内公式/上下标可能已经线性化，应与 secondary-publisher.xml 核对。别名和关系语义仍需 Agent 阅读判断；脚本通过只证明结构与执行轨迹符合规则，不证明科学结论真实。正式对照、分数和 native trace 由平台生成，不预置答案或声称未测增益。
