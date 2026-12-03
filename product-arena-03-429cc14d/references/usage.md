# citation-manager 使用与方法说明

## 1. 用途与适用条件

本 Skill 面向「写作04｜参考文献与引用管理」：输入一份稿件（Markdown / TXT / JSON）与一份文献库
（BibTeX / RIS / JSON），完成以下动作并交付可继续编辑的产物：

1. 引用插入与定位（挂得对）：把引用放到真正需要支撑的论断句处，而非整段末尾。
2. 编号连锁更新（编得顺）：插删调序后正文编号与文末列表同步、编号连续、上标样式一致。
3. 文献去重归并（收得净）：同一文献以中英文题名、预印本与正式版、不同导出格式重复时合并并说明依据。
4. 正文—文末一致性核验（对得上）：每条引用真实存在、元数据准确、正文论断与所引文献主题/结论匹配。

**适用**：有真实稿件与真实文献库，需要整理引用、重排编号、去重、格式转换或一致性核验。
**不适用**：无稿件/无文献库的凭记忆写作、单纯语言润色、凭空生成参考文献、需要联网 DOI/数据库权威核验的场景
（在线核验不在本地脚本内做，缺失字段会被显式标注而不是补造）。

## 2. 输入契约

运行时输入目录为 `/input`，包含：

- `case.json`：`case_id`、`questions` 与 `output_contract`（以实际文件为准，可能含
  `corrected_manuscript`、`bibliography`、`dedup_records`、`consistency_report` 等字段）。
- `task.md`：任务说明。
- 稿件文件：`.md` / `.txt` / `.json`（含正文的 JSON）。
- 文献库文件：`.bib` / `.ris` / `.json`（含条目列表的 JSON）。

脚本自动按扩展名与内容区分稿件与文献库；`.json` 若含 `entries/references/records/items` 或条目字段
（title/doi/authors/…）判为文献库，否则判为稿件。

## 3. 调用方式（两遍工作流）

平台安装位置为 `/skills/weekly-skill`；工作目录 `/app/work`，最终产物目录 `/app/output`。

第一遍（建骨架 + 材料缓存 + 解析）：

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work
```

随后 Agent 读取：

- `/app/work/references_normalized.json`（规范化文献条目 + 候选重复组 dedup_hints）
- `/app/work/citation_sites.json`（段落/句子/引用标记坐标）
- `/app/work/parse.json`（材料快照与 SHA-256）

由 Agent 完成引用定位、去重、编号更新、格式化与一致性核验，写入：

- `/app/work/answers.json`（问题回答，见 `assets/answers-template.json`）
- `/app/work/contract_values.json`（output_contract 各字段的值；值可为直接 JSON 值或
  `{"value": ..., "evidence": [...], "note": "..."}`）

第二遍（合成 + 产物 + 审计）：

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
```

## 4. 输出产物

`/app/output/result.json` 保留全部原始 `output_contract` 字段（顶层与 `contract_fields` 镜像），
并含 `case_id`、诚实 `status`、`sources`、`uncertainty`、`change_records`、`delivery`。

按契约字段名自动生成可编辑产物（文件名以键名启发式匹配）：

| 契约字段命中 | 产物 |
|---|---|
| manuscript / corrected / 稿件 | `corrected_manuscript.md` + `corrected_manuscript.docx`（数字引用上标） |
| bibliography / 参考文献 / 文献表 | `bibliography.bib` + `bibliography.docx` |
| consistency / 一致性 / 核验 | `consistency_report.docx` +（有表格时）`consistency_report.csv` |
| dedup / 去重 / 归并 | `dedup_records.csv` |

另有 `delivery_report.json` 记录契约填充与文件覆盖检查结果。

## 5. 去重判据

候选重复组由 `bibparse.py` 给出（`dedup_hints`），但**合并不自动执行**，由 Agent 决策并写依据：

- 高置信：DOI 完全相同（归一化小写、去 `https://doi.org/` 前缀）。
- 高置信：题名规范化后相同（NFKC、小写、去 LaTeX/标点、中英文空白折叠）。
- 中置信：作者姓 + 年份 + 期刊规范化后相同。
- 中文题名/英文题名：翻译题名不直接判同，须有共同 DOI 或共同作者+年份+卷期页才合并。
- 预印本与正式版：DOI 不同时须有 arXiv 编号↔DOI 或题名+作者+年份强匹配才合并，并在 `basis` 注明。
- 同名作者不同文献：**绝不**仅凭作者+年份合并，必须有题名/DOI/期刊支持。

合并记录写入 `dedup_records`，每条含 `kept_id`、`merged_ids`、`basis`、`reason`、`note`。

## 6. 编号重排规则

顺序编码制（GB/T 7714—2015）按正文首次出现顺序重排：

1. 从正文首句到末句扫描所有引用标记，首次出现的文献获得下一个编号。
2. 同一文献后续引用沿用首次编号（不重复编号）。
3. 文末列表按新编号升序排列；交叉引用（图注/表注/脚注/附录）同步替换。
4. 上标样式统一：正文引用为 `[n]` 上标；一句多引用 `[n1,n2]` 或 `[n1-n2]`。
5. 删除引用后重排并保证编号连续（1..N 无空洞）；调序后正文与列表再次核对。

著者—出版年制（APA 或 GB/T 著者-出版年制）不编号，正文标记统一为 (Author, Year)，文末按作者字母序。

## 7. 一致性检查清单

对每条引用逐句核验并写入 `consistency_report`：

- 每条正文引用能在文末找到对应条目（编号 ↔ 列表序号一致）。
- 每条文末条目在正文至少被引用一次（未被引用的条目单列，不擅自删除）。
- 编号连续无冲突、无重复编号、无越界引用（如引用 [5] 但列表只有 4 条）。
- 元数据准确：标题/作者/年份/卷期页/DOI 与文献库一致，缺字段标注，不补造。
- 论断匹配：正文该句的断言（方法、数值、结论）与所引文献主题/结论对应；不匹配或证据不足的句子
  单列并注明 `evidence_insufficient` 或 `mismatch`。

## 8. 异常处理

| 情况 | 处置 |
|---|---|
| 缺少 case.json | 写 failed result.json，退出码 1 |
| 文献库为空 / 格式无法解析 | `references_normalized.json` 记 warning，status 降为 partial |
| 稿件为空 / 无引用标记 | `citation_sites.json` 记 0 markers，style=unknown，继续交付 |
| BibTeX 字段缺失 / 嵌套花括号异常 | 该条目跳过并记 warning，不整体失败 |
| DOI 无法本地核验 | 保留原 DOI 并在 uncertainty 标注「未联网核验」 |
| 条目歧义 / 候选重复 | 不自动合并，交给 Agent 决策并写 dedup_records |
| 编号冲突 / 越界 | 在 consistency_report 记录冲突，不静默改写正文 |
| 指定格式不支持 | 尝试 GB/T 7714 / APA 映射；不支持时明示降级为原字段直出 |
| DOCX 渲染失败（python-docx 缺失） | 保留 .md/.bib/.csv 文本产物，DOCX 状态标 failed，不伪造成功 |

## 9. 已知限制

- 在线 DOI/数据库/出版社核验不在本地执行；只做文献库内字段一致性与题名/DOI 归一化比对。
- 本脚本不渲染 DOCX→PDF/PNG；本地如无 office-renderer 或 LibreOffice，预览文件不生成且如实标注。
- `.pdf`/`.docx` 稿件输入不自动提取正文（保留文件供 Agent 手动读取）。
- 翻译题名（中/英）与预印本↔正式版的合并依赖 Agent 语义判断，脚本只提供候选依据。
