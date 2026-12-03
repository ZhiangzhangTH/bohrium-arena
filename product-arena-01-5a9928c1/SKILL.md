---
name: literature-translator
description: 将真实科研论文（PDF 为主，也支持结构化文本）翻译为可复核的段落级双语对照结果，并输出可编辑双语对照 DOCX 与术语表 DOCX/CSV。核心是“术语表驱动翻译 + 段落级双语对照 + 译文自检清单”：先用 layout-aware pdfdoc 解析 PDF（重建双栏/跨页阅读顺序、保留页码与 bbox），抽取术语骨架并给全文稳定段号，再由 Agent 按术语表逐段翻译并写译法依据，最后合成 result.json、双语 DOCX、术语表与交付审计。用户需要逐段核对、术语一致、数字/公式/引用可追溯的文献翻译时使用。不用于无源文件的凭记忆翻译、文学翻译、纯语言润色、参考文献格式转换，或只给大意/改写的摘要式翻译。
---

# 文献翻译：术语表驱动 + 段落级双语对照 + 译文自检

本技能先把题目要求的交付物写全，再做事实与版面检查。默认产物：`result.json`（保留全部原始
`output_contract` 字段 + `case_id`）、`bilingual_translation.docx`（每段：段号｜原文｜译文｜译法依据）、
`terminology_table.docx` 与 `terminology_table.csv`、`delivery_report.json`。不得用一段通用摘要代替逐段
双语对照，不得因局部核验失败而删除已完成段落或术语表。

## 0. Harbor 运行契约（必须遵守）

- 评测器把本 Skill 安装到 `/skills/weekly-skill`，用官方 DeepSeek Harness 跑 3 个固定案例，每条件 3 次重复。
- 运行期输入是 `/input/case.json` 和 `task.md`；材料按题给，PDF 无预抽取答案层，不得按文件名或领域标签补造内容。
- 工作目录 `/app/work`，真实产物写到 `/app/output`，包括 `result.json`（含全部原始 `output_contract` 字段 + `case_id`）。
- `result.json` 必须含诚实 `status`、`sources`、`uncertainty`、`change_records`。
- 可编辑 Office 产物（本技能是 DOCX）由平台 office-renderer 负责渲染 PDF/PNG 预览；本技能本地无 LibreOffice，**不本地伪造预览**，如实标注未本地渲染。
- Skill 资源限制：≤50 个 UTF-8 文本文件、单文件 ≤500KB、总量 ≤2MB、无软链接；不放 `.log`、二进制、缓存、测试夹具、`__pycache__`、`results/`、`outputs/`。
- 不伪造正式案例答案、分数或日志。`status` 只反映本技能真实完成度。

## 1. 输入与边界

先读实际 `/input/task.md`、`/input/case.json` 与材料文件。以 `case.json` 的 `case_id`、问题列表、
材料路径、`output_contract` 为契约；以 `task.md` 的具体交付要求决定产物。正式材料没有预提取答案层。

适用边界：段落级文献翻译、术语表、双语对照、译文核验。图表与公式只做结构识别和“保留原样”处理，
不推断其科学含义。多份 PDF 默认解析主文档（题面材料），其他文件在 `uncertainty` 中列出；合并需任务明确指定。

## 2. 标准执行流程（两遍）

`SKILL_DIR` 是已加载技能目录（平台为 `/skills/weekly-skill`）。所有产物写 `/app/output`，中间文件写 `/app/work`。

### 第一遍：立即建骨架并解析

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work
```

该命令完成输入发现、PDF 解析（layout-aware pdfdoc：双栏/跨页阅读顺序、页码/bbox、表格/公式/参考文献）、
段落计划（稳定段号 P1..Pn）、术语骨架抽取，并写一份含全部契约键的 partial `result.json`。解析局部失败时
保留可用文件并降级状态，不删已完成部分。

### 第二遍：对照任务填值（真正做翻译，不是只核验）

1. 读 `/app/output/delivery_report.json`、`/app/work/translation_plan.json`、`/app/work/terms.json`（长文分段读）。
2. 逐条确认术语骨架并填 `translation`（同一术语全篇同一译名）；写 `/app/work/contract_values.json`。
3. 按 `translation_plan.json` 的段号逐段翻译，写译文与 `translation_basis`；不确定处列 `untranslated_or_uncertain`。
4. 回答 `case.json` 的全部问题，写 `/app/work/answers.json`（question→answer+evidence）。
5. 合成：

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
```

`--reuse` 复用 `work/parse.json` 的解析缓存，不重新解析 PDF；脚本会按缓存中的 `case_id` 与材料 SHA-256 保持可追溯。

`contract_values.json` 的最小形状（键名来自当前 `output_contract`，不要照搬示例键）：

```json
{
  "terminology_table": [
    {"term_id": "T1", "term": "Transformer", "abbreviation": "Transformer",
     "full_form": "", "translation": "Transformer（保留原文缩写）",
     "domain": "深度学习", "occurrence_paragraph_ids": ["P1", "P3"],
     "translation_basis": "术语表锁定：全篇统一；首见保留英文缩写", "note": ""}
  ],
  "bilingual_paragraphs": {
    "P1": {"translation": "……逐段译文……", "translation_basis": "直译；术语见 T1；数字/单位保留", "uncertain": false}
  },
  "translation_notes": [
    {"note": "第 3 段让步关系按原文 however 译作“然而”，未改变逻辑方向", "paragraph_ids": ["P3"]}
  ],
  "untranslated_or_uncertain": [
    {"paragraph_id": "P12", "type": "equation", "page": 3,
     "source_span": "x_i = y^2 + z  (1)", "reason": "公式仅保留原文不逐字翻译",
     "suggestion": "保留原符号，人工核对上下标"}
  ]
}
```

`bilingual_paragraphs` 用 `{段号: {translation, translation_basis, uncertain}}` 映射更省 token，主脚本按计划
回填原文/页码/结构字段；也可写完整列表。未提供译文或 `translation` 为空的段会被自动列入
`untranslated_or_uncertain` 并把 `status` 降为 `partial`。原始契约键在 `result.json` 顶层和 `contract_fields`
同时保留。

问答任务把完整答案写入 `/app/work/answers.json`：

```json
[{
  "question": "当前案例的原问题",
  "answer": "完整、直接回答；保留条件、数字、单位和限制",
  "evidence": [{"source_id": "p2-b4", "quote": "该段中可逐字定位的原文"}],
  "uncertainty": "材料缺口或冲突；没有则为空字符串"
}]
```

答案数量覆盖全部问题；无法逐字定位的引文会被标 `verified:false`，不把未核实内容写成事实。

## 3. 术语表驱动规则（真正执行，而非写进提示）

- 术语骨架由 `scripts/term_table.py` 从原文抽取（缩写+展开、标题大小写短语、连字符复合词、高频大写名词）；
  Agent 逐条确认并填 `translation`，不得照搬骨架当最终术语表。
- 同一 `term`/`abbreviation` 在标题、摘要、正文、图注、结论中必须同一译名；首见建议“译文（英文缩写）”，后续只用译名或缩写。
- 数字、单位、公式、图表编号、文献编号不属于术语翻译对象，必须原样保留。
- 合成时主脚本把最终 `terminology_table` 写入 DOCX/CSV 并与 `bilingual_paragraphs` 并列交付，便于逐段复核术语是否一致。

## 4. 段落对齐约定

- `translation_plan.json` 的 `paragraph_id` 是全文稳定段号（P1..Pn），与原文一一对应；跨页/跨栏续段合并为
  一个段号并在 `continuation` 标注（不漏段、不重复、不错位）。
- 类型覆盖 title/authors/affiliation/abstract/heading/body/caption/equation/table/reference/footnote；
  表格以“题注+markdown”为一段，公式保留编号，参考文献逐条一段并保留引用标记与 DOI。
- 译文段数必须等于计划段数；漏段/错位/重复会在 `result.json.plan.missing_paragraphs` 与 `delivery_report.json` 暴露。

## 5. 关系准确保护规则

- 指代：明确代词指代对象（“该/其/上述”），核对单复数。
- 否定与限定：`not/no/without/unlike/except/only/at most/at least` 逐处核对，不漏译不反转。
- 因果与让步：`because/since/therefore/thus/however/although/whereas` 保持逻辑方向。
- 数字与单位：原样保留数值、千分位、小数、百分号与单位（mm、s、mg/mL、°C 等），不换算不四舍五入。
- 公式：只保留原符号/编号，不逐字“翻译”数学；上下标用 `markup` 保留；译不准标 `uncertain`。
- 引用：`[12]`、`(Doe et al., 2024)`、`Eq. (1)`、`Figure 2`、`Table 1` 一律原样保留并回填编号。

## 6. 译文自检清单（合成前逐项勾验）

1. 术语：每个术语是否只在术语表出现一种译名；标题/摘要/正文/图注/结论是否一致。
2. 段落：段号是否与计划一一对应；跨页/跨栏是否合并正确、无漏段无重复。
3. 关系：否定/限定/因果/让步是否保留；指代是否明确。
4. 数字：数值、单位、公式编号、文献编号是否逐字一致。
5. 可核验：每段 `translation_basis` 是否写清依据；不确定处是否列入 `untranslated_or_uncertain`。
6. 完整：`questions` 是否全部回答且 `evidence` 能逐字回源。

## 7. 异常处理

| 情况 | 处置 |
|---|---|
| 无 PDF、加密或损坏 PDF | 写 `failed` 结果和具体原因，不猜正文 |
| 扫描页且无 OCR 引擎 | 受影响页进入 `uncertainty`，其余页继续交付（`partial`） |
| 图片型表格、公式为图片 | 保留题注/位置，标 `uncertain`，不伪造结构 |
| 公式字体缺 ToUnicode | 保留原字符与页码，不用 LaTeX 猜写 |
| 参考文献无法解析 | 保留原始文本并逐条标 `uncertain`，不虚构 DOI/页码 |
| 语言混杂 | 保留原文语言标记并逐段说明，不强行统一 |
| 契约字段无值 | 未填则 `partial`，不省略该键、不补造值 |
| 超时或预算不足 | 用已有 partial 文件说明覆盖范围，不重开空结果 |

## 8. 依赖与渲染

Python ≥3.10，核心依赖见 `requirements.txt`：PyMuPDF、python-docx；RapidOCR/onnxruntime 为扫描页可选降级。
脚本运行不需要网络。

```bash
python -m pip install -r "$SKILL_DIR/requirements.txt"
```

真实 DOCX→PDF/PNG 预览由平台 office-renderer 在评测期渲染；本技能在无 LibreOffice 的本机环境不本地伪造
预览，交付的 DOCX/CSV 为可编辑产物。字体替换可能影响最终预览，关键场合需人工复核渲染结果。

## 9. 最小调用示例（仅说明接口，数值与 ID 均为示例）

输入目录含 `case.json`、真实论文 PDF 与任务说明。第一遍：

```bash
python "$SKILL_DIR/scripts/main.py" --input ./demo-input --output ./demo-output --work ./demo-work
```

填写 `demo-work/contract_values.json` 与 `answers.json` 后合成：

```bash
python "$SKILL_DIR/scripts/main.py" --input ./demo-input --output ./demo-output --work ./demo-work --reuse
```

示意输出形状如下（不是正式案例结果）：

```json
{"case_id":"demo","status":"partial","plan":{"total_paragraphs":9,"translated_paragraphs":9,"missing_paragraphs":[]},"sources":[{"id":"p1-b1","page":1,"kind":"title","quote":"Example title"}],"uncertainty":[],"change_records":[{"event":"composed_result"}]}
```

## 10. 方法与已知限制

采用 layout-aware pdfdoc 解析（行级栏缝检测、带状阅读顺序、表格网格重建、公式/参考文献结构识别），
中间翻译计划（稳定段号 + 源块锚点）、术语骨架抽取与 Agent 译文合成、双语 DOCX/术语表生成及交付审计。
设计依据与接口见 `references/usage.md`。

三栏以上、文字绕排、旋转页、无框无题注表格、纯图片表格与复杂矢量公式仍可能退化；启发式术语抽取不等于
人工术语校对。结构合法、文件可打开、公开检查通过都不证明所有译文科学语义正确。
