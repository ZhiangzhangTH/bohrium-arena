# intro-writer 使用说明

## 用途

把「事实底稿/笔记」与「相关工作文献库（文本/JSON/BibTeX）」合成为可进入论文的引言四段（研究背景、相关工作、研究空白、贡献）与引用锚点表。适用于中文或英文科研论文的引言与相关工作起草、补引用、核对贡献等指令。

## 输入

- `/input/case.json`：`case_id`、`output_contract`、`questions`（可选）与材料说明。
- `/input/task.md`：具体交付要求。
- 事实底稿：本文的方法、图表、实验结果的笔记（`.md/.txt/.json`）。
- 文献库：他人工作的结构化记录（`.json/.md/.txt/.csv/.bib/.ris`）。

## 两遍执行

```bash
# 第一遍：发现材料、建缓存、生成分组候选、写契约骨架
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work

# Agent 通读 work/parse.json 与 work/related_work_candidates.json，完成分组比较、
# 空白推导与贡献对齐后，写 work/answers.json、work/contract_values.json、work/draft_spec.json

# 第二遍：合并契约、生成 DOCX 与 citation_anchors.csv、尝试真实渲染、审计
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
```

## 输出

- `result.json`：`case_id`、`status`、全部 `output_contract` 字段、`main_result`（四段 + 引用锚点）、`sources`、`uncertainty`、`change_records`、`artifacts`、`delivery`。
- `intro_draft.docx`：可编辑引言与相关工作草稿。
- `citation_anchors.csv`：论断↔引用↔证据逐条对照，可直接打开复核。
- `delivery_report.json`、`quality.json`。
- `preview/`：本运行时可产生的真实 DOCX→PDF 预览；无 LibreOffice/Word 时如实记录 unavailable。

## 契约值结构（work/contract_values.json）

键名来自 `output_contract`；五个规范键直接填写以下结构（也可用 `{"value": …, "evidence": […]}` 包裹）：

```json
{
  "background": {"text": "…", "claims": [{"text": "…", "citations": ["ref1"], "evidence": "…", "basis": "literature|author_judgment"}]},
  "related_work": {"grouping_dimensions": ["问题设定","方法路线","数据与评价"],
                   "groups": [{"name": "…", "dimension": "…", "comparison": "…",
                               "works": [{"ref_id": "ref1", "conclusion": "…", "applicability": "…", "limitation": "…", "differential": "…"}]}]},
  "research_gap": {"gap": "…", "derivation": [{"from_ref": "ref1", "cited_limitation": "…", "gap_point": "…"}],
                    "how_this_work_fills": "…", "author_judgment": ["…"]},
  "contributions": [{"id": "c1", "claim": "…", "method_evidence": "…", "figure_evidence": "…", "result_evidence": "…", "scope": "…"}],
  "citation_anchors": [{"anchor_id": "a1", "claim": "…", "citations": ["ref1"], "evidence": "…", "verified": "verified|unverified|author_judgment"}]
}
```

## 分组与比较规则

1. 按问题设定 / 方法路线 / 数据与评价三个维度分组，禁止按时间线罗列。
2. 同组内逐条写出结论、适用条件、局限，并在同一维度上写比较小结。
3. 转述必须回到原文；找不到原文时标 `verified:false`，不得改写为事实。

## 空白推导与贡献规则

- 空白只能从已引文献的共同限制、未覆盖场景或相互冲突结论推出；每条推导给出 `from_ref`。
- 本文填补方式与空白一一对应；无法由文献推出的判断写入 `author_judgment`。
- 每条贡献必须回指方法/图表/实验证据，并写明适用范围，不夸大。

## 异常处理

| 情况 | 处置 |
|---|---|
| 文献库为空 | result 标 partial，uncertainty 说明；背景与贡献只依据事实底稿写 |
| 引用查不到原文 | citation_anchor 标 unverified，不写成事实 |
| 目标格式未知 | 按通用学术引言四段 + 引用锚点输出，并标注格式未指定 |
| 空白缺依据 | 只写作者判断并标注，不虚构文献缺口 |
| 无 LibreOffice/Word | DOCX 仍交付，preview 如实标 unavailable，不伪造成功 |

## 限制

本 Skill 是结构化写作与证据管理脚手架，不做语义判定；科学结论的准确性依赖 Agent 通读原文与人工复核。结构合法、文件可打开不代表所有论断、引用与贡献在科学上正确。
