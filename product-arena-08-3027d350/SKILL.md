---
name: paper-evidence-slides
description: 将科研 PDF 完整组织为结构化解析结果，并在任务要求时生成可编辑学术 PPTX；重建双栏/多栏阅读顺序，提取标题、作者、摘要、章节、表格、公式、图表题注、脚注和参考文献，保留物理页码与 bbox 证据，支持扫描件 OCR 降级、契约字段补全、逐页原生讲稿/备注、证据映射及真实 PDF/PNG 渲染预览。用户提供论文 PDF 并要求文献解析、结构化提取、原文问答、可核对阅读笔记或论文汇报 PPT 时使用。不用于无源文件的凭记忆写作、单纯语言润色、参考文献格式转换或生成/合并 PDF。
---

# 论文完整解析与证据型学术演示

本技能首先完成题目要求的交付物，再检查事实与版面。默认产物包括 `result.json`、完整 `document.json`、带锚点的 `document.md`、质量报告和源文回读报告；仅当实际任务要求 PPT/幻灯片时，追加 `presentation.pptx`、`evidence_map.json` 和真实渲染预览。不得用一段通用摘要代替结构化结果，也不得因局部核验失败而删除已经完成的正文、表格或其他产物。

## 1. 输入与边界

先读取实际 `/input/task.md`、`/input/case.json` 和 PDF。以 `case.json` 的 `case_id`、问题列表、材料路径及 `output_contract` 为契约，以 `task.md` 的具体交付要求确定需要生成的文件。正式材料没有预提取答案层；不得根据文件名、领域标签或本说明中的示例补造内容。

适用边界：文字与结构提取、页级证据回链、基于原文的问答，以及明确要求的论文汇报演示。图表和公式只做结构识别，不推断其科学含义。多份 PDF 默认解析主文档，其他文件在不确定性中列出；需要合并时由任务明确指定。

## 2. 标准执行流程

`SKILL_DIR` 表示已加载技能目录；平台安装位置为 `/skills/weekly-skill`。所有运行产物写入 `/app/output`，中间文件写入 `/app/work`。

### 第一步：立即建立完整交付骨架并解析

```bash
python /skills/weekly-skill/scripts/main.py --overlay
```

该命令完成输入发现、PDF 解析、页码/bbox 回读、契约字段初步映射和交付覆盖审计。它先写一版含全部契约键的 partial `result.json`，再逐步替换；解析、渲染或审计局部失败时保留可用文件并降低状态。

### 第二步：对照任务补齐内容，而非只做核验

读取 `/app/output/delivery_report.json` 与 `/app/output/document.md`，建立“任务要求 → 字段/文件 → 原文证据”清单。优先补齐缺失字段、未答问题、章节、表格、公式、参考文献和指定可编辑产物。

几何解析器不能推断研究问题、贡献或任务专用总结。需要这些字段时，由 Agent 根据原文填写 `/app/work/contract_values.json`：

```json
{
  "research_question": {
    "value": "填入原文实际研究问题；此处仅为格式示例",
    "evidence": [{"source_id": "p1-b6", "quote": "替换为该来源块中的原文短引"}]
  },
  "limitations": {
    "value": "填入作者实际报告的限制；未报告时明确写未报告",
    "evidence": [{"source_id": "p4-b2", "quote": "替换为对应原文短引"}]
  }
}
```

键名必须来自当前 `output_contract`，不要照搬示例键。若不需要证据对象，也可直接使用 JSON 值。原契约键同时保留在顶层和 `contract_fields`，任务专用值优先于自动字段映射。

问答任务把完整答案写入 `/app/work/answers.json`：

```json
[{
  "question": "当前案例的原问题",
  "answer": "完整、直接回答；保留条件、数字、单位和限制",
  "evidence": [{"source_id": "p2-b4", "quote": "该块中可逐字定位的原文"}],
  "uncertainty": "材料缺口或冲突；没有则为空字符串"
}]
```

答案数量必须覆盖全部问题。无法定位的引文会保留并标为 `verified:false`，不得将未核实内容写成事实。

### 第三步：仅在任务要求时生成学术 PPT

先根据论文的实际论证顺序设计 `/app/work/slide_plan.json`。通常覆盖研究背景、问题、方法、关键结果、对照/消融、局限与结论，但论文没有的章节不得虚构。每页包含 1–4 项完整论断；每项论断必须有来源 ID 和原文短引。结构由 `assets/slide-plan.schema.json` 定义。

```json
{
  "deck": {"title": "示例论文标题", "subtitle": "示例用途，不是正式案例"},
  "slides": [{
    "id": "s01",
    "title": "示例：主要结果",
    "claims": [{
      "id": "c01",
      "text": "示例论文报告的 F1 为 0.912。",
      "speaker_notes": "这里写本页完整口语讲稿，并解释该结果的条件。",
      "evidence_ids": ["p2-t1"],
      "evidence": [{"evidence_id": "p2-t1", "quote": "替换为包含 0.912 的原文短引"}]
    }]
  }]
}
```

```bash
python /skills/weekly-skill/scripts/main.py --reuse-parse --require-slides
```

主流程会调用 `build_slides.py` 和 `render_slides.py`，生成：

- `presentation.pptx`：16:9，标题、正文、形状和页脚均为原生可编辑对象，不是整页截图；
- 每页原生 `notesSlide`：完整讲稿、`slide_id`、来源 ID、物理页码和短引；
- `evidence_map.json`：`slide_id → claim_id → evidence_id → page/bbox/quote/verified`；
- `preview/presentation.pdf`、逐页 PNG、联系表及 `render_report.json`：由最终 PPTX 实际导出，不是 HTML 或设计稿的替代预览。

若幻灯片计划未通过校验，应修正后重跑；已有解析产物仍保留。图内曲线和文字若来自论文位图，不声称可逐项编辑。

### 第四步：交付前做覆盖检查

```bash
python /skills/weekly-skill/scripts/audit_delivery.py \
  --result /app/output/result.json --case /input/case.json \
  --task /input/task.md --output-dir /app/output \
  --report /app/output/delivery_report.json
```

必须逐项处理失败检查。`complete` 只表示公开契约与文件覆盖检查通过，不代表隐藏评分或科学内容必然正确。

## 3. 输出契约

`result.json` 至少保留：

| 字段 | 内容 |
|---|---|
| `case_id` | 输入案例标识 |
| `status` | `success`、`partial` 或 `failed`，与实际产物和不确定性一致 |
| 原 `output_contract` 的每个键 | 顶层原样保留，填入对应结构化结果或任务专用值 |
| `answers[]` | 每个问题的完整答案、证据及不确定性 |
| `main_result` | `title/authors/abstract/sections/tables/logical_tables/equations/references/figures/running_heads/blocks/markdown` |
| `sources[]` | 每个正文块和表格的 `id/page/bbox/kind` |
| `quality` | 字符覆盖、阅读顺序、表格、公式、参考文献、OCR 和字形统计 |
| `uncertainties[]` | 未报告、材料冲突、OCR、图片表格、公式乱码及未覆盖范围 |
| `artifacts` | 实际生成的独立交付文件 |
| `change_records[]` | 初始化、解析、回读、组装、幻灯片、渲染和审计事件 |
| `delivery` | 契约缺口和失败检查摘要 |

正文块使用 1-based 物理页码，不将印刷页码当作数组索引。每个块包含 `id/page/bbox/type/role/column/section/text/raw/markup/flags`；表格包含 `n_rows/n_cols/cells[rowspan,colspan]/markdown/html/caption`；公式包含编号、原文和上下标标记。

## 4. 输入、过程与输出检查

1. **输入检查**：PDF 存在且可打开，记录 SHA-256；多 PDF、缺字段和 unreadable contract 明示处理。
2. **解析检查**：数字版字符覆盖率目标不低于 0.98，阅读顺序违例为 0；页数与解析页数分别记录。
3. **回读检查**：`verify.py` 对每个块和表格单元格的 bbox 重新取文；`review` 必须进入不确定性和交付报告。
4. **完整性检查**：原契约字段无缺失/空值，问题无漏答，结构化成员和独立文件实际存在。
5. **演示检查**：来源引用存在、短引命中、论断中的数字/单位有证据；PPTX 重开后逐页备注一致；最终 PDF 页数与 PPTX 相同，PNG 可解码且非空白。
6. **降级原则**：局部失败标为 partial，保留完整可用部分并指出人工接管位置；不得为了得到“全绿”而删掉失败项。

## 5. 依赖与渲染

Python ≥3.10，核心依赖见 `requirements.txt`：PyMuPDF、python-pptx、Pillow；RapidOCR/onnxruntime 为扫描页 OCR 组件，tesseract 是备选。脚本运行不需要网络。

```bash
python -m pip install -r "$SKILL_DIR/requirements.txt"
```

真实 PPT 渲染优先使用 PATH 上的 LibreOffice `soffice/libreoffice`；Windows 可使用本机 PowerPoint COM。没有渲染器时保留 PPTX，写明预览未生成并非零退出，不伪造图片或成功状态。LibreOffice 与 PowerPoint 的字体替换和公式布局可能不同，关键场合需人工复核最终 PNG。

## 6. 异常处理

| 情况 | 处置 |
|---|---|
| 无 PDF、加密或损坏 PDF | 写出 failed 结果和具体原因，不猜正文 |
| 扫描页且无 OCR 引擎 | 受影响页标为未恢复；其他页继续交付 |
| 图片型表格、复杂矢量图 | 保留文字/题注和位置，标明未还原的结构 |
| 公式字体缺 ToUnicode | 保留原字符和页码，不用 LaTeX 猜写 |
| 契约字段无自动映射 | 由 Agent 从原文填写；未填则 partial，不省略该键 |
| 幻灯片证据不匹配 | 修正计划后重跑；解析结果和先前产物保留 |
| 渲染器缺失或超时 | PPTX 仍交付，预览状态明确为 failed |
| 超时或预算不足 | 使用已有 partial/complete 文件，说明覆盖范围，不重新开始空结果 |

## 7. 最小调用示例（仅说明接口）

输入目录含 `case.json`、实际论文 PDF 和任务说明。普通解析：

```bash
python "$SKILL_DIR/scripts/main.py" --input ./demo-input --output ./demo-output --work ./demo-work
```

需要 PPT 时，在首次解析后填写 `demo-work/contract_values.json`、按需填写 `answers.json` 和 `slide_plan.json`，再执行：

```bash
python "$SKILL_DIR/scripts/main.py" --input ./demo-input --output ./demo-output \
  --work ./demo-work --reuse-parse --require-slides
```

示意输出形状如下，数值和 ID 不是正式案例结果：

```json
{"case_id":"demo","status":"partial","main_result":{"title":"示例论文","sections":[],"tables":[],"equations":[],"references":[]},"sources":[],"delivery":{"status":"partial","contract_missing":["research_question"]}}
```

## 8. 方法与已知限制

采用行级栏缝检测、带状 XY-cut 阅读顺序、重复页眉页脚识别、表格网格坐标聚类、公式字体/符号与 ASCII 数学模式联合识别、离线 OCR 和 bbox 回读。幻灯片采用中间 SlidePlan、原生 notesSlide、逐论断证据映射及最终文件重渲染；设计来源与自主新增能力见 `references/design-and-sources.md`，布局参数见 `references/layout-rules.md`。

三栏以上、文字绕排、旋转页、无框无题注表格、纯图片表格和复杂矢量图仍可能退化。启发式标题/作者识别不等同于人工元数据校对。结构合法、文件可打开和公开检查通过都不证明所有科学语义正确。

## 9. 提交资源约束

提交包只含 `SKILL.md` 及必要文本资源，不含论文、预制答案、正式案例输出、缓存或测试镜像。遵循平台限制：最多 50 个 UTF-8 文本文件，单文件 500 KB、总量 2 MB，无符号链接。不要使用 `.log`、PDF/PNG、`.pyc`、`__pycache__`、`.git`、`results/` 或 `outputs/` 作为 Skill 资源；运行时产物由平台独立保留。`SKILL.md` 首字节为 `---`，frontmatter 仅含 `name` 和 `description`。
