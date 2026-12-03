# 使用与维护说明（paper-structured-notes）

## 一句话用途

把一篇真实论文（主要输入 PDF，也可能为结构化文本）转成与论文自身章节一致、字段齐备、可检索、可回原文的结构化笔记：章节对齐笔记 + 论文卡片 + 知识点 + 来源回链，并生成可编辑 DOCX/Markdown。

## 适用条件（什么时候用，什么时候不用）

**使用**：用户提供论文 PDF/文本，要求“文献总结与结构化笔记、章节总结、论文卡片、知识点提取、原文问答、可核对阅读笔记”。

**不使用**：无源文件的凭记忆写作、单纯语言润色、参考文献格式转换、生成/合并 PDF、要求制作 PPT（那属于 paper-evidence-slides 的演示能力，本技能只做笔记）。

## 目录结构

```
SKILL.md                        触发与完整工作流
requirements.txt                Python 依赖
scripts/main.py                 两遍式入口：解析 → 组装 → DOCX/MD → 审计
scripts/build_docx.py           JSON spec → 可编辑 DOCX
scripts/audit_delivery.py       交付覆盖审计（写 delivery_report.json）
scripts/verify.py               源文回读（bbox 重新取文）
scripts/pdfdoc/                 论文解析器：章节/表格/公式/阅读顺序/OCR
assets/answers-template.json    answers.json 模板
assets/notes-template.json      contract_values.json 模板（含示意值）
assets/paper-card-fields.json   论文卡片字段字典
assets/result.schema.json       result.json 结构
references/usage.md             本文件
references/design-and-sources.md 方法与来源边界
```

## 调用方式（两遍）

平台把 Skill 装到 `/skills/weekly-skill`，运行期输入在 `/input/case.json` + `/input/task.md` + PDF，工作目录 `/app/work`，产物目录 `/app/output`。

```bash
# 第一遍：发现输入、解析 PDF、写骨架 result.json 与 work/parse/*
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work

# Agent 读 /app/output/document.md 与 /app/output/document.json，
# 按 SKILL.md 规则写：
#   /app/work/answers.json
#   /app/work/contract_values.json
# 然后第二遍（--reuse 按 PDF SHA-256 安全复用解析）：
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
```

本地（非 /input、/app/output 路径）可显式传目录：

```bash
python "$SKILL_DIR/scripts/main.py" --input ./demo-input --output ./demo-output --work ./demo-work
```

## 输入契约

- `case.json`：`case_id`、`questions`（可选）、`output_contract`（字段或描述）。
- `task.md`：具体交付要求。
- 材料：PDF 为主；也支持 `.md/.txt/.json/.csv/.bib/.ris` 作为结构化文本。

## 输出文件（/app/output）

| 文件 | 说明 |
|-|-|
| `result.json` | 顶层保留全部原 `output_contract` 字段 + case_id/status/sources/uncertainty/change_records/answers/main_result/quality/contract_fields |
| `structured_notes.docx` | 可编辑笔记（论文卡片表 + 章节对齐笔记 + 知识点表） |
| `structured_notes.md` | 可检索 Markdown 版本 |
| `paper_card.json` | 论文卡片字段表（机器可读） |
| `document.json` / `document.md` | 带锚点的完整解析结果 |
| `quality.json` | 解析质量（字符覆盖、阅读顺序、表格/公式/参考文献计数） |
| `verification.json` | 源文回读报告 |
| `delivery_report.json` | 契约覆盖审计 |
| `preview/` | 有渲染器时生成 DOCX 的真实 PDF/PNG；否则 `render_report.json` 明示 unavailable |

## 锚点格式（找得回）

- `page`：1 起物理页序（含封面），不是印刷页码。
- `source_id`：正文块 `p{page}-b{序号}`；表格 `p{page}-t{序号}`。
- `bbox`：`[x0,y0,x1,y1]`，PDF point，原点左上。
- 每条回链含 `note_ref / note_kind / source_id / quote / page / bbox / kind / verified`。
- `verified=true` 表示引文在解析文本中逐字命中；否则标 false 并写 note，不把未核实内容写成事实。

## 异常与降级

见 SKILL.md 第 6 节：扫描件（无文本层且无 OCR 引擎时标未恢复）、加密 PDF、双栏错序、图表/公式缺失、超长文、非中文论文，均写诚实 status 与 uncertainties，保留已完成部分，不伪造预览。

## 自查方法

1. `delivery_report.json` 的 `status` 应为 `complete`（或明确 partial 的原因）。
2. `result.json` 的 `contract_fields` 与 case 的 `output_contract` 键一一对应，无 `<MISSING>`。
3. `main_result.source_backlinks` 每条 `verified` 为 true，且 `source_id` 能在 `sources` 中找到。
4. `structured_notes.docx` 可用 Office 打开，`structured_notes.md` 章节顺序与 `document.json` 的 `sections` 一致。

## 维护

- 新增论文卡片字段：改 `assets/paper-card-fields.json`，并在 `scripts/main.py` 的 `PAPER_CARD_FIELDS` 同步。
- 调整章节对齐粒度：改 `scripts/pdfdoc/structure.py` 的标题识别规则；笔记字段本身由 Agent 按 `document.json` 的 section path 对齐。
- 提交前确保 Skill 目录无 `.log`、二进制、`__pycache__`、`.git`、`results/`、`outputs/` 等非文本资源，且总文件数 ≤50、总量 ≤2MB。
