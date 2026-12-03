---
name: citation-manager
description: 参考文献与引用管理。输入稿件（Markdown/TXT/JSON）与文献库（BibTeX/RIS/JSON），完成引用插入定位（挂得对）、编号连锁更新（编得顺）、文献去重归并（收得净）、正文—文末一致性核验（对得上）与 GB/T 7714—2015 / APA 格式转换，交付可继续编辑的稿件 DOCX、规范化文献表 DOCX/BIB、一致性报告 DOCX/CSV 与 result.json。用于科研写作中的引用整理、去重、编号重排、格式规范与来源核验；不用于无稿件/文献库的凭记忆写作、单纯语言润色或联网 DOI 权威核验。
---

# 参考文献与引用管理

本技能以「事实与来源一致」为首要目标：只依据实际稿件与文献库做事，不新增材料外事实、不补造 DOI/期刊/页码/作者，无法核验处显式标注。默认产物为 `result.json` 及可编辑 Office/文本产物；先保证题目要求的六类动作与全部引用点、全部文献条目被覆盖，再检查格式与一致性。

## 1. 输入与边界

先读 `/input/task.md`、`/input/case.json`。以 `case.json` 的 `case_id`、`questions`、材料路径与 `output_contract` 为契约，以 `task.md` 确定目标引用样式（GB/T 7714—2015 顺序编码制 / 著者-出版年制 / APA 等）。正式材料没有预提取答案层；不得根据文件名或本说明中的示例补造内容。

稿件来源：`.md`/`.txt`/`.json`（正文 JSON）；文献库来源：`.bib`/`.ris`/`.json`（条目列表 JSON）。脚本按扩展名与内容自动区分。`.pdf`/`.docx` 输入保留为材料供 Agent 手动读取，不自动提取正文。

## 2. 标准执行流程（两遍）

`SKILL_DIR` 表示技能目录，平台安装位置为 `/skills/weekly-skill`。运行产物写 `/app/output`，中间文件写 `/app/work`。

### 第一遍：建立骨架并缓存材料

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work
```

该命令完成：输入发现、材料快照（含 SHA-256）、文献库解析（`work/references_normalized.json`）、
引用标记与论断句提取（`work/citation_sites.json`），并先写一版含全部契约键的 partial `result.json`。
解析失败时保留可用文件并降低状态，不整体失败。

### 第二遍：Agent 读材料、做引用管理、写中间值

读取 `work/references_normalized.json`、`work/citation_sites.json`、`work/parse.json` 与原始稿件/文献库，
逐项完成下列动作，再把结果写入中间文件。

#### 2.1 挂得对：引用插入与定位

- 以 `citation_sites.json` 的句子坐标（`s1`、`s2`…）为最小定位单位，把引用放到**真正需要支撑的那句论断后**，
  不要放在整段末尾、图表题注附近或标题处。
- 一句多引写 `[n1,n2]` 或 `[n1-n2]`；多句共用一引时在每句各自的支撑点重复该编号（顺序编码制沿用首编号）。
- 每个插入点记录：句子 ID、原文短引、引用的文献条目 ID 与「该句为何需要此文献支撑」的理由。

#### 2.2 收得净：文献去重与归并

使用 `references_normalized.json` 的 `dedup_keys` 与 `dedup_hints`，逐条判断并写 `dedup_records`：

- **高置信**：DOI 完全相同（归一化：小写、去 `https://doi.org/` 前缀）；题名规范化后相同（NFKC、小写、去 LaTeX 花括号/标点、中英文空白折叠）。
- **中置信**：作者姓 + 年份 + 期刊规范化后相同。
- 中文题名 vs 英文题名：不直接判同；须有共同 DOI，或共同作者+年份+卷期页才合并，并在 `basis` 写明。
- 预印本 vs 正式版：DOI 不同时须有 arXiv↔DOI 对应或题名+作者+年份强匹配才合并，注明依据。
- **不误合并**：同名作者不同文献绝不只凭作者+年份合并，必须有题名/DOI/期刊支持。
- 每条合并记录含 `kept_id`、`merged_ids`、`basis`、`reason`、`note`；`kept_id` 指向保留条目，其余条目标 `merged_into`。

#### 2.3 编得顺：编号更新与交叉引用

顺序编码制（GB/T 7714—2015）：

1. 从正文首句到末句扫描引用，首次出现的文献获得下一个连续编号。
2. 同一文献后续引用沿用首次编号，不重复编号。
3. 文末列表按新编号升序；图注/表注/脚注/附录中的交叉引用同步替换。
4. 上标样式统一：正文引用为 `[n]` 上标；一句多引 `[n1,n2]`/`[n1-n2]`。
5. 插删调序后重排，保证编号 1..N 连续无空洞、无越界。

著者—出版年制（APA 或 GB/T 著者-出版年制）不编号：正文统一 `(Author, Year)`，文末按作者字母序（同作者按年份）。

#### 2.4 格式转换

按 `task.md` 指定样式使用 `assets/format-rules.json`（GB/T 7714—2015 顺序编码制/著者-出版年制、APA 7）映射字段与标点。转换时保留 DOI、卷期页、文献类型标识；中英文混排各自保持语言规范，不强制单一标点。字段缺失时保留空位并标注，不补造。

#### 2.5 对得上：正文—文末一致性核验

逐句核验并写 `consistency_report`：

- 每条正文引用能在文末找到对应条目（编号 ↔ 列表序号一致）。
- 每条文末条目在正文至少被引用一次；未被引用的条目单列，不擅自删除。
- 编号连续、无重复编号、无越界引用。
- 元数据准确：标题/作者/年份/卷期页/DOI 与文献库一致；缺字段标注。
- 论断匹配：正文该句断言与所引文献主题/结论对应；不匹配或证据不足的句子单列并注明
  `mismatch` 或 `evidence_insufficient`。

#### 2.6 写中间值

把完整答案写入 `/app/work/answers.json`（模板见 `assets/answers-template.json`），键名来自实际 `output_contract`。
把契约字段写入 `/app/work/contract_values.json`。契约值可为直接 JSON 值，或带证据对象：

```json
{
  "corrected_manuscript": {
    "value": "# 标题\n\n正文段落……[1]\n\n## 参考文献\n",
    "evidence": [{"quote": "稿件中对应原文短引", "source_id": "s12"}]
  },
  "dedup_records": {
    "value": [
      {"kept_id": "bib:smith2020", "merged_ids": ["ris:3"], "basis": "doi:10.1000/abc", "reason": "同 DOI", "note": "预印本与正式版"}
    ],
    "evidence": []
  }
}
```

字段建议形状（以实际 `output_contract` 为准）：

- `corrected_manuscript`：Markdown 字符串（数字引用 `[n]` 会自动渲染为 DOCX 上标），或
  `{"markdown": "...", "citation_changes": [...]}`。
- `bibliography`：格式化条目列表，每条含 `title/authors/year/journal/volume/issue/pages/doi/formatted`。
- `dedup_records`：合并记录列表（见上）。
- `consistency_report`：`{"verdict": "...", "checks": [{heading, paragraphs, table}], "tables": [...]}`。

### 第三遍：合成与审计

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
```

主流程合并 Agent 值，生成 `result.json`、`corrected_manuscript.docx`、`bibliography.docx`/`.bib`、
`consistency_report.docx`/`.csv`、`dedup_records.csv` 与 `delivery_report.json`。

## 3. 输出契约

`result.json` 至少保留：

| 字段 | 内容 |
|---|---|
| `case_id` | 输入案例标识 |
| `status` | `success` / `partial` / `failed`，与实际产物和不确定性一致 |
| 原 `output_contract` 每个键 | 顶层原样保留，并镜像到 `contract_fields` |
| `answers[]` | 每个问题的完整答案、证据与不确定性 |
| `sources[]` | 材料快照、文献条目与引用标记锚点 |
| `uncertainty[]` | 字段缺失、DOI 未联网核验、去重待确认、编号冲突等 |
| `artifacts` | 实际生成的独立交付文件 |
| `change_records[]` | 骨架、解析、合成、产物渲染、审计事件 |
| `delivery` | 契约缺口与失败检查摘要 |

## 4. 检查与降级原则

1. **输入检查**：case.json 存在且可读，材料记录 SHA-256；缺字段与 unreadable contract 明示处理。
2. **解析检查**：文献库条目数、稿件句子数、引用标记数分别记录；解析警告进入 uncertainty。
3. **契约完整性**：原契约字段无缺失/空值；问题无漏答；独立产物实际存在。
4. **一致性检查**：引用 ↔ 列表、编号连续、上标样式、去重依据逐条可回溯。
5. **降级原则**：局部失败标 `partial`，保留完整可用部分并指出人工接管位置；不为全绿删除失败项。

## 5. 依赖

Python ≥3.10，仅需 `python-docx`（`requirements.txt`）。BibTeX/RIS/JSON 解析与引用提取使用标准库，无网络依赖：

```bash
python -m pip install -r "$SKILL_DIR/requirements.txt"
```

DOCX→PDF/PNG 渲染由运行时的 office-renderer 负责；本地无 LibreOffice/渲染器时保留 DOCX，如实标注预览未生成，不伪造成功状态。

## 6. 异常处理

| 情况 | 处置 |
|---|---|
| 无 case.json | 写 failed result.json，退出码 1 |
| 文献库为空/格式无法解析 | 记 warning，status 降为 partial |
| 稿件为空/无引用标记 | 记 style=unknown，继续交付其余部分 |
| BibTeX 字段缺失/嵌套花括号异常 | 该条目跳过并记 warning，不整体失败 |
| DOI 无法本地核验 | 保留原 DOI，uncertainty 标注「未联网核验」 |
| 条目歧义/候选重复 | 不自动合并，由 Agent 决策并写 dedup_records |
| 编号冲突/越界 | consistency_report 记录冲突，不静默改写正文 |
| 指定格式不支持 | 尝试 GB/T 7714 / APA 映射；不支持时降级为原字段直出并注明 |
| DOCX 渲染失败 | 保留 .md/.bib/.csv 文本产物，DOCX 状态标 failed |

## 7. 最小调用示例（仅说明接口，标注为示例）

输入目录含 `case.json`、`task.md`、`manuscript.md` 与 `refs.bib`（均为合成示例，非正式案例）：

```bash
python "$SKILL_DIR/scripts/main.py" --input ./demo-input --output ./demo-output --work ./demo-work
# Agent 读 demo-work/references_normalized.json、citation_sites.json 后写
# demo-work/answers.json、demo-work/contract_values.json
python "$SKILL_DIR/scripts/main.py" --input ./demo-input --output ./demo-output \
  --work ./demo-work --reuse
```

示意输出形状（数值与 ID 不是正式案例结果）：

```json
{"case_id":"demo","status":"success","main_result":{"corrected_manuscript":"# 示例","bibliography":[],"dedup_records":[],"consistency_report":{}},"sources":[],"uncertainty":[],"change_records":[]}
```

## 8. 提交资源约束

提交包只含 `SKILL.md` 及必要文本资源，不含稿件、预制答案、正式案例输出、缓存、`.log`、二进制、测试夹具或软链接。遵循平台限制：最多 50 个 UTF-8 文本文件，单文件 500 KB、总量 2 MB。`SKILL.md` 首字节为 `---`，frontmatter 仅含 `name` 与 `description`。
