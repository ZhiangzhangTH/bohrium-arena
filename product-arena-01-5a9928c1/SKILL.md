---
name: literature-translator
description: 将真实科研 PDF 或结构化文本制成全文稳定段号、跨页续段合并、逐段双语对照的可核验翻译。通过可执行术语锁、数字/单位/公式/引用/否定/限定/确定性/逻辑关系检查，以及真实 DOCX/CSV 生成，保证术语一致与回源复核。适用于文献翻译、分段续译、术语表和双语对照；不用于无原文翻译、摘要式改写或文学翻译。
---

# 文献翻译：术语锁、稳定段号、双语对照与确定性核验

先交契约骨架，再填真实译文；任何机器检查通过都不等于科学语义已被证明正确。不得省略难段、用摘要代替翻译，或把未核实内容写成事实。

## 1. 输入、产物与状态

读取实际 `/input/case.json`、`/input/task.md` 和材料。以 `case_id`、`questions`、材料路径、`output_contract` 为准，不依据文件名或领域标签猜内容。工作文件写 `/app/work`，交付写 `/app/output`。

默认交付：`result.json`、`bilingual_translation.docx`、`terminology_table.docx`、`terminology_table.csv`、`terminology_lock.json`、`delivery_report.json`。DOCX/CSV 由 `python-docx`/`csv` 真实写出，不是改扩展名；平台 renderer 负责 Office 预览，本地无渲染器时如实说明。

`result.json` 根节点镜像全部 `output_contract` 字段，并含 `case_id/status/case_status/parse/sources/uncertainty/change_records/contract_fields/missing_information`。保留键名，不改名嵌套后省略根字段。

- `parse.status` 只能是 `ok/partial/failed`，描述材料解析。
- `status` 与 `case_status` 相同，只能是 `complete/incomplete/blocked/failed`，描述整案交付。
- 第一遍骨架恒为 `incomplete`。第二遍必填字段、译文、锁定术语或必需证据缺失/无效时为 `blocked`，并写显式 `missing_information.items[]={field,reason,required,blocking,action}`。
- 空值用 `null`、`[]` 或 `{}` 配合缺失对象；禁止占位符和虚构完成状态。解析失败且无可用内容、未处理顶层异常为 `failed`，异常结果也须真实写 `result.json`。

## Workflow

1. **第一遍，立即保底**：运行 `python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work`。脚本在解析前先写全键 `incomplete` 检查点，再解析实际材料并生成 `work/parse.json`、`translation_plan.json`、`terms.json` 和首遍骨架。首遍不生成可选 Office 文件；局部解析失败保留已有产物，不重开空结果。
2. **固定全文段号**：按 `translation_plan.json` 的 `P1..Pn` 工作。每段有 `source_key/source_ids/page/pages/section/source_text`；跨页续段只在双向 continuation 标记、相邻页及句法条件同时成立时合并。`continuation_links` 记录前后页、源块及空格/连字符连接方式。不得自行重编号；缓存仅在 `case_id` 和全部材料 SHA-256 一致时复用。
3. **确认并锁术语**：读 `terms.json`，逐条确认候选，补全译名并写 `work/contract_values.json`。每条必须有 `locked:true`、唯一 `term_id/term`、非空 `translation`；可写 `source_variants` 与批准的 `target_surface_forms`。脚本计算真实出现段号，源术语出现的每段译文必须含批准译名表层；冲突、未锁、漏用都会进入缺失对象并阻止 `complete`。
4. **逐段翻译而非概括**：`bilingual_paragraphs` 用 `{P1:{translation,translation_basis,uncertain}}`。覆盖标题、作者、摘要、标题层级、正文、图注、表头/表格、公式、脚注和参考文献。公式/参考文献确需原样保留时写 `keep_original:true`，公式译文须与源式逐字符等价（允许空白差异），不得猜 LaTeX。
5. **保护语义关系**：明确指代；保留 `not/no/without/only/at least/at most/except` 等否定与限定；保留 `may/might/could/suggest/approximately` 等不确定程度；不得把“提示/可能”升级为“证明/必然”。因果、让步、对比方向不得反转。
6. **回答并回源**：把全部问题写 `work/answers.json`，每项含 `question/answer/evidence/uncertainty`；`evidence[].quote` 必须能在原文逐字定位，数字、单位与条件不得脱离证据。
7. **第二遍，合成与审计**：运行同一命令并加 `--reuse`。脚本执行术语锁和逐段保真检查，生成真实 DOCX/CSV，再写状态。先读失败项并修正后重跑，不能手工把状态改成 `complete`。

`contract_values.json` 最小形状（**SYNTHETIC 接口示例，不是正式答案**）：

```json
{
  "terminology_table": [{
    "term_id": "T1", "term": "graph neural network", "abbreviation": "GNN",
    "translation": "图神经网络", "target_surface_forms": ["图神经网络", "GNN"],
    "locked": true, "keep_original": false, "translation_basis": "全文锁定同一译名"
  }],
  "bilingual_paragraphs": {
    "P1": {"translation": "逐段完整译文", "translation_basis": "术语 T1；保留原引用", "uncertain": false}
  },
  "translation_notes": [],
  "untranslated_or_uncertain": []
}
```

其余键严格来自当前 `output_contract`。不要照搬示例 ID 或术语。`translation_notes` 可空；未译或不确定项必须给段号、源文片段、原因和人工接管建议。

## Validation

1. **契约与状态**：根字段和 `contract_fields` 一致；`parse.status` 与 `case_status` 分离；骨架为 `incomplete`，第二遍必填缺失为 `blocked`，无占位符或伪 `complete`。
2. **全文段落双射**：段号集合与计划完全一致，无未知 ID、漏段、重复、错位；跨页段保留全部 `source_ids/pages` 和连接记录。
3. **术语锁执行**：译名非空且 `locked:true`，同词无冲突；标题、摘要、正文、图注和结论中每个源术语出现点均使用批准译名表层。
4. **逐段保真**：比较数字/单位多重集合、方括号与作者—年份引用、图表/公式编号和受保护数学片段；任一缺失或额外值均失败，不能靠人工声明覆盖。
5. **语义线索**：逐段检查否定、限定、模态/确定性和因果/让步提示词；源文出现而译文无对应表层时失败并定位段号，人工复核真实语义。
6. **证据与真实文件**：问题全覆盖且 quote 可定位；DOCX 是有效 ZIP/Office 文档，CSV 以 UTF-8 BOM 和真实表头/记录写出，术语锁哈希与交付一致；检查未恢复页、OCR、图片表格等不确定性。`result.json.verification` 逐项列出实际检查、pass/fail 与统计，和 `delivery_report.json` 一致。

## Failure modes

| 症状 | 动作 |
|---|---|
| 缺少 case、材料或第二遍必填值 | 写 `missing_information`；输入缺失或第二遍必填缺失为 `blocked`，不猜内容 |
| PDF 加密、损坏、无可用文字且无法恢复 | 保留错误与材料哈希；无可用内容则 `failed`，不得凭文件名翻译 |
| 扫描页无 OCR、图片公式/表格 | 标受影响页/段，`parse.status=partial`，其余内容可 `incomplete`；不伪造结构 |
| 跨页误并、双栏错序或段号冲突 | 不继续宣称完整；按源块修订计划，保留旧产物并记录 `change_records` |
| 术语未锁、同词多译或锁定译名漏用 | 修 `terminology_table` 或对应段译文后重跑；保持 `blocked`，不新增临时译名绕过 |
| 数字、公式、引用、否定、限定或模态检查失败 | 回到该段恢复源标记与逻辑；公式无法辨认则 `uncertain:true`，不猜写 |
| quote 未逐字命中、DOCX/CSV 生成失败 | 修证据或依赖/规格；第二遍保持 `blocked`，不删除已完成的其他产物 |
| 超时/预算不足或顶层异常 | 复用已有骨架并写明覆盖范围；未处理异常写诚实 `failed result.json`，退出码非零 |

## 运行边界与预算

每案总预算 **900 秒、64 次模型请求**，单次响应上限 16384 tokens。第一遍先落盘；长文按段号区间分批，携带同一术语锁，不为每批重建段号。把主要请求用于真实翻译和纠错，不重复解析 PDF，不编造 benchmark 增益。

Python ≥3.10，依赖见 `requirements.txt`；脚本运行不需要网络。三栏以上、旋转页、文字绕排、复杂矢量公式和无 OCR 扫描件仍可能退化。接口、字段和维护细节见 `references/usage.md`。
