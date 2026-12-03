---
name: nanopub-extractor
description: 将科研论文（PDF 或结构化文本）中的关键结论拆成可独立判断真假的原子科研断言，为每条断言绑定最小充分证据片段与可定位的原文位置，记录论文/作者/年份/版本来源，运行可复现质量检查，并导出规范化的 JSON/JSON-LD 风格 nanopublications.json 与可编辑 DOCX/Markdown 断言清单。适用条件：用户提供真实论文材料并要求知识结构化、Nanopublication 生成、断言拆分、证据绑定、来源追溯或机器可读导出时使用；不用于无源文件的凭记忆写作、单纯润色或参考文献格式转换。
---

# Nanopublication 断言抽取与证据绑定

本技能把论文结论转化为“断言—证据—来源”三者闭合、可机器读取的知识单元。核心目标四点：**拆得细**（复合句拆成若干各自可判真假的断言）、**对得上**（每条断言绑定真正支撑它的最小证据片段并可指出位置）、**追得回**（断言/证据/论文/作者/年份/版本链路完整）、**读得懂**（导出符合约定字段与序列化形态，下游程序直接解析）。

两遍工作流：第一遍用脚本建立交付骨架、缓存材料并解析 PDF 段落；第二遍由 Agent 拆分断言、绑定证据、写来源与质量检查，再 `--reuse` 合成最终产物。

## 0. Harbor 运行契约（必须遵守）

- 评测器把本 Skill 安装到 `/skills/weekly-skill`，用官方 DeepSeek Harness 对 3 个固定案例各跑 3 次重复。
- 运行期输入是 `/input/case.json` 与 `/input/task.md`；PDF 为原文，**没有预抽取答案层**。必须读取真实文件，不按文件名或领域标签补造内容。
- 工作目录 `/app/work`；真实产物写 `/app/output`，其中 `result.json` 必须包含全部原始 `output_contract` 字段与 `case_id`。
- `result.json` 必须包含诚实 `status`、`sources`、`uncertainty`、`change_records`。
- 可编辑 Office 产物须配真实渲染的 PDF/PNG 预览；本地无渲染器时保留可编辑文件并如实标注预览未生成，不得伪造图片或成功状态。
- Skill 资源 ≤50 个 UTF-8 文本文件、单文件 ≤500 KB、总量 ≤2 MB、无软链接；Skill 内不放 `.log`、二进制、缓存、测试夹具、`results/`、`outputs/`、`__pycache__`。
- 不伪造正式案例答案、分数或日志。失败/部分完成要说明原因和可人工接管的位置。

## 1. 输入与边界

先读 `/input/task.md`、`/input/case.json` 和材料。以 `case.json` 的 `case_id`、问题列表、材料路径与 `output_contract` 为契约。`SKILL_DIR` 表示已加载技能目录（平台为 `/skills/weekly-skill`），产物写 `/app/output`，中间文件写 `/app/work`。

适用边界：结论/方法/结果段的断言化、页级证据回链、来源元数据与机器可读导出。图内曲线与位图文字不推断科学含义；扫描页无文本层时明确标注未恢复。

## 2. 标准执行流程

### 第一步：建立交付骨架并解析段落

```bash
python /skills/weekly-skill/scripts/main.py
```

该命令完成输入发现、材料摄取、PDF 段落解析、契约字段初步映射与交付骨架。它先写含全部契约键的 partial `result.json`，解析结果写入 `/app/output/document.json`、`document.md`、`quality.json`，材料缓存写 `/app/work/parse.json`。局部失败保留可用文件并降低状态，不删已完成的正文。

### 第二步：对照原文拆断言、绑证据、写来源

读取 `/app/output/document.md` 与 `/app/work/parse.json`，逐段执行下面的拆分与绑定规则，把完整结果写入 `/app/work/contract_values.json`；有问答时写 `/app/work/answers.json`。键名必须来自当前 `output_contract`。

`answers.json` 形状：

```json
[{
  "question": "当前案例原问题",
  "answer": "完整、直接回答；保留条件、数字、单位和限制",
  "evidence": [{"source_id": "p2-b4", "quote": "该块中可逐字定位的原文"}],
  "uncertainty": "材料缺口或冲突；没有则为空字符串"
}]
```

`contract_values.json` 形状与字段字典见 `references/usage.md`；五个典型键是 `assertions`、`evidence_bindings`、`provenance`、`quality_checks`、`machine_readable_export`。`machine_readable_export` 可写 `{}`，脚本会从断言/证据/来源数据重算，避免导出与清单漂移。

### 第三步：合成与导出

```bash
python /skills/weekly-skill/scripts/main.py --reuse
```

主流程合并 Agent 值、运行可复现质量检查、组装最终 `result.json`，并生成：

- `assertion_list.md` 与 `assertion_list.docx`：同一份断言清单的可读 Markdown 与可编辑 DOCX；
- `nanopublications.json`：规范化 JSON/JSON-LD 风格导出，每条含稳定标识符与置信度依据；
- `delivery_report.json`：契约与文件覆盖审计。

### 第四步：交付前检查

```bash
python /skills/weekly-skill/scripts/export_nanopub.py \
  --result /app/output/result.json --out /app/output/nanopublications.json
```

检查 `delivery_report.json` 的 `status` 是否为 `complete`，逐项处理 failed/warn。`complete` 只表示公开契约与文件覆盖通过，不代表科学语义必然正确。

## 3. 断言拆分规则（拆得细）

1. **单句单断言**：一个可独立判真假的命题对应一条断言；一段含 3 个命题就拆成 3 条。
2. **保留条件与限定范围**：`condition` 记录人群/剂量/数据集/实验设置/时间窗口；`qualifier` 记录效应量、置信区间、p 值、单位等限定。条件与限定从命题主干分离，但不得丢失。
3. **保留主体与关系方向**：`subject` 是命题关于的实体，`object` 是关联实体/值；`direction` 明确 `subject_to_object` 或 `object_to_subject`；被动句转换为主动方向或显式标注。
4. **处理并列**：并列的多个宾语/多个结果拆成多条断言，每条只含一个可判定命题（如“A 提高准确率并降低延迟”拆成两条）。
5. **处理因果与对比**：因果（导致/抑制/激活/改善）与对比（优于/低于/不同于）必须落在受控关系词表中，且证据需同时覆盖原因/条件与结果/对比对象；不能从相关性推断因果时，用 `associated_with`/`correlates_with` 并把因果词放入 `text` 中保留。
6. **否定与模态**：`negated` 记录否定，`modality` 区分 `assertion`（作者陈述事实）、`hypothesis`、`suggestion`、`observation`、`prediction`。推测性结论不得写成确定性断言。
7. **不编造**：原文没有的命题不写；无法拆分或无法判断的段落在 `quality_checks` 中说明。

## 4. 最小充分证据绑定规则（对得上）

1. **直接证据** `evidence_type: "direct"`：引文片段本身就陈述了该断言（含 subject、predicate，以及存在时含 condition/qualifier）。取“最小充分”片段——足够判定真假的最短连续原文，而不是整段摘要。
2. **间接推论** `evidence_type: "inferred"`：断言需要额外一步推理（如合并两句、跨图表读数、把表格数值转成结论）。推理步骤写进 `minimality_rationale`，不得伪装成直接证据。
3. **位置可指**：每条 binding 带 `source_id`（`pN-bM` 或 `<file>#pN`）与 `position`（`page`/`block_id`/`bbox`/`char_start`/`char_end`）；page 是 1-based 物理页，不是数组下标。
4. **逐字核对**：quote 必须能在 `document.md` 对应块中逐字定位；无法定位的 quote 保留并标 `verified:false`（在 `minimality_rationale` 或 `quality_checks` 中说明），不得把未核实内容写成事实。
5. **冲突标注**：binding 的 `relation` 用 `supports`/`contradicts`/`context`；发现断言与证据冲突时，不删除断言，改标 `contradicts` 并进 `quality_checks`。

## 5. 受控关系词表

谓词优先映射到 `assets/relation-vocab.json`：因果（causes/increases/decreases/improves/prevents/inhibits/activates/regulates/produces）、关联（correlates_with/associated_with/predicts）、分类（is_a）、属性（has_property）、部分-整体（has_part/is_part_of/contains）、对比（outperforms/differs_from/equals）、方法（measures/evaluates/applies_to）、认识（reports/observes/demonstrates/suggests）。原始措辞保留在 `text`；不在词表中的谓词触发 `relation_type_error` 质量检查并建议最近映射。

## 6. 字段字典（读得懂）

`assertions[]`：`id`、`subject`、`predicate`、`object`、`direction`、`negated`、`modality`、`condition`、`qualifier`、`scope`、`text`、`source_ids`、`confidence`、`confidence_basis`、`identifier`。
`evidence_bindings[]`：`id`、`assertion_id`、`source_id`、`quote`、`position`、`evidence_type`、`relation`、`minimality_rationale`。
`provenance`：`title`、`authors`、`year`、`version`、`source_type`、`doi`、`url`、`identifier`、`input_path`。
`quality_checks[]`：`id`、`assertion_id`、`check_type`、`severity`、`verdict`、`basis`、`detail`、`suggestion`。
`machine_readable_export`：`@context`、`schema`、`case_id`、`generated_at`、`count`、`nanopublications[]`（每条含 `@id`、`identifier`、`assertion`、`evidence`、`provenance`、`confidence`）。

完整定义与必填项见 `assets/assertion-schema.json`、`assets/result.schema.json`、`references/usage.md`。

## 7. 质量检查规则（可复现判定）

`scripts/main.py:auto_quality_checks` 在第二遍自动运行，Agent 的手工检查追加在其后，不覆盖：

| check_type | 可复现判定 |
|---|---|
| `overbroad` | 谓词在强因果/对比词集内，且 `condition` 与 `qualifier` 同时为空 → 未限定全称断言过宽 |
| `insufficient_evidence` | 无任何 binding 引用该断言；或仅有 indirect binding 且 quote < 15 字符 |
| `subject_confusion` | 归一化 subject 不出现在支撑引文中；或 subject == object（三元组无方向） |
| `missing_source` | 任一 binding 缺 `source_id`/`evidence_id` 或缺 `position` |
| `relation_type_error` | 谓词不在 `assets/relation-vocab.json` |

每条检查带 `basis`（触发规则）、`verdict`（pass/fail）、`suggestion`（修改建议）。

## 8. 导出 schema（JSON 稳定字段）

`nanopublications.json` 顶层：`@context`、`schema: "nanopub-extractor/1.0"`、`case_id`、`generated_at`、`count`、`nanopublications`、`quality_checks`。每条 nanopublication：`@id`（`urn:nanopub:<case_id>:<assertion_id>:<sha1-16>`，稳定可去重）、`identifier`、`assertion`、`evidence`、`provenance`、`confidence`（`level` + `basis`）。字段序列化一律 UTF-8、2 空格缩进，下游可直接 JSON 解析。

## 9. 异常处理

| 情况 | 处置 |
|---|---|
| 无材料 / 加密 / 损坏 PDF | 写 failed 结果与具体原因，不猜正文 |
| 扫描件无文本层且无 OCR 引擎 | 受影响页标未恢复，其余页继续交付；`uncertainty` 写明 |
| 证据跨图表 / 数值只在位图内 | 保留题注、页码与 bbox，标 `evidence_type: "inferred"` 并说明需视觉复核 |
| 断言找不到支撑片段 | 不删除断言；`evidence_bindings` 留空并触发 `insufficient_evidence`，或标 `inferred` 且给出推理步骤 |
| 断言与证据冲突 | binding 标 `contradicts`，`quality_checks` 记录冲突内容与位置 |
| 契约字段缺失 / 无自动映射 | Agent 从原文填写；未填则 partial 并在 delivery report 列 missing，不省略该键 |
| 渲染器缺失或超时 | DOCX 仍交付，预览状态如实标 failed，不伪造图片 |
| 超时或预算不足 | 使用已有 partial/complete 文件说明覆盖范围，不重新开始空结果 |

## 10. 最小调用示例（仅说明接口，不是正式案例结果）

输入目录含 `case.json`、真实论文 PDF、`task.md`：

```bash
python /skills/weekly-skill/scripts/main.py
# Agent 读 document.md + parse.json，写 work/answers.json + work/contract_values.json
python /skills/weekly-skill/scripts/main.py --reuse
python /skills/weekly-skill/scripts/export_nanopub.py \
  --result /app/output/result.json --out /app/output/nanopublications.json
```

示意断言（**仅示例**，数值与 ID 不是正式案例结果）：

```json
{
  "assertions": [
    {"id": "a01", "subject": "示例药物", "predicate": "reduces", "object": "收缩压",
     "condition": "在高血压患者中", "qualifier": "平均降低 8.2 mmHg（95% CI 6.1-10.3）",
     "direction": "subject_to_object", "text": "在高血压患者中，示例药物使收缩压平均降低 8.2 mmHg。"},
    {"id": "a02", "subject": "示例模型", "predicate": "outperforms", "object": "基线模型",
     "condition": "在示例数据集上", "qualifier": "F1 提高 3.1 个百分点",
     "direction": "subject_to_object", "text": "在示例数据集上，示例模型的 F1 比基线模型高 3.1 个百分点。"},
    {"id": "a03", "subject": "示例指标 A", "predicate": "associated_with", "object": "示例结局 B",
     "condition": "", "qualifier": "相关系数 r=0.42", "direction": "subject_to_object",
     "text": "示例指标 A 与示例结局 B 相关（r=0.42），作者未声称因果。"}
  ],
  "evidence_bindings": [
    {"id": "b01", "assertion_id": "a01", "source_id": "p2-b1",
     "quote": "示例药物使收缩压平均降低 8.2 mmHg（95% CI 6.1-10.3）。",
     "position": {"page": 2, "block_id": "p2-b1"}, "evidence_type": "direct", "relation": "supports"},
    {"id": "b02", "assertion_id": "a02", "source_id": "p4-t1",
     "quote": "示例模型 F1=0.912，基线 F1=0.881。",
     "position": {"page": 4, "block_id": "p4-t1"}, "evidence_type": "inferred",
     "relation": "supports", "minimality_rationale": "由表格两行数值相减得到 3.1 个百分点"}
  ]
}
```

示意 `result.json` 形状（**仅示例**）：

```json
{"case_id": "demo", "status": "partial", "main_result": {"assertions": [], "evidence_bindings": [], "provenance": {}, "quality_checks": [], "machine_readable_export": {}}, "sources": [], "uncertainty": [], "delivery": {"status": "partial", "summary": {"contract_missing": ["assertions"]}}}
```

## 11. 方法与已知限制

采用 layout-aware PDF 段落解析（栏缝检测、带状 XY-cut 阅读顺序、页眉页脚剔除、表格坐标聚类）、两遍契约内核、程序化质量检查、稳定 URN 标识与 JSON-LD 风格导出；设计说明见 `references/usage.md`。

三栏以上、旋转页、纯图片表格与复杂矢量图仍可能退化；启发式标题/作者识别不等同人工元数据校对。结构合法与公开检查通过不证明所有科学语义正确。OCR 与 DOCX→PDF 渲染不在本机验证范围内，运行时如实标注。
