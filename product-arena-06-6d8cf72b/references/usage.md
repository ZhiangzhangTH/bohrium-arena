# paper-structured-notes 使用与维护

## 两遍调用

```bash
python -m pip install -r /skills/weekly-skill/requirements.txt
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work
# Agent 读 document.json/document.md 与 work/section_plan.json，填写：
#   work/contract_values.json
#   work/answers.json（有问题时）
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
```

第一遍立即写全键 `incomplete result.json`。第二遍仅当 PDF SHA-256 与 `case_id` 都匹配时复用 `work/parse/document.json`；否则重新读取实际 PDF。可用 `--notes` 和 `--answers` 指定其他 JSON 路径，`--ocr auto|never|force` 控制扫描页策略。

## 输入与输出

输入：`case.json`、`task.md`、主 PDF。多份 PDF 默认选主文档，其他文件不擅自合并并写入不确定性。

输出：

| 文件 | 内容 |
|---|---|
| `result.json` | 全部 `output_contract` 根镜像、`contract_fields`、双状态、答案、笔记、证据、缺失与变更记录 |
| `structured_notes.docx` / `.md` | 可编辑/可检索笔记；章节顺序与原论文一致 |
| `paper_card.json` | 六字段论文卡片与逐字段证据 |
| `document.json` / `.md` | 原文章节、块、表格、公式、参考文献及锚点 |
| `quality.json` / `verification.json` | 字符覆盖、阅读顺序与 bbox 源文回读 |
| `delivery_report.json` | 契约、章节双射、证据和文件审计 |
| `preview/render_report.json` | 真实渲染状态；无渲染器时明确 unavailable |

## 章节计划与笔记

`work/section_plan.json` 每项为 `{section_id,section,order,page}`。`section_aligned_notes` 必须与其一一对应：

```json
{
  "id": "s1", "section_id": "sec1", "section": "1 Original heading", "order": 1,
  "purpose": "本节实际作用", "method": "", "result": "本节实际结果或论点",
  "conclusion": "本节结论和真实承接",
  "evidence": [{"source_id": "p1-b3", "quote": "verbatim span from this source block"}]
}
```

这是 **SYNTHETIC 接口示例**。不得虚构 `sec1` 或标题；应复制当前案例计划。`purpose/method/result/conclusion` 中无内容槽可空，但至少一个非空。脚本会按 `section_id` 或精确 `section` 对齐并重建成源顺序，同时记录漏节、重复、额外章节和空笔记；第二遍这些问题为阻塞项。

## 论文卡片

六字段：`research_question/data/method/conditions/main_findings/limitations`。字段定义见 `assets/paper-card-fields.json`。所有字段都要显式填写；实际信息在 `paper_card.evidence[field]` 给至少一条证据。

若认真检索后原文确实未报告，可写：

```json
{"status":"not_reported","value":"原文未报告","scope":"检查过的实际章节 ID/标题"}
```

这与“Agent 没有填写”不同。`not_reported` 会进入不确定性，quote 校验器不能自动证明全文不存在该信息，不能把它当作跳过阅读的捷径。

## 知识点与答案

知识点：`id/type/term/aliases/statement/evidence`，`type=concept|variable|method|conclusion|term`。每条必须有原文锚点，重复 `(term,statement)` 会失败。结论条目只承载作者明确结论；Agent 推断不得伪装为原文结论。

`answers.json`：

```json
[{"question":"当前案例原问题","answer":"完整、带条件的答案","evidence":[{"source_id":"p2-b4","quote":"该块中的逐字原文"}],"uncertainty":""}]
```

答案数量覆盖全部问题；空答案、无证据或无效 quote 均在第二遍阻塞。

## quote 校验规则

- `quote` 至少 8 个非空白字符，应是能支撑该条陈述的短引，不是单词或改写。
- 保留原大小写、标点、数字、单位与连字符；只允许多个空白归一为一个空格。
- 若提供 `source_id`，只在该块/表内查找；错误 ID 不会被其他位置的同句替代。
- 命中回填 `page/bbox/kind/section` 和 `verified=true`，`match_type=exact|whitespace_normalized`。
- 未命中保留 `verified=false/note` 并写 `missing_information`，不会把未核实陈述升级为事实。
- 派生 `source_backlinks` 覆盖章节、卡片、知识点和答案，含 `note_ref/note_kind` 与完整锚点。

## 状态和缺失对象

`parse.status=ok/partial/failed`；`case_status=complete/incomplete/blocked/failed`，根 `status` 相同。第一遍待填项 `blocking:false`，状态 `incomplete`。第二遍必填缺口、章节问题、无证据或 quote 失败为 `blocking:true` 和 `blocked`。仅解析局部退化、源文回读需复核等非阻塞问题可为 `incomplete`。缺 case/PDF 为 `blocked`，无可用内容/异常为 `failed`。

空值用 `null/[]/{}`，每个必填缺口写 `{field,reason,required,blocking,action}`；不写占位文本，不省略根契约字段。顶层异常按实际 `--output` 写诚实 `failed result.json` 并返回非零退出码。

## 维护与资源边界

章节识别规则在 `scripts/pdfdoc/structure.py`；章节双射与 quote 校验在 `scripts/notes_checks.py`；卡片字段字典与 `PAPER_CARD_FIELDS` 应同步修改。修改后需用外部 SYNTHETIC 正例和失败例跑两遍并检查真实退出码。

核心依赖 PyMuPDF、python-docx；OCR 可选。真实预览需要 LibreOffice，不可用不会伪造。三栏、旋转页、文字绕排、复杂公式和纯图片表格仍需人工复核。

提交资源最多 50 个 UTF-8 文本文件，单文件 ≤500KB，总量 ≤2MB；无软链接、二进制、`.log/.pyc/__pycache__`、测试夹具或 `results/outputs`。SYNTHETIC 测试与记录仅放外部 `bohrium/arena-tests/product-arena-06-6d8cf72b`。
