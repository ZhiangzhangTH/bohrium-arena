---
name: citation-manager
description: 离线确定性整理真实稿件与 BibTeX/RIS/JSON 文献库：强证据去重、按正文首现连续重排、GB/T 7714—2015 字段与标点逐项检查、正文↔文献双向一致性和逐步 change_records。用于引用定位、编号更新、格式转换与去重；不凭记忆补文献，不在未联网时声称外部核验。
---

# 参考文献与引用管理：确定性、可解释、双向一致

目标是交付可继续编辑的稿件和同步文献表，而不是建议。所有元数据只来自实际输入；脚本不联网， DOI 存在性、题名、作者和出版信息均不得声称已做外部权威核验。

## 1. Workflow

总预算 **900 秒、64 次模型请求**，单次回复含推理不超过 16384 tokens。先读 `/input/task.md`、`case.json`、稿件和文献库，保留实际 `case_id` 与全部 `output_contract` 字段。

1. **第一遍立即保存骨架**：
   ```bash
   python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work
   ```
   读取 `work/references_normalized.json`、`citation_sites.json`、`parse.json`。BibTeX/RIS/JSON 按路径和记录顺序确定性解析；原字段、来源定位和 SHA-256 保留。骨架 `case_status=incomplete`，解析状态独立记录。
2. **逐句定位引用**：以论断句为最小单位，在真正需要来源支撑的句末插入稳定标记 `[@entry_id]`，不要放段尾或图注旁。一句多引用 `[@id1;@id2]`，后续重复引用沿用同一稳定 ID。每次插入、移动、删除写入 `work/citation_changes.json`，含句子 ID、原句、操作、entry_id、理由；主题或结论不匹配时标 `mismatch/evidence_insufficient`，不得靠引用装饰论断。
3. **强证据去重**：脚本只自动合并：完全相同归一化 DOI；相同规范化题名且有支持性/无冲突元数据；或完整作者+年份+期刊并有题名兼容、卷期页等强证据。不同语言题名只在同 DOI 或完整作者、年份、期刊、卷页等强元数据一致时可合并。**绝不仅凭中英文题名模糊相似、作者+年份或作者+年份+期刊合并**。候选但不合并的项保留理由；保留条目不覆盖冲突字段，来源变体进入 `merged_variants`。
4. **首现编号与连续重排**：第二遍扫描实际改稿中的稳定标记；无稳定标记时按原列表序号解释旧 `[n]`。首次出现的文献获得下一编号，重复引用沿用首编号，同 DOI 重复条目共用编号。正文、图注、表注、脚注和附录统一处理，输出 `number_map` 与逐标记 before/after；未知 ID/越界旧号不得静默改号。
5. **GB/T 7714—2015 格式化**：按文献类型使用作者、题名、`[J]/[M]/[C]/[D]` 等标识、刊名、年、卷(期)、页码、DOI。作者不超过 3 人全列，超过 3 人列前 3 人后加“等/et al”。每条生成 `field_checks` 和 `punctuation_checks`；缺字段只列 `missing_information`，不补造占位事实。
6. **写契约并第二遍合成**：`work/contract_values.json` 按实际契约键填写；改稿值使用上述稳定标记，`answers.json` 覆盖所有问题并附证据。可只提供改稿，脚本会填充已有的 bibliography/dedup/consistency 契约键。
   ```bash
   python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
   ```
7. **双向复核后交付**：逐条确认正文引用有文末条目、每条文末条目被正文引用、编号连续、重复引用允许且同号同文、未引用库条目单列。检查 `change_records` 是否覆盖解析、每次合并、每次标记处理、每条格式化、一致性和产物步骤。

主要产物：`corrected_manuscript.md/.docx`、`bibliography.json/.bib/.txt/.docx`、`dedup_records.json/.csv`、`consistency_report.json/.docx`、`gbt7714_checks.csv`、`numbering_map.csv` 和 `result.json`。PDF 仅在实际渲染后登记。

## 2. Validation

1. **解析确定性**：同输入重复运行条目顺序、ID 和规范化值一致；BibTeX 花括号/引号、RIS 多作者与 SP-EP、JSON 中英文字段均抽查；解析警告不可隐藏。
2. **去重证据**：每个 `dedup_records` 都有 kept/merged/basis/reason；同 DOI 或强元数据可复算；中英文题名不得只因模糊相似合并，冲突变体仍可追溯。
3. **首现与连续性**：沿正文顺序人工复算首现编号；同文后续同号，列表严格 1..N，无空洞、越界、未知稳定 ID 或旧号错映射。
4. **GB/T 字段与标点**：逐条检查作者截断、文献类型、题名后标识、刊名/年卷期页和 DOI；`gbt7714_checks.csv` 无失败项，源字段缺失明确列出而非虚构。
5. **双向与论断匹配**：正文集合与文末集合互相覆盖，未引用条目不擅删；论断级主题/结论支持仍需人工或 Agent 证据，离线脚本不声称完成外部真实性或论断核验。
6. **契约与状态**：根级、`main_result`、`contract_fields` 镜像全部契约键。`parse.status=ok/partial/failed` 与 `case_status=complete/incomplete/blocked/failed` 分离；骨架 incomplete，第二遍必填缺失 blocked，验证失败 incomplete。
7. **记录和文件**：`sources/uncertainty/change_records` 非空且定位有效；实际打开 DOCX/CSV/JSON，所有问题已答；未真实生成的预览或外部验证不得登记为完成。

## 3. Failure modes

| 症状 | 动作 |
|---|---|
| 缺 case、损坏 JSON、未捕获顶层异常 | 写含已知契约骨架的诚实 `failed result.json`，记录异常，退出 1。 |
| 第二遍必填契约缺失 | 写显式 `missing_information` 对象，`case_status=blocked`，退出 2；不写伪值。 |
| BibTeX 未闭合、RIS 缺 ER、部分 JSON 不可读 | 保留可解析条目，标 `parse.status=partial`；全不可解析为 failed，说明文件与位置。 |
| 同名作者或中英文翻译题名疑似重复 | 无 DOI/强元数据就不合并，加入 rejected/review 记录；禁止模糊匹配合并。 |
| 编号空洞、重复文献占两个号、越界引用 | 用稳定 ID 重跑首现重排；未知旧号保留原样并列 unresolved，不猜。 |
| GB/T 必需要素或卷期页缺失 | 保留已有字段，field check 标 missing/not_supplied，加入不确定性；不得编造。 |
| 正文有引无文、文末有文无引 | 修稳定 ID 或引用位置；未引用库条目单列，不自动删除。 |
| 无网络或 DOI 无法访问 | 只做库内一致性，保留 `external_metadata_verified=false`；不得写“已核验真实存在”。 |
| DOCX/PDF 渲染失败或预算耗尽 | 保留文本产物和诚实 incomplete，记录实际错误/覆盖范围，不伪造预览或完整性。 |

## 4. 最小调用示例

**SYNTHETIC 接口示例，非正式案例结果**：合成稿件含 `结论需要来源[@demo:1:a]。再次引用[@demo:1:a]。`，文献库含对应合成条目。运行两遍后，应出现首号 `[1]`、重复同号和一条 GB/T 检查记录。退出码：第一遍骨架 0/incomplete；第二遍 0=complete、1=failed、2=blocked/incomplete。

## 5. 限制与资源

本 Skill 不自动证明引用能支持具体科学结论，也不做在线 DOI/出版社/数据库真实性验证。PDF、DOCX 稿件不自动抽取正文。依赖见 `requirements.txt`，映射规则见 `assets/format-rules.json`，详细接口见 `references/usage.md`。

提交资源最多 50 个 UTF-8 文本文件，单文件不超过 500 KB、总计不超过 2 MB；无二进制、`.log`、`.pyc`、`__pycache__`、测试夹具、`results/` 或 `outputs/`。测试必须位于包外并标为 SYNTHETIC。
