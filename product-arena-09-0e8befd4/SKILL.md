---
name: nanopub-extractor
description: 将真实科研 PDF 或结构化文本中的结论拆成单一、可独立判真假的科学断言，为每条断言绑定最小充分的直接或间接证据，程序回读 quote，保留完整论文 provenance 与独立 publication info，并导出稳定 ID 的规范化 JSON 和 RDF TriG。适用于 Nanopublication、断言拆分、证据核验、来源追溯；不用于无原文写作或凭常识补全。
---

# Nanopublication：原子断言、证据与来源闭环

目标不是把摘要换字段，而是形成可逐条复核的 `assertion → evidence → source → publication info` 链路。Agent 负责科学语义判断；脚本负责契约镜像、quote 回源、可复现检查与序列化。结构合法不等于科学内容正确。

## Runtime contract

- 输入为 `/input/case.json`、`/input/task.md` 和真实材料；先读实际文件，禁止按文件名、领域标签或记忆补造论文内容。
- 技能位于 `/skills/weekly-skill`；中间文件在 `/app/work`，实际交付在 `/app/output`。先保存诚实骨架，再增量完善。
- `result.json` 必须含 `case_id`、`status`、`case_status`、`parse`、`sources`、`uncertainty`、`change_records`，并把每个原始 `output_contract` 键以相同值同时放在根和 `contract_fields`。
- `parse.status` 仅为 `ok | partial | failed`；`status/case_status` 仅为 `complete | incomplete | blocked | failed`，两者不得混用。首遍骨架固定 `incomplete`。
- 第二遍任何必填契约值为 `null`、空字符串或空容器时，写显式 `missing_information[]` 对象（`field/required/phase/reason/action`）并置 `blocked`；不得写占位伪值或假报完成。顶层异常写含契约键的诚实 `failed result.json`，退出码 1。
- 总预算 900 秒、64 次模型请求、每次响应含推理至多 16384 tokens。优先原文核验与必填字段，可选 DOCX 不得挤占核心 JSON/TriG。
- 提交资源最多 50 个 UTF-8 文本文件，单文件不超过 500KB、总计不超过 2MB；不含软链接、二进制、`.log`、`.pyc`、`__pycache__`、测试夹具、`results/` 或 `outputs/`。运行产物由平台另行保留。

## Workflow

1. **建立契约与证据索引（第一遍）**

   ```bash
   python /skills/weekly-skill/scripts/main.py
   ```

   读取 `/app/output/result.json`、`work/source_index.json` 和按需选取的 `work/sources.jsonl` 行。脚本在解析前先写全键检查点；`result.json.sources` 仅保留定位与 300 字符短引，完整原文只在工作区索引中。不要一次性读取体量较大的 `work/parse.json` 或 `document.md`；先按 source_id、页码和章节选取相关段，再回读必要原文。PDF 的 `pN-bM` 是解析块 ID，`page` 是原 PDF 的 1-based 物理页。扫描页、低覆盖率、OCR 和字体问题保留在 `parse` 与 `uncertainty`。

2. **逐段拆成原子断言**

   每条 `assertions[]` 只表达一个可独立判真假的命题。`A improves F1 and reduces latency` 必须拆成两条；多对象、多效应、多时间点同理。保留 `subject/predicate/object/direction`，另存 `condition`（样品、人群、剂量、数据集、设置、时间窗）、`qualifier`（数值、单位、CI、p 值）、`scope`、`negated`、`modality`。不得把相关性改写成因果，不得把假设写成观察事实。谓词优先映射 `assets/relation-vocab.json`，原始措辞留在 `text`。

   使用稳定、局部唯一的 `a01, a02…`；重跑不得因列表排序改变同一断言的 agent ID。最终 URN 由脚本根据 case、agent ID、科学内容、证据和来源确定，内容改变时不会静默沿用旧纳米出版物 ID。

3. **绑定最小充分证据并区分证据类型**

   每条断言至少一个 `evidence_bindings[]`：`id/assertion_id/source_id/quote/position/evidence_type/relation/minimality_rationale`。

   - `direct`：一段最短连续原文自身同时覆盖主体、关系、客体及命题中的条件/限定；不得为了“最小”删去改变真假或方向的文字。
   - `inferred`：需要合并多个片段、计算差值或跨图表推理。绑定所有必要片段，在 `minimality_rationale` 写明推理步骤；不得冒称 direct。
   - `relation` 用 `supports | contradicts | context`。矛盾证据不得删除；没有支撑的断言保留在检查记录中，不作为已证实知识导出。

   `quote` 必须从声明的 `source_id` 逐字复制；脚本只在该来源内先精确、再空白规范化匹配，写 `verified`、`verification` 和字符范围。找不到不会偷偷换段或换论文。

4. **补齐来源与出版信息**

   `provenance` 固定保留 `title/authors/year/version/source_type/doi/url/identifier/input_path/source_sha256/license`。值只能来自原文、PDF 元数据或案例元数据；未报告字段为空字符串/空数组并写入 `uncertainty`，不得虚构 DOI、作者、年份、版本或许可证。每条纳米出版物的 JSON 与 TriG 都分设 `assertion`、`provenance`、`publication_info` 三个 named graph 对应结构，并记录来源标识、生成器和 quote 验证状态。

5. **写第二遍输入并合成**

   `/app/work/contract_values.json` 的键必须逐字等于当前 `output_contract`。典型值：

   ```json
   {
     "assertions": [{"id":"a01","subject":"SYNTHETIC-A","predicate":"decreases","object":"SYNTHETIC-B","condition":"synthetic condition","qualifier":"1 unit","text":"SYNTHETIC ONLY","negated":false,"modality":"observation"}],
     "evidence_bindings": [{"id":"b01","assertion_id":"a01","source_id":"实际索引ID","quote":"实际原文片段","position":{"block_id":"实际索引ID"},"evidence_type":"direct","relation":"supports","minimality_rationale":"单句包含完整命题"}],
     "provenance": {}, "quality_checks": [], "machine_readable_export": {}
   }
   ```

   有问答时另写 `/app/work/answers.json`，逐项包含 `question/answer/evidence/uncertainty`。随后运行：

   ```bash
   python /skills/weekly-skill/scripts/main.py --reuse
   ```

   生成 `result.json`、`nanopublications.json`、`nanopublications.trig`、`document.json/md`、质量与交付审计；可选生成 `assertion_list.md/docx`。`machine_readable_export` 由脚本重算，避免与清单漂移。

6. **独立重导出与回读**

   ```bash
   python /skills/weekly-skill/scripts/export_nanopub.py \
     --result /app/output/result.json \
     --out /app/output/nanopublications.json \
     --trig /app/output/nanopublications.trig
   ```

   用 JSON 解析器读取结果；TriG 含 `np:Nanopublication`、`np:hasAssertion`、`np:hasProvenance`、`np:hasPublicationInfo`。DOCX 的 PDF/PNG 预览须由运行时 office-renderer 实际生成；未生成则如实说明，不伪造预览。

## Validation

1. **原子性**：逐条问“能否单独为真或假”；若仍有两个独立效应、宾语或时间点，继续拆分，同时保留条件和限定。
2. **最小充分性**：direct quote 自身覆盖命题全部必要成分；inferred 显式列推理链与全部必要片段，不能只有关键词或数值残片。
3. **回源性**：每个 binding 的 `verified=true`，`source_id`、非空 `position`、字符范围与索引一致；抽样人工对照原文，尤其检查主体与关系方向。
4. **来源完整性**：title/authors/year/version/DOI/URL/identifier/hash/license 字段均存在；未报告与不确定值进入 `uncertainty`，置信度写 `confidence_basis` 而非无依据高分。
5. **契约与状态**：根字段与 `contract_fields` 深相等；首遍 `incomplete`，第二遍必填缺失 `blocked`，部分解析或未解决错误 `incomplete`，只有无缺口、无错误且 quote 全通过才可 `complete`。
6. **机器可读性**：实际解析 JSON，确认 `count == len(nanopublications)`、ID 唯一、证据类型正确；读回 TriG 三个图及 quote/provenance/publication info，重复运行同一内容时 ID 不变。`result.json.verification` 逐项列出实际检查、pass/fail 与统计，和 `delivery_report.json` 一致。

## Failure modes

| 症状 | 动作 |
|---|---|
| 无 case、材料缺失、JSON 损坏、加密 PDF 或全部解析失败 | 写 `status=failed`、`parse.status=failed`、具体 error 与缺失对象，退出 1；不猜正文。 |
| 扫描页无文本、OCR 不可用、字符覆盖率低 | 保留可用页，`parse.status=partial`，受影响页和人工接管位置写入 `uncertainty`；完成度不得高于 incomplete。 |
| quote 未命中声明来源 | 标 `verified=false` 与 `quote_not_verified`，回原块复制连续片段；不得换源冒充命中。 |
| 断言过宽、关系不在词表、主体不在引文 | 按 `quality_checks[].basis/suggestion` 修正；因果缺条件时补条件或降级为关联，而非删警告。 |
| 断言无证据或与证据冲突 | 标 `insufficient_evidence` 或 `contradicts`，保留冲突并降低状态；不得输出确定结论。 |
| 第二遍仍有必填键为 null/空 | 写 `missing_information` 对象并 `blocked`；根和 `contract_fields` 都保留该键。 |
| DOCX 或预览不可用 | 保留已验证 JSON/TriG/Markdown，记录真实异常；不得声称预览已生成。 |
| 接近 900 秒或 64 请求预算 | 停止可选渲染和扩写，运行 `--reuse` 保存现有诚实结果；说明未覆盖范围。 |

## Minimal SYNTHETIC call

以下仅演示接口，不是正式案例或科学事实：输入 `case.json`、一篇含句子 “SYNTHETIC-A decreased SYNTHETIC-B by 1 unit under synthetic condition.” 的 UTF-8 文本；先运行第一遍，取得该句的 `source_id`，按上述结构写一个 decreases 断言与 direct binding，再运行 `--reuse`。期望脚本实际回读 quote 并同时产出 JSON/TriG；若改掉 quote 中任一词，应出现 `verified=false`，不得仍为 complete。

## Limits

PDF 多栏阅读顺序、复杂表格、旋转页和图像内数值可能需要视觉人工复核；OCR 与标题/作者启发式不等于元数据权威核验。自动检查能发现缺链、未命中和部分过宽断言，不能证明科学命题为真。正式对照、分数和平台 native trace 由评测器产生，本技能不预置答案或伪造增益。
