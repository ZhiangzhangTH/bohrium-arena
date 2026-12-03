---
name: paper-structured-notes
description: 把真实论文（主要输入 PDF，也可能为结构化文本）转成与论文自身章节一致、字段齐备、可检索、可回原文的结构化笔记。产出章节对齐笔记（按原文章节提炼目的/方法/结果/结论并保留承接关系）、统一字段论文卡片、知识点条目与来源回链，并生成可编辑 DOCX/Markdown；每条关键笔记用 page/paragraph/section/figure/table 锚点指回原文并机器核验。用于用户提供论文 PDF/文本并要求文献总结、结构化阅读笔记、论文卡片、知识点提取、原文问答或可核对阅读笔记时。不用于无源文件的凭记忆写作、单纯语言润色、参考文献格式转换、生成/合并 PDF，或制作 PPT（PPT 归 paper-evidence-slides 处理）。
---

# 文献总结与结构化笔记（paper-structured-notes）

本技能先把题面要求的交付物做完，再逐条核对“对得上 / 留得住 / 找得回 / 用得上”。默认产物包括 `result.json`、`structured_notes.docx`、`structured_notes.md`、`paper_card.json`、带锚点的 `document.json/document.md`、`quality.json`、`verification.json` 与 `delivery_report.json`。不得用一段压缩后的通读摘要代替结构化笔记，也不得因局部核验失败删除已经完成的正文、表格或笔记。

## 1. 输入与边界

先读取实际 `/input/task.md`、`/input/case.json` 与材料 PDF。以 `case.json` 的 `case_id`、`questions`、`output_contract` 为契约，以 `task.md` 的具体交付要求确定需要生成的文件。正式材料没有预提取答案层；不得根据文件名、领域标签或本说明中的示例补造内容。

适用边界：论文文字与结构提取、章节对齐笔记、论文卡片、知识点提取、基于原文的问答。图表和公式只做结构识别，不推断其科学含义。多份 PDF 默认解析主文档，其他文件写入不确定性；需要合并时由任务明确指定。

## 2. 标准执行流程（两遍）

`SKILL_DIR` 表示已加载技能目录；平台安装位置为 `/skills/weekly-skill`。所有运行产物写入 `/app/output`，中间文件写入 `/app/work`。

### 第一遍：建立骨架并解析 PDF

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work
```

该命令完成：输入发现（case.json/task.md/PDF）、PDF 解析（章节/段落/表格/公式/参考文献 + 页码与 bbox 锚点）、源文回读（`verify.py`）、契约骨架写入与交付覆盖审计。它会写一版含全部 `output_contract` 键的 partial `result.json`；解析或回读局部失败时保留可用文件并降级 status，不重新开始空结果。

### 第二遍：Agent 按原文写笔记，再合成

先读 `/app/output/document.md` 与 `/app/output/document.json`，建立“论文实际章节 → 笔记条目 → 原文证据”清单。几何解析器不能推断研究问题、方法条件或任务专用总结，这些必须由 Agent 从原文填写到 `/app/work/contract_values.json`（键名来自当前 `output_contract`；模板见 `assets/notes-template.json`）：

```json
{
  "section_aligned_notes": [
    {
      "id": "s1",
      "section": "1 Introduction",
      "purpose": "示例：引出研究缺口（此处为格式示例，不是正式答案）",
      "method": "",
      "result": "",
      "conclusion": "示例：指出本文目标并衔接方法章节",
      "evidence": [{"source_id": "p1-b2", "quote": "替换为对应原文短引，必须逐字可定位"}]
    }
  ],
  "paper_card": {
    "research_question": "示例：原文提出的研究问题",
    "data": "示例：数据集与样本量",
    "method": "示例：方法名与关键条件",
    "conditions": "示例：让结论成立的前提；未报告写未报告",
    "main_findings": "示例：带数字与单位的主要发现",
    "limitations": "示例：作者报告的局限",
    "evidence": {
      "research_question": [{"source_id": "p1-b3", "quote": "示例引文"}],
      "data": [{"source_id": "p4-t1", "quote": "示例引文"}],
      "method": [{"source_id": "p3-b1", "quote": "示例引文"}],
      "main_findings": [{"source_id": "p5-t2", "quote": "示例引文"}],
      "limitations": [{"source_id": "p6-b2", "quote": "示例引文"}]
    }
  },
  "knowledge_points": [
    {
      "id": "kp1",
      "type": "concept",
      "term": "F1 score",
      "aliases": ["F1", "F-measure"],
      "statement": "示例：精确率与召回率的调和平均",
      "evidence": [{"source_id": "p2-b1", "quote": "示例原文定义"}]
    }
  ]
}
```

问答任务把完整答案写入 `/app/work/answers.json`（模板见 `assets/answers-template.json`）：

```json
[{
  "question": "当前案例的原问题",
  "answer": "完整、直接回答；保留条件、数字、单位和限制",
  "evidence": [{"quote": "该块中可逐字定位的原文", "source_id": "p2-b4"}],
  "uncertainty": "材料缺口或冲突；没有则为空字符串"
}]
```

然后合成：

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
```

`--reuse` 按 PDF SHA-256 复用 `work/parse/*`，避免重复耗时。合成时脚本会：

- 把原 `output_contract` 的每个键保留在 `result.json` 顶层与 `contract_fields`；
- 把四个笔记对象提升进 `main_result`（`section_aligned_notes / paper_card / knowledge_points / source_backlinks`），与解析结构并列；
- 对每条 evidence 的 `quote` 在解析文本中逐字检索，回填 `source_id/page/bbox/kind` 并标 `verified`；未命中标 false 并写 note，不把未核实内容写成事实；
- 生成 `structured_notes.docx`、`structured_notes.md`、`paper_card.json`；有 LibreOffice/Word 时再生成 `preview/` 的真实 PDF/PNG，没有时写 `preview/render_report.json`（status=unavailable）并明示。

### 交付前检查

`delivery_report.json` 的 `status` 应为 `complete`（或明确 partial 原因）。`complete` 只表示公开契约与文件覆盖检查通过，不代表隐藏评分或科学内容必然正确。

## 3. 章节对齐规则（对得上）

1. 骨架来自 `document.json` 的 `sections[].path`（如 `1 Introduction`、`2.1 Data`），不是通用“背景-方法-结果-结论”模板。论文没有的章节不得虚构。
2. 每个章节条目写四个槽位，按原文该节的论证填：
   - `purpose` 目的：本节在全文论证中的作用/要回答的问题；
   - `method` 方法：本节采用的做法/设计（没有则空字符串）；
   - `result` 结果：本节得到的内容/数据/论点（没有则空字符串）；
   - `conclusion` 结论：本节结论，以及它如何承接下一节（保留承接关系）。
3. `section` 字段必须能对应到 `document.json` 的某个 section path；若标题识别不准，Agent 以原文标题为准写回，但要在 uncertainty 说明差异。
4. 摘要、引言、方法、结果、讨论、局限等章节各自独立成条；无法归入某节的通篇性结论放入对应章节或 paper_card，不单独堆一个“总结”。

## 4. 论文卡片统一字段字典（留得住）

字段定义见 `assets/paper-card-fields.json`，六字段：

| key | 含义 | 必填 | 锚点粒度 |
|-|-|-|-|
| `research_question` | 研究问题/目标，保留条件限定 | 是 | 摘要/引言段落级 |
| `data` | 数据：样本/数据集/来源/划分/预处理 | 是 | 方法/实验章节，指到表或段落 |
| `method` | 方法：模型/参数/基线/指标 | 是 | 方法/模型章节 |
| `conditions` | 结论成立的前提条件（假设/适用范围） | 否 | 实验设置/局限章节 |
| `main_findings` | 主要发现：数字、单位、对比结论 | 是 | 结果章节，指到表/图/段落 |
| `limitations` | 作者报告的局限/适用边界 | 是 | 讨论/局限/结论章节 |

规则：字段值必须来自原文；未报告就写“未报告”，不得补造；区分作者结论与 Agent 分析。`conditions` 是“让结论成立的前提”的显式位置，能写就写。

## 5. 知识点条目规则（用得上）

每个条目：`id / type / term / aliases / statement / evidence`。

- `type` ∈ `concept | variable | method | conclusion | term`。
- `term` 用规范表述，`aliases` 收集缩写与同义（如 F1、F-measure），同一条目只列一次，避免重复。
- `statement` 一句可检索的定义/变量含义/方法要点/结论；同一概念在文中出现多义或矛盾时拆成多条并用 evidence 区分，不强行合并。
- 结论条目写作者明确结论；推测与 Agent 观察不得写成结论条目。

## 6. 锚点格式（找得回）

- `page`：1 起物理页序（含封面），不是印刷页码。
- `source_id`：正文块 `p{page}-b{序号}`；表格 `p{page}-t{序号}`；与 `sources[]` 的 `id` 一致。
- `bbox`：`[x0,y0,x1,y1]`，PDF point，原点页面左上。
- 每条回链含 `note_ref / note_kind / source_id / quote / page / bbox / kind / verified`。
- `verified=true` 表示引文在解析文本中逐字命中；否则 false 并写 note。引文须是原文短引（含数字/单位），不是改写。

## 7. 输出契约（result.json）

| 字段 | 内容 |
|-|-|
| `case_id` | 输入案例标识 |
| `status` | `success` / `partial` / `failed`，与产物和不确定性一致 |
| 原 `output_contract` 的每个键 | 顶层原样保留，填入结构化结果或任务专用值 |
| `answers[]` | 每个问题的完整答案、证据及不确定性 |
| `main_result` | `title/authors/abstract/sections/tables/logical_tables/equations/references/figures/running_heads/blocks/markdown` + `section_aligned_notes/paper_card/knowledge_points/source_backlinks` |
| `sources[]` | 每个正文块和表格的 `id/page/bbox/kind/section/text` |
| `quality` | 字符覆盖、阅读顺序、表格/公式/参考文献/OCR 统计 |
| `uncertainties[]` | 未报告、材料冲突、OCR、图片表格、公式乱码、渲染未生成等 |
| `artifacts` | 实际生成的独立交付文件 |
| `contract_fields` | 原契约键与最终值的镜像 |
| `contract_provenance` | 带 `{"value","evidence"}` 写法时的证据核验结果 |
| `delivery` | 契约缺口与失败检查摘要 |
| `change_records[]` | 解析、回读、组装、DOCX、渲染、审计事件 |

## 8. 异常处理

| 情况 | 处置 |
|-|-|
| 无 PDF、加密或损坏 PDF | 写 `status=failed` 和具体原因，不猜正文 |
| 扫描页且无 OCR 引擎 | 受影响页标为未恢复；其他页继续交付 |
| 图片型表格、复杂矢量图 | 保留文字/题注和位置，标明未还原结构 |
| 公式字体缺 ToUnicode | 保留原字符和页码，不用 LaTeX 猜写 |
| 契约字段无自动映射 | 由 Agent 从原文填写；未填则 partial，不省略该键 |
| 引文未命中 | 标 `verified:false` 并写 note，不把未核实内容写成事实 |
| 双栏错序/阅读顺序违例 | 记录进 quality 与 uncertainties，人工复核位置写清 |
| 渲染器缺失或超时 | DOCX/Markdown 仍交付，preview 状态明示 unavailable/failed |
| 超长文或预算不足 | 使用已有 partial/complete 文件，说明覆盖范围，不重新开始空结果 |
| 非中文论文 | 同样按章节/字段处理；笔记语言可与输入一致，术语保留原文，不强制翻译 |

## 9. 最小调用示例（仅说明接口，示意值不是正式案例）

输入目录含 `case.json`、`task.md` 与实际论文 PDF。普通解析：

```bash
python "$SKILL_DIR/scripts/main.py" --input ./demo-input --output ./demo-output --work ./demo-work
```

Agent 写 `demo-work/contract_values.json` 与 `demo-work/answers.json` 后合成：

```bash
python "$SKILL_DIR/scripts/main.py" --input ./demo-input --output ./demo-output \
  --work ./demo-work --reuse
```

示意输出形状（数值与 ID 不是正式案例结果）：

```json
{"case_id":"demo","status":"success","main_result":{"title":"示例论文","section_aligned_notes":[],"paper_card":{},"knowledge_points":[],"source_backlinks":[]},"sources":[],"uncertainties":[],"delivery":{"status":"complete"}}
```

## 10. 依赖与提交资源约束

Python ≥3.10，核心依赖见 `requirements.txt`：PyMuPDF、python-docx；扫描页 OCR 组件 rapidocr-onnxruntime/onnxruntime 为可选。脚本运行不需要网络。

```bash
python -m pip install -r "$SKILL_DIR/requirements.txt"
```

提交包只含 `SKILL.md` 与必要文本资源，不含论文、预制答案、正式案例输出、缓存或测试镜像。遵循平台限制：最多 50 个 UTF-8 文本文件，单文件 500 KB、总量 2 MB，无符号链接。不要使用 `.log`、PDF/PNG、`.pyc`、`__pycache__`、`.git`、`results/` 或 `outputs/` 作为 Skill 资源；运行时产物由平台独立保留。`SKILL.md` 首字节为 `---`，frontmatter 仅含 `name` 和 `description`。
