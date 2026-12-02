# citation-manager 使用与方法说明

## 1. 输入与离线边界

输入 `/input/case.json`、`task.md`、Markdown/TXT/JSON 稿件和 BibTeX/RIS/JSON 文献库。脚本按扩展名及 JSON 内容分类，保留输入顺序、记录来源和 SHA-256。PDF/DOCX 稿件不自动提取。全部操作离线：只检查库内元数据与正文编号一致性，**不执行或声称 DOI、出版社、数据库真实性外部核验**。

## 2. 两遍接口

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work
```

第一遍生成：

- `work/references_normalized.json`：确定性格式解析、原字段、规范化 DOI/题名/作者、候选重复组和解析状态。
- `work/citation_sites.json`：段落、句子、原引用标记及稳定坐标。
- `output/result.json`：全部契约键的 incomplete 骨架，未填字段为 `missing_information` 对象。

Agent 逐句把引用放到真正需要支撑的论断后，在改稿中用 `[@entry_id]` 或 `[@id1;@id2]`。将插入/移动/删除及理由写 `work/citation_changes.json`；将实际契约值写 `work/contract_values.json`，将全问题答案与证据写 `work/answers.json`。已有 bibliography/dedup/consistency 契约键可由脚本自动填值。

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
```

第二遍依次执行强匹配去重、正文首现重排、GB/T 7714 格式化与逐项检查、双向一致性检查、产物和审计。每一步写入 `change_records`。

## 3. 确定性规则

**去重**：DOI 完全相等；或题名规范化完全相等且支持性元数据一致/不冲突；或完整作者、年份、期刊与题名兼容、卷期页等形成强证据。中英文题名绝不只因模糊相似而合并；只有同 DOI 或完整作者+年+刊+卷页等强元数据才允许。作者+年份、作者+年份+期刊本身不足以合并不同题名。冲突字段不覆盖，原变体保留在 `merged_variants`。

**编号**：扫描改稿实际顺序，首次出现分配下一号，同文后续沿用首号，重复文献共用 kept ID。旧纯数字标记按原输入列表序号映射；未知 ID/越界旧号进入 unresolved 并保持原标记。列表严格 1..N，未引用库条目单列而不擅删。

**GB/T 7714—2015**：每条输出 `field_checks`、`punctuation_checks` 和 `missing_information`，检查作者、题名、类型标识、刊名、年、卷期页、DOI 及其标点。没有来源的字段不补造。

## 4. 输出与状态

`result.json` 在根级、`main_result`、`contract_fields` 镜像全部原契约键，含 `case_id/status/case_status/parse/missing_information/sources/uncertainty/verification/change_records`。

- 骨架：0，`case_status=incomplete`。
- 完整通过：0，`complete`。
- 必填缺失：2，`blocked`；其他验证失败：2，`incomplete`。
- 顶层异常：1，`failed`，仍尽量镜像已知契约键。

产物包括 corrected_manuscript、bibliography、dedup_records、consistency_report、gbt7714_checks.csv、numbering_map.csv。预览仅在 LibreOffice 真实转换后列出。

## 5. 人工复核与资源

自动编号一致不等于引用能支持论断。主题/结论匹配、同名作者消歧、预印本与正式版关系及缺失元数据需人工或 Agent 依据材料判断。预算为 900 秒和 64 次模型请求，先保存骨架再迭代。所有测试放在 Skill 包外并标为 **SYNTHETIC**，不得把测试或结果镜像提交进资源包。
