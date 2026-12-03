---
name: intro-writer
description: 将事实底稿/笔记与相关工作文献库（文本/JSON/BibTeX）合成为可进入论文的引言四段（研究背景、相关工作、研究空白、贡献）与可逐条核对的引用锚点表。按问题设定/方法路线/数据与评价分组比较相关工作（禁止时间线罗列），从已引文献的共同限制、未覆盖场景或相互冲突结论推导研究空白，并让每条贡献回指本文方法、图表与实验结果证据。输出可编辑 DOCX、citation_anchors.csv、契约完整的 result.json 与诚实交付审计。当用户要求“写引言”“整理相关工作”“补引用”“核对贡献”“引言与相关工作写作”时使用；不用于无来源文件的凭记忆写作、纯语言润色、参考文献格式转换或正文方法/实验章节。
---

# 引言与相关工作写作（证据型）

本技能把题目要求的交付物放在第一位：先按 `output_contract` 建立完整骨架，再让 Agent 依据事实底稿与文献库完成四段写作和引用绑定，最后合成可编辑 DOCX、逐条对照的引用锚点表与交付审计。四段的成稿标准直接对准四个易错点：**立得住**（背景指向真实脉络与具体未解决问题）、**分得清**（相关工作按维度分组比较而非逐篇摘要拼接）、**说得实**（空白由已引文献缺口推出并说明本文如何填补）、**对得上**（贡献与本文方法/图表/实验结果一一对应）。

## 1. 输入与边界

先读取实际 `/input/case.json`、`/input/task.md` 与材料文件。以 `case.json` 的 `case_id`、`questions`、`output_contract` 为契约；`task.md` 决定具体文件要求。正式材料没有预提取答案层；不得根据文件名、领域标签或本说明中的示例补造内容。

适用边界：依据给定事实底稿与文献库起草引言与相关工作，绑定引用与证据。不虚构研究空白、参考文献、实验数值或学术贡献；不替代方法/实验章节；不把未核实的转述写成事实。

## 2. 标准执行流程（两遍）

`SKILL_DIR` 表示已加载技能目录；平台安装位置为 `/skills/weekly-skill`。运行产物写入 `/app/output`，中间文件写入 `/app/work`。

### 第一遍：建立骨架与材料缓存

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work
```

该命令完成输入发现、材料摄取（`.md/.txt/.json/.csv/.bib/.ris/.pdf`）、事实底稿与文献库的角色划分、文献记录归一化与分组候选生成（`work/related_work_candidates.json`），并先写一版含全部契约键的 partial `result.json`。它不会猜测科学内容。

### 第二遍前半：Agent 通读与写作（核心）

1. 读 `work/parse.json`（材料全文与 SHA-256）与 `work/related_work_candidates.json`（分组候选）。
2. 读事实底稿，提取本文的：研究问题、方法路线、关键图表、实验与结果、适用范围。
3. 读文献库，对每条文献记录：准确转述结论、适用条件、局限；无法定位原文时保留并标 `verified:false`。
4. 按 §3 规则分组比较，按 §4 规则推导空白，按 §5 规则写贡献，按 §6 规则绑定引用锚点。
5. 写三个中间文件：
   - `work/answers.json`：覆盖 `case.json` 中 `questions` 的每个问题，结构见 `assets/answers-template.json`。
   - `work/contract_values.json`：`output_contract` 的每个键，五个规范键结构见 `references/usage.md`。
   - `work/draft_spec.json`：DOCX 渲染规格，结构见 `assets/section-template.json`（四个部分 + 引用锚点表）。

### 第二遍后半：合成与审计

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
```

主流程合并契约值，生成 `intro_draft.docx`、`citation_anchors.csv`，尝试真实 DOCX→PDF 预览，并写 `delivery_report.json`。原契约键同时保留在顶层与 `contract_fields`，任务专用值优先于自动映射。

## 3. 相关工作分组与比较规则

1. 先确定分组维度，默认三种：**问题设定**（解决什么任务、输入输出与假设）、**方法路线**（模型/算法/流程的技术取舍）、**数据与评价**（数据集、指标、对比基线）。按实际文献库选择最说明问题的维度，可多维度，但**禁止按时间线罗列**。
2. 每个分组内：逐条准确转述各工作的结论、适用条件、局限；再写一句**组内比较小结**，点出同一维度上的共同点与取舍差异，而不是逐篇摘要拼接。
3. 转述必须回到原文记录；`citation_anchors` 中每条与文献有关的论断都要有 `ref_id` 与原文短引。找不到原文的条目标 `verified:false`，不得改写为事实。
4. `lit_summarize.py` 生成的只是**候选分组**（按字段名启发式），Agent 必须回到原文核对结论/条件/局限后再归并、拆分或重命名。

## 4. 研究空白推导规则

空白只能从已引文献的缺口推出，三种合法来源：

- **共同限制**：多篇文献都受同一假设/数据/评价约束；
- **未覆盖场景**：已有方法没有覆盖本文要处理的设定；
- **相互冲突结论**：不同文献在同一问题上结论不一致。

每条推导写成 `{"from_ref": …, "cited_limitation": …, "gap_point": …}`。随后写 `how_this_work_fills`：本文方法/实验如何一一填补上述缺口。无法由文献直接推出的内容写入 `author_judgment` 并明确标注，不得冒充已证事实。

## 5. 贡献表述规则

- 每条贡献写成 `{"id": "c1", "claim": …, "method_evidence": …, "figure_evidence": …, "result_evidence": …, "scope": …}`。
- `claim` 是可核对的完整句子，不含“性能显著提升”这类无证据空话。
- 证据必须回指本文实际内容：方法证据指向章节/模块，图表证据指向 `Fig.X`，结果证据指向 `Table.Y`/具体实验；没有对应证据的贡献不写。
- `scope` 写清适用范围，不夸大跨领域/跨数据集的泛化。

## 6. 引用锚点格式

`citation_anchors` 为数组，每条：

```json
{"anchor_id": "a1", "claim": "论断原文", "citations": ["ref1"],
 "evidence": "ref1: 原文短引 或 本文 Fig.X/Table.Y", "verified": "verified|unverified|author_judgment"}
```

- `verified`：引用与转述能在文献库中逐字/逐义核到；
- `unverified`：引用声明了但原文查不到或短引不命中；
- `author_judgment`：这是作者自己的判断，不是他人工作结论。

每一条 `claim` 至少要落在背景、相关工作、空白或贡献中的一处具体论断上，禁止出现没有承载论断的“装饰性引用”。

## 7. 交付前覆盖检查

`main.py --reuse` 会自动写 `delivery_report.json` 并检查：`case_id`、契约键全部填充、引用锚点存在、`intro_draft.docx` 生成、`citation_anchors.csv` 生成、真实预览状态。必须逐项处理失败检查；`complete` 只表示公开契约与文件覆盖通过，不代表隐藏评分或科学内容必然正确。DOCX→PDF 由 `render_docx.py` 尝试 LibreOffice 或 Word COM，两者都没有时如实标 `unavailable`，不伪造预览或成功状态。

## 8. 依赖与渲染

Python ≥3.10，硬依赖 `python-docx`；`pymupdf` 仅用于 PDF 事实底稿的可选文本抽取。脚本运行不需要网络。

```bash
python -m pip install -r "$SKILL_DIR/requirements.txt"
```

真实 PDF 预览优先用 PATH 上的 LibreOffice `soffice/libreoffice`；Windows 可加 `--word-com` 选用 Word COM（默认不启用，避免阻塞）。平台运行时由 office-renderer 负责权威预览；本脚本无渲染器时如实标 `unavailable`。字体替换可能导致 PDF 与 DOCX 版式差异，关键场合人工复核。

## 9. 异常处理

| 情况 | 处置 |
|---|---|
| 文献库为空 | `status=partial`，`uncertainty` 说明；背景与贡献只依据事实底稿写，不虚构引用 |
| 引用查不到原文 | 该锚点标 `verified:false`，保留短引与“未核实”说明，不删除、不改写成事实 |
| 目标期刊格式未知 | 按通用学术引言四段 + 引用锚点输出，`uncertainty` 标注“格式未指定” |
| 空白缺依据 | 只写作者判断并标 `author_judgment`，不虚构文献缺口 |
| 事实底稿缺失/损坏 | 输出 failed/partial 结果并说明原因，不猜正文 |
| 输出契约字段无法自动映射 | 由 Agent 从原文填写；未填则 partial，不省略该键 |
| 渲染器缺失或超时 | DOCX 仍交付，预览状态明确为 unavailable |
| 超时或预算不足 | 复用已有 partial/complete 文件并说明覆盖范围，不重新开始空结果 |

## 10. 最小调用示例（仅说明接口，标注为示例）

输入目录含 `case.json`、`task.md`、事实底稿与文献库。示例输入与数值不是正式案例结果：

```bash
python "$SKILL_DIR/scripts/main.py" --input ./demo-input --output ./demo-output --work ./demo-work
```

Agent 在 `demo-work/` 写入示例契约值后：

```bash
python "$SKILL_DIR/scripts/main.py" --input ./demo-input --output ./demo-output --work ./demo-work --reuse
```

示意输出形状（字段值均为示例）：

```json
{"case_id":"demo","status":"partial","main_result":{"background":{"text":"示例背景"},"related_work":{"groups":[]},"research_gap":{"gap":"示例空白"},"contributions":[],"citation_anchors":[]},"sources":[],"delivery":{"status":"partial","contract_missing":["contributions"]}}
```

## 11. Harbor 运行契约（必须遵守）

- 评测器把 Skill 装到 `/skills/weekly-skill`，用官方 DeepSeek Harness 跑 3 个固定案例，每条件 3 次重复；模型、来源/案例版本、运行时与预算由平台记录，本 Skill 不编造基准分数。
- 运行期输入 `/input/case.json` + `task.md`；材料按题给。工作目录 `/app/work`，真实产物写 `/app/output`，含 `result.json`（全部原始 `output_contract` 字段 + `case_id`）。
- `result.json` 必须含诚实 `status`、`sources`、`uncertainty`、`change_records`；可编辑 DOCX 配真实渲染 PDF/PNG 预览，预览缺失时如实标注。
- Skill 资源 ≤50 个 UTF-8 文本文件、单文件 ≤500KB、总量 ≤2MB、无软链接；Skill 内不放 `.log`、二进制、缓存、测试夹具、`results/`、`outputs/`、`__pycache__`。
- 不伪造正式案例答案、分数或日志；正式测试案例与白板由平台提供。
- 执行预算 64 次模型请求、900 秒、每次响应 16384 token（含推理）；尽早保存诚实 partial 交付物并增量改进。

## 12. 方法与已知限制

采用契约优先的两遍工作流：第一遍只做输入发现、材料缓存与分组候选，第二遍由 Agent 完成语义写作并合成 DOCX/CSV/审计。分组候选用字段名启发式生成，不等同于语义聚类；结论转述、空白推导与贡献对齐依赖 Agent 通读原文，脚本不做语义判定。结构合法、文件可打开和公开检查通过都不证明所有科学论断、引用与贡献在科学上正确。

## 13. 提交资源约束

提交包只含 `SKILL.md` 与必要文本资源，不含论文、预制答案、正式案例输出、缓存或测试镜像。遵循平台限制：最多 50 个 UTF-8 文本文件，单文件 500 KB、总量 2 MB，无符号链接。不使用 `.log`、PDF/PNG、`.pyc`、`__pycache__`、`.git`、`results/` 或 `outputs/` 作为 Skill 资源。`SKILL.md` 首字节为 `---`，frontmatter 仅含 `name` 和 `description`。
