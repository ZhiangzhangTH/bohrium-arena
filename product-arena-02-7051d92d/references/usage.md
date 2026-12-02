# academic-polisher 使用说明

## 1. 输入与触发

用于用户明确要求学术润色、校对或表达优化时。输入为 `/input/case.json`、`task.md` 及 Markdown/TXT/JSON/LaTeX/DOCX 材料。DOCX 按文档顺序提取段落与表格行，生成内容单元 `source_id`。PDF、旧版 Office 和图片只记录为未支持，不猜内容。纯问答、翻译或参考文献整理不得触发擅自改写。

## 2. 两遍调用

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work
```

读取 `work/parse.json`，逐句完成全文最小编辑。每句都写 `source_id/before/after/type/reason`；未改句用 `unchanged`。建立术语与缩写表，回读否定、量词、情态、因果/相关、限定强度、数字单位、引用编号和图表指向。然后写：

- `work/contract_values.json`：实际 `output_contract` 的全部键；典型值为 `polished_text`、`revision_log`、`terminology_consistency`、`unchanged_flags`。
- `work/answers.json`：全部问题的直接答案、原文 `quote/source_id` 与不确定性。
- 可选 `polished_units`：`[{source_id,text}]`，用于复杂 DOCX 内容单元的显式对齐。

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
```

## 3. 输出与状态

`result.json` 在根级、`main_result` 和 `contract_fields` 镜像全部契约键，并含 `case_id/status/case_status/parse/sources/uncertainty/change_records/missing_information`。

- 第一遍骨架：`case_status=incomplete`，`parse.status` 独立为 `ok/partial/failed`。
- 第二遍必填缺失：值为含 `missing_information` 的对象，状态 `blocked`，退出 2。
- 校验未通过：`incomplete`，退出 2；全部通过：`complete`，退出 0。
- 顶层异常：`failed`，退出 1；不得写成其他成功性状态。

主要文件：

- `polished.md`、`polished.docx`：完整可编辑润色稿。
- `revision_log.csv`、`revision_log.docx`：逐句 before/after/type/reason。
- `docx_content_diff.json/.csv`：全部原始内容单元的 before/after/change/types/reasons；DOCX 输入另有 `.docx`。
- `delivery_report.json`：契约、逐句覆盖、守恒和文件检查。

## 4. 自查与限制

逐字核对原句，不允许改写 `before`。受保护词元按顺序比较，脚本失败必须修复而非忽略。术语冲突、文体不明、不可读材料和未渲染预览写入 `uncertainty`。自动检查不能证明科学语义完全等价，仍需人工判断否定范围、限定强度和术语领域适切性。预算为 900 秒和 64 次模型请求，先保存诚实骨架再迭代。

所有本地测试必须位于 Skill 包外并标为 **SYNTHETIC**；提交包不包含测试、运行结果、缓存或二进制。
