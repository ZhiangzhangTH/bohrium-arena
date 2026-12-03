# academic-polisher 使用说明

## 1. 用途与触发条件

把学术稿件文本片段（Markdown / TXT / JSON 文本，**不是 PDF**）润色为符合学术语域、术语一致、语义不漂移的版本，并输出逐句修改说明（before / after / type / reason）。

- **应该使用**：任务要求“润色 / 语言润色 / 改写 / 校对 / 提高学术表达”，且输入是可直接读取的文本片段。
- **不应使用**：纯内容问答、文献检索、翻译任务、参考文献格式转换、PDF 解析、生成/合并 PDF、数据造假或结论重写。
- **不应擅自改写**：任务没有要求润色时，只回答问题，不重写用户文本；用户明确要求“保留原意 / 最小修改”时不得整段重写。

## 2. 调用步骤

平台安装位置：`/skills/weekly-skill`。所有运行产物写入 `/app/output`，中间文件写入 `/app/work`。

1. 第一遍（骨架 + 材料缓存）：

   ```bash
   python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work
   ```

2. 阅读 `/app/work/parse.json` 与 `/app/output/result.json`，逐句润色，写：
   - `/app/work/contract_values.json`（按当前 `output_contract` 键填值）
   - `/app/work/answers.json`（按当前 `questions` 逐条回答，带证据）

3. 第二遍（合成 + DOCX/CSV + 审计）：

   ```bash
   python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
   ```

4. 检查 `/app/output/delivery_report.json` 的 `status` 是否 `complete`；失败项逐一处理，不得为全绿删除失败检查。

## 3. 输入

- `/input/case.json`：`case_id`、`output_contract`（字段名以实际文件为准，Skill 必须保留全部原始字段）、`questions`、可选 `style`/`register`/`language`/`uncertainty`。
- `/input/task.md`：具体交付要求。
- 材料：Markdown/TXT/JSON 文本片段，按题给路径放在 `/input` 下。

## 4. 输出

`/app/output/result.json` 至少包含：`case_id`、`status`、原 `output_contract` 全部键（顶层 + `main_result` + `contract_fields`）、`answers`、`sources`（句级 `source_id` 与原文短引）、`uncertainty`、`change_records`、`artifacts`。

可编辑产物（当契约字段提供对应值时生成）：
- `polished.md` / `polished.docx`：润色后全文（可编辑）
- `revision_log.csv` / `revision_log.docx`：逐句 before/after/type/reason 修改记录表

预览：本地作者环境无 LibreOffice，DOCX→PDF/PNG 预览由运行期 `office-renderer` 负责；`result.json.preview_status` 如实标注 `not-rendered-locally`。运行期若 office-renderer 可用，把 DOCX 渲染到 `/app/output/preview/` 并在 `result.json.artifacts.preview` 记录；失败则保留 DOCX 并如实标注，不伪造预览。

## 5. 限制

- 只处理文本片段；PDF/DOCX/图片等二进制输入不在范围内（脚本会标注 out of scope）。
- 不翻译、不扩写、不新增材料外事实；数据、单位、引用编号、图表指向必须逐字保留。
- 术语表由 Agent 依据材料与 `assets/style-guide.json` 建立；脚本只提供受保护词元扫描（候选，不代答）。
- 结构合法、文件可打开、契约检查通过不代表每个科学语义都正确，关键处需人工复核。

## 6. 失败处理

- 无 `case.json`：脚本返回 1 并写 `failed` 结果；先确认 `/input` 存在。
- 材料编码混乱（GBK 被当 UTF-8、mojibake）：脚本读入时标注 `encoding_issues`，仍交付可读部分，`uncertainty` 中说明。
- 超长输入：按段落/句切分处理，分章节写 `contract_values.json`；超预算时先保存 partial 结果。
- 公式与引用混杂：公式、引用编号、图表指向视为受保护词元，不猜测其含义、不改写。
- 目标文体不明：默认按“期刊论文”语域处理，并在 `uncertainty` 中标注假设；不要来回切换语气。

## 7. 自查清单

- [ ] 每个契约键都有非空值，无 `<MISSING>`
- [ ] 每处修改都有 before/after/type/reason 且 type 在受控词表内
- [ ] 数字/单位/引用编号/图表指向在润色前后逐字一致
- [ ] 术语全篇统一，缩写首次出现形式一致
- [ ] 限定强度（否定、量词、情态、因果/相关）未被加强或削弱
- [ ] `delivery_report.json.status == complete`
- [ ] 未修改的句子未声称已修改；`unchanged_flags` 只记录真实未改项
