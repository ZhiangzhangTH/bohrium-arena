---
name: paper-structured-notes
description: 将真实论文 PDF 转为与原文章节一一对应且顺序一致的结构化笔记，生成六字段论文卡片、带逐字 quote 校验的知识点、答案和来源回链，并交付可编辑 DOCX/Markdown/JSON。适用于文献总结、章节笔记、论文卡片、知识点提取与原文问答；不用于无源写作、通用摘要套模板、语言润色或 PPT。
---

# 文献总结与结构化笔记：章节双射、论文字段与逐条回源

先保存契约骨架，再从实际论文写笔记。不得用“背景—方法—结果—结论”通用摘要替代原文章节，不得把 Agent 推测写成作者结论；局部失败不得删除已经完成的可用内容。

## 1. 输入、产物与双状态

读取实际 `/input/case.json`、`/input/task.md` 和主 PDF。以 `case_id/questions/output_contract` 为契约，材料本身是唯一科学事实来源；多 PDF 不擅自合并，未读材料写入不确定性。中间文件在 `/app/work`，交付在 `/app/output`。

默认交付：`result.json`、`structured_notes.docx`、`structured_notes.md`、`paper_card.json`、`document.json/document.md`、`quality.json`、`verification.json`、`delivery_report.json`。有真实 LibreOffice 渲染器时生成预览；不可用时写 `preview/render_report.json`，不伪造 PDF/PNG。

`result.json` 根节点镜像全部 `output_contract` 字段，并含 `case_id/status/case_status/parse/sources/uncertainty/change_records/contract_fields/missing_information`。`uncertainties` 保留为兼容别名。

- `parse.status=ok/partial/failed` 只描述 PDF 解析；`status=case_status=complete/incomplete/blocked/failed` 描述整案。
- 第一遍骨架恒为 `incomplete`。第二遍必填字段、章节条目、知识点证据或答案缺失/无效时为 `blocked`。
- 每个必填缺口写 `missing_information.items[]={field,reason,required,blocking,action}`；值用 `null/[]/{}`，禁止占位符、伪完成状态或编造“未报告”。
- 无 case/PDF 为 `blocked`；加密、损坏、无可用解析内容为 `failed`；未处理顶层异常写真实 `failed result.json` 并非零退出。

## Workflow

1. **第一遍保底**：运行 `python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work`。脚本解析章节、段落、表格、公式、参考文献与页码/bbox，源文回读，写 `work/parse/*`、`work/section_plan.json` 和全键 `incomplete` 骨架。
2. **按原文建章节清单**：读 `document.json` 的 `sections[]` 和 `section_plan.json`。第二遍 `section_aligned_notes` 必须对每个 `section_id` 恰好一条，`section` 等于原 `path`，`order` 与原文一致；摘要、子节、讨论、局限、参考文献等不得擅自合并或重排。标题识别可疑时记录不确定性，不创建通用虚构章节。
3. **写章节笔记**：每条含 `id/section_id/section/purpose/method/result/conclusion/evidence`。四槽按该节实际内容填写，无此内容可空，但至少一个内容槽非空；`conclusion` 记录与下一节的真实承接。每条必须有本节原文证据，不能仅引摘要以支撑结果节。
4. **填论文卡片**：统一六字段 `research_question/data/method/conditions/main_findings/limitations`，保留数据规模、参数、基线、指标、数字单位及结论成立条件。每字段在 `paper_card.evidence[field]` 给出对应原文。确实未报告可写 `{"status":"not_reported","value":"原文未报告","scope":"实际检查过的章节"}`；这会被披露为人工声明，不能用来逃避已存在的信息。
5. **提取可检索知识点**：每条含 `id/type/term/aliases/statement/evidence`；`type` 为 `concept/variable/method/conclusion/term`。同义与缩写归一，重复或矛盾条目不硬合并；结论只写作者明确结论，Agent 观察另标，不制造论文没有的创新或局限。
6. **逐条 quote 校验**：所有章节、卡片、知识点和答案的 `quote` 必须是指定 `source_id` 内的原文短引（至少 8 字符）。只允许空白归一化，不改大小写、连字符、标点或数字；提供的 `source_id` 错误时不能用别处的相同句子顶替。脚本回填页码/bbox/章节、`verified` 和 `match_type`，失败即列缺失对象。
7. **回答问题并第二遍合成**：将全部原问题写 `work/answers.json`，随后运行首条命令并加 `--reuse`。缓存须同时匹配 `case_id` 和 PDF SHA-256。脚本生成经过验证的回链与 DOCX/MD/JSON，再审计；修正失败项后重跑，不能手改状态。

`work/contract_values.json` 形状（**SYNTHETIC 接口示例，不是论文答案**）：

```json
{
  "section_aligned_notes": [{
    "id": "s1", "section_id": "sec1", "section": "1 Actual heading",
    "purpose": "该节实际作用", "method": "", "result": "该节实际论点",
    "conclusion": "实际承接关系",
    "evidence": [{"source_id": "p1-b3", "quote": "verbatim source span"}]
  }],
  "paper_card": {
    "research_question": "实际研究问题", "data": "实际数据", "method": "实际方法",
    "conditions": "实际前提", "main_findings": "实际发现", "limitations": "实际局限",
    "evidence": {"research_question": [{"source_id": "p1-b4", "quote": "verbatim goal statement"}]}
  },
  "knowledge_points": [{
    "id": "kp1", "type": "concept", "term": "actual term", "aliases": [],
    "statement": "原文支持的一句定义",
    "evidence": [{"source_id": "p2-b1", "quote": "verbatim definition span"}]
  }]
}
```

示例不得复制进正式结果；卡片其余五字段也必须有证据，知识点可有多条。其余键名严格来自当前 `output_contract`。

## Validation

1. **契约与状态**：根镜像与 `contract_fields` 逐键一致，必需元数据存在；解析/整案状态分离，第一遍 `incomplete`，第二遍必填缺失 `blocked`，无占位符或伪 `complete`。
2. **章节一一对应**：笔记的 `(section_id,section,order)` 序列与 `document.json.sections` 完全相等，无漏节、重复、额外通用章节；每条有内容与本节证据。
3. **论文卡片**：六字段均有真实值或显式 `not_reported` 对象；实际值逐字段有证据，条件、数字、单位、比较对象和局限不被省略。
4. **知识点质量**：每条有 `term/statement/type`、唯一 ID 和至少一条锚点；重复条目、空陈述、无证据条目均失败，作者结论与 Agent 分析分离。
5. **quote 与回链**：每条 evidence 在声明的 `source_id` 内按原字符命中（仅空白可归一），`verified:true`；回链含 `note_ref/note_kind/source_id/quote/page/bbox/kind/match_type`，不可只给整篇出处。
6. **答案与真实交付**：全部问题有答案和有效证据；DOCX 可由 Office 解析，Markdown 保持章节顺序，JSON 可回读，源文 bbox 回读失败与预览不可用均如实披露。

## Failure modes

| 症状 | 动作 |
|---|---|
| 缺 case/PDF 或第二遍必填字段 | 写显式缺失对象并 `blocked`，不从文件名、领域标签或模板补造 |
| 加密、损坏或扫描页无可用 OCR | 标具体页和解析限制；有可用部分则 `parse=partial`，无可用内容则 `failed` |
| 标题误识别、双栏错序、章节漏/重/错位 | 对照实际标题和 `section_plan` 修正；保持非 `complete`，不套通用摘要骨架 |
| 卡片字段无原文信息 | 仅在确实检查后写 `not_reported` 与检查范围；Agent 未填与作者未报告必须区分 |
| quote 未命中、source_id 错误或证据过短 | 回源复制足够长的逐字短引并绑定正确块；第二遍 `blocked`，不改写 quote 迎合陈述 |
| 知识点重复、无锚点或把推测写成结论 | 归一并保留多义证据，删除无来源断言或明确标为 Agent 观察；不得伪验证 |
| DOCX/MD 构建或源文回读失败 | 保留 JSON 和已有文件，写缺失/不确定性；修复后重跑，不删除部分成果 |
| 渲染器缺失、超时或预算不足 | 预览标 unavailable/failed；复用已有骨架并说明覆盖范围；顶层异常写 `failed result.json` |

## 预算、依赖与边界

每案总预算 **900 秒、64 次模型请求**，单次响应上限 16384 tokens。先第一遍落盘，再按章节分批读原文与填笔记，第二遍只复用匹配缓存；不重复解析、不编造对照增益。优先把请求用于章节覆盖、证据修正和条件/局限核对。

Python ≥3.10，依赖见 `requirements.txt`，核心脚本无需网络。三栏以上、旋转页、文字绕排、图片表格、复杂公式及低质量 OCR 仍可能退化；结构检查和 quote 命中不证明科学概括必然完整正确。字段字典和维护说明见 `references/usage.md`、`assets/paper-card-fields.json`。
