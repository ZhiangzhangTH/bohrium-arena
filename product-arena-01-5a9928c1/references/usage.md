# literature-translator 使用说明

## 1. 用途与适用条件

把一篇真实科研论文（PDF 为主，也支持结构化文本）翻译为可复核的段落级双语对照结果：
每段译文指回原文段落号、页码和来源块，并说明译法依据；术语全篇锁定同一译名；数字、
单位、公式、文献编号、否定与限定关系按保护规则保留。适用于需要“逐段核对、术语一致、
可追溯”的文献翻译任务；不适合仅要大意/改写、文学翻译或没有源文件的凭记忆翻译。

## 2. 安装与依赖

Python ≥3.10。核心依赖：PyMuPDF（PDF 解析）、python-docx（DOCX 生成）。

```bash
python -m pip install -r "$SKILL_DIR/requirements.txt"
```

脚本不需要网络；扫描件 OCR（RapidOCR/tesseract）是可选的降级路径，正式评测默认
`--ocr never`，因此文字层缺失的页面会被标为未恢复而不是被猜测。

## 3. 调用步骤（两遍工作流）

`SKILL_DIR` 在平台上是 `/skills/weekly-skill`；输入在 `/input`，产物写入 `/app/output`，
中间文件写入 `/app/work`。

第一遍（解析 + 建骨架，写 partial result.json）：

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work
```

该命令会：发现 `case.json`/`task.md` 与材料；用 layout-aware pdfdoc 解析 PDF，重建双栏/跨页
阅读顺序并保留页码/bbox；生成 `work/parse.json`（材料缓存）、`work/translation_plan.json`
（稳定段号 P1..Pn 的段落计划）、`work/terms.json`（术语骨架）；写一份含全部 `output_contract`
键的 partial `result.json`。

第二遍（Agent 填值后合成）：

1. 阅读 `/app/output/delivery_report.json`、`/app/work/translation_plan.json` 与
   `/app/work/terms.json`（长文分段读，勿只读开头）。
2. 把术语骨架填成最终术语表（同一术语全篇一个译名），并写
   `/app/work/contract_values.json`；同时写 `/app/work/answers.json` 回答 `case.json` 中的问题。
3. 合成：

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
```

## 4. `contract_values.json` 的最小形状

键名必须来自 `case.json` 的 `output_contract`。四类典型翻译字段如下（其余键按实际契约保留）：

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
     "suggestion": "保留 LaTeX/原符号，人工核对上下标"}
  ]
}
```

`bilingual_paragraphs` 也可以直接写成完整列表；写成 `{段号: {translation, ...}}` 的映射
更省 token，主脚本会按 `translation_plan.json` 回填原文、页码与结构字段。未提供译文或
`translation` 为空的段会被自动列入 `untranslated_or_uncertain`，并把 `status` 降为 `partial`。

## 5. 输入与输出

输入：`/input/case.json`（含 `case_id`、`questions`、材料路径、`output_contract`）、
`/input/task.md`、材料文件（PDF 或 `.json/.md/.txt`）。

输出（`/app/output/`）：

| 文件 | 内容 |
|---|---|
| `result.json` | `case_id`、`status`、`sources`、`uncertainty`、`change_records`，以及全部原始 `output_contract` 字段（顶层 + `contract_fields` 双份保留） |
| `bilingual_translation.docx` | 每段：段号｜原文｜译文｜译法依据（按章节分表）+ 术语表 |
| `terminology_table.docx` / `terminology_table.csv` | 可编辑术语表 |
| `delivery_report.json` | 契约缺口、段落覆盖率、产物存在性审计 |
| `document.json` / `quality.json` | 材料缓存与覆盖统计（供复核） |

## 6. 术语表驱动规则（必须执行，而不是写进提示）

- 术语骨架由 `term_table.py` 从原文抽取，Agent 逐条确认并填 `translation`；不得照搬骨架就当术语表。
- 同一 `term`/`abbreviation` 在标题、摘要、正文、图注、结论中必须使用同一译名。
- 首见处建议“译文（英文缩写）”，后续只用译名或缩写；规则要在该条 `translation_basis` 写清。
- 数字、单位、公式、文献编号、图表编号不属于术语表翻译对象，必须原样保留。

## 7. 段落对齐约定

- `translation_plan.json` 的 `paragraph_id` 是全文稳定段号（P1..Pn），与原文一一对应；
  跨页/跨栏续段会合并为一个段号并在 `continuation` 标注，避免一句被拆成两段或重复翻译。
- 类型覆盖：title/authors/affiliation/abstract/heading/body/caption/equation/table/reference/footnote。
- 表格以“题注 + markdown”为一个段号；公式保留编号；参考文献逐条一个段号并保留引用标记与 DOI。
- 译文段数必须等于计划段数；漏段、错位、重复都会在 `plan.missing_paragraphs` 与交付审计中暴露。

## 8. 关系准确保护规则

- 指代：明确代词指代对象，必要时在译文用“该/其/上述”并核对单复数。
- 否定与限定：`not/no/without/unlike/except/only/at most/at least` 逐处核对；不得漏译或反转。
- 因果与让步：`because/since/therefore/thus/however/although/whereas` 保持逻辑方向。
- 数字与单位：原样保留数值、千分位、小数、百分号与单位（mm、s、mg/mL、°C 等）；不换算不四舍五入。
- 公式：只保留原符号/编号，不逐字“翻译”数学；上下标用 `markup` 保留；译不准标 uncertain。
- 引用：`[12]`、`(Doe et al., 2024)`、`Eq. (1)`、`Figure 2`、`Table 1` 一律原样保留并回填编号。

## 9. 译文自检清单（合成前逐项勾验）

1. 术语：每个术语是否只在术语表出现一种译名；标题/摘要/结论是否一致。
2. 段落：段号是否与计划一一对应；跨页/跨栏是否合并正确、无漏段无重复。
3. 关系：否定/限定/因果/让步是否保留；指代是否明确。
4. 数字：数值、单位、公式编号、文献编号是否逐字一致。
5. 可核验：每段 `translation_basis` 是否写清依据；不确定处是否列入 `untranslated_or_uncertain`。
6. 完整：`questions` 是否全部回答且 `evidence` 能逐字回源。

## 10. 限制、失败处理与自查

- 无 PDF/损坏/加密：`result.json` 标 `failed` 并写明原因，不猜正文。
- 扫描件无文字层且无 OCR：受影响页进入 `uncertainty`，其余页继续交付（`status=partial`）。
- 公式/表格为图片、参考文献无法解析：保留题注与位置，标 `uncertain`，不伪造结构。
- 语言混杂：保留原文语言标记，逐段说明，不强行统一。
- 本地无 LibreOffice 时，DOCX→PDF 预览由平台 office-renderer 渲染；本 Skill 只交付 DOCX/CSV，
  不本地伪造 PDF/PNG 预览。若渲染器缺失，如实标注未渲染而不是改状态。
- 超时/预算不足：用已有 partial 文件说明覆盖范围，不重开空结果。

自查命令（合成后）：

```bash
python -c "import json;r=json.load(open('/app/output/result.json',encoding='utf-8'));print(r['status'],len(r['sources']),r['plan'])"
```

`delivery_report.json` 的 `complete` 只表示公开契约与文件覆盖检查通过，不代表译文科学内容必然正确。
