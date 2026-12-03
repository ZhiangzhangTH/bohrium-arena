---
name: academic-polisher
description: 把学术稿件文本片段（Markdown/TXT/JSON，不是 PDF）润色为符合学术语域、术语一致、语义不漂移的版本，并输出逐句 before/after/type/reason 修改说明与语义守恒清单。用于用户提供稿件文本并要求“学术语言润色/改写/校对/提高表达”时；按最小编辑原则只改语法、句法、搭配、标点、用词与语域，不重写结论。不用于纯内容问答、文献检索、翻译、参考文献格式转换、PDF 解析、数据补造或结论强化；任务未要求润色时不得擅自改写用户文本。
---

# 学术语言润色：最小编辑 + 语义守恒 + 逐句可复核

本技能先交付题目要求的“润色后完整文本 + 逐句修改说明”，再做语义守恒与契约覆盖检查。核心目标四个：**改得对**（语法/句法/搭配/标点/用词真正改掉，不是换一种说法掩盖）、**说得像**（目标文体与语域贴合，术语全篇统一）、**没改坏**（限定强度、数据、单位、引用编号、图表指向逐字保持）、**讲得清**（每处修改有 before/after/type/reason，第三方可判断该不该改）。

## 1. 输入与边界

先读实际 `/input/task.md`、`/input/case.json` 和材料文件。以 `case.json` 的 `case_id`、`questions`、材料路径与 `output_contract` 为契约；`output_contract` 字段名以实际文件为准（可能是 `polished_text`/`revision_log`/`terminology_consistency`/`unchanged_flags` 或其他写法），**必须保留全部原始字段**，不得只写本说明中的示例键。

适用边界：只处理 Markdown/TXT/JSON 文本片段。PDF、DOCX、图片等二进制输入不在本技能范围，脚本会标注 out of scope。正式材料没有预提取答案层，不得根据文件名、领域标签或本说明示例补造内容。

## 2. 标准执行流程

`SKILL_DIR` 表示已加载技能目录；平台安装位置为 `/skills/weekly-skill`。产物写入 `/app/output`，中间文件写入 `/app/work`。

### 第一步：立即建立骨架并解析材料

```bash
python "$SKILL_DIR/scripts/main.py" --input /input --output /app/output --work /app/work
```

该命令完成输入发现、材料读取、句级切分、受保护词元扫描，并写一版含全部契约键的 partial `result.json` 与 `work/parse.json`（材料缓存 + `protected_spans` 候选清单）。局部失败保留可用文件并降低状态，不猜正文。

### 第二步：逐句润色并填写契约值（不要只做核验）

读 `/app/work/parse.json` 与 `/app/output/result.json`，建立“契约字段 → 句级 source_id → 原文”清单。逐句（而不是整段重写）完成润色，然后写：

1. `/app/work/contract_values.json`——键必须来自当前 `output_contract`：

```json
{
  "polished_text": "填入逐句润色后的完整文本；此处仅为格式示例",
  "revision_log": [
    {
      "source_id": "material.txt#p2#s1",
      "before": "原文句子（逐字）",
      "after": "改后句子（逐字）",
      "type": "grammar",
      "reason": "主谓一致：单数主语应接单数谓语"
    }
  ],
  "terminology_consistency": {
    "terms": [{"term": "cell line", "first_use": "material.txt#p1#s1", "variants_found": ["cell strain"], "unified_to": "cell line"}],
    "abbreviations": [{"abbr": "NLP", "full": "natural language processing", "first_use": "material.txt#p1#s2"}],
    "conflicts": []
  },
  "unchanged_flags": [
    {"item": "42.7 ± 3.1 kPa", "kind": "data_unit", "status": "unchanged", "location": "material.txt#p3#s1"},
    {"item": "[12]", "kind": "citation", "status": "unchanged", "location": "material.txt#p2#s3"},
    {"item": "Fig. 2", "kind": "figure_ref", "status": "unchanged", "location": "material.txt#p4#s1"}
  ]
}
```

`revision_log` 的 `type` 必须来自受控词表（见第 4 节）；`unchanged_flags` 只记录真实未改的受保护项（数据/单位、引用编号、图表指向、限定词），不得虚报已检查。

2. `/app/work/answers.json`——按当前 `questions` 逐条回答，带证据：

```json
[{
  "question": "当前案例的原问题",
  "answer": "直接、完整回答；保留条件、数字、单位和限制",
  "evidence": [{"quote": "从材料中原样摘录的句子", "source_id": "material.txt#p2#s1"}],
  "uncertainty": "材料缺口或冲突；没有则为空字符串"
}]
```

答案数量必须覆盖全部问题。无法定位的引文保留并标为待核，不写成事实。

### 第三步：合成并生成可编辑产物

```bash
python "$SKILL_DIR/scripts/main.py" --input /input --output /app/output --work /app/work --reuse
```

合成命令合并契约值，生成 `result.json` 与可编辑产物：
- `polished.md` / `polished.docx`：润色后全文（原生可编辑，不是截图）
- `revision_log.csv` / `revision_log.docx`：逐句修改记录表

DOCX→PDF/PNG 预览由运行期 `office-renderer` 负责：若评测环境提供了 office-renderer 工具，则把 `polished.docx`、`revision_log.docx` 渲染为 `/app/output/preview/` 下的 PDF 与逐页 PNG，并把渲染结果回写到 `result.json.artifacts.preview`；若 office-renderer 不可用或渲染失败，保留 DOCX 并如实把 `preview_status` 标为未渲染/渲染失败，绝不伪造图片或成功状态。本地作者环境无 LibreOffice，因此本地合成测试的 `preview_status` 为 `not-rendered-locally`。

### 第四步：交付前检查

```bash
python "$SKILL_DIR/scripts/main.py" --input /input --output /app/output --work /app/work --reuse
```

（幂等，可重复运行。）读 `/app/output/delivery_report.json`：`status` 必须为 `complete`，逐项处理失败检查。`complete` 只表示公开契约与文件覆盖检查通过，不代表每个科学语义必然正确。

## 3. 最小编辑原则

1. 能改一个词解决就不改整句；能改句内语序就不整段重写。
2. 每次编辑只解决一个明确问题，修改类型可追溯。
3. 未修改的句子不进入 `revision_log`；只有真正需要保留的受保护项进入 `unchanged_flags`。
4. 重写只在语法错误或语域严重不符且局部修改无法修复时允许，且 `reason` 必须说明为何必须重写。

## 4. 修改类型受控词表

只允许这五个 `type`：

| type | 含义 |
|---|---|
| `grammar` | 主谓一致、时态/语态、冠词、介词、单复数、悬垂修饰、标点、长句切分 |
| `terminology` | 同一概念全篇统一译法/写法、缩写首次出现形式、大小写、连字符 |
| `register` | 学术语域与目标文体语气（去口语化、宣传化、绝对化、人称误用） |
| `clarity` | 不改含义前提下去冗余、名词化、直译腔、指代不明 |
| `other` | 不属于以上四类的必要修改；`reason` 必须说明 |

## 5. 限定强度守恒清单（改前改后逐字核对）

| 类别 | 必须逐字保持的项 |
|---|---|
| 否定 | not/no/never/without/unless/除非/非/无/未 的位置与范围 |
| 量词 | all/most/some/few/no/each/every/全部/多数/部分/少数/任何 |
| 情态 | may/might/could/should/must/can/will/可能/应当/必须/可以 |
| 因果 vs 相关 | cause/lead to/due to/result in 不得换成 correlate/associate/suggest |
| 数据与单位 | 数字、单位、精度、有效数字、百分比、误差范围逐字保留 |
| 引用编号 | [12]、[3,5,8]、Smith et al. (2024)、上标编号 |
| 图表指向 | Fig. 2、Figure 3(b)、Table 1、Eq. (4)、Scheme 1 |
| 限定词 | approximately/about/up to/at least/possibly/likely/suggest 等 |

## 6. 术语一致性规则

- 缩写首次出现写“全称 (缩写)”，后文只用缩写。
- 同一概念只用一个主术语；同义混用（如 cell line 与 cell strain）统一到首次定义形式。
- 大小写、连字符、希腊字母写法全篇一致（p-value 不混写 P value）。
- 中英混排时英文术语保留专业写法，中文释义首次出现后统一。
- 术语表内部冲突以材料首次定义为准，并在 `uncertainty` 中标注。

## 7. 按文体语气规则

| 目标文体 | 语气要点 |
|---|---|
| 期刊论文 | 客观、克制、第三人称为主；结论与证据强度匹配；避免绝对化与宣传语 |
| 学位论文 | 允许更完整论证与限定，仍保持正式；避免口语和情绪词 |
| 基金申请书 | 简洁，以目标与可行性为主线；可适度主动语态与第一人称，但不夸大 |
| 审稿回复 | 礼貌、直接回应；先引原意见再说明改动，不回避 |
| 摘要 | 完整自含、紧凑；不新增正文没有的结论；限定强度与正文一致 |

目标文体从 `case.json`/`task.md` 的 `style`/`register`/`genre` 字段读取；未指明时默认按“期刊论文”处理，并在 `uncertainty` 中标注该假设。

## 8. 异常处理

| 情况 | 处置 |
|---|---|
| 无 `case.json` | 脚本返回 1 并写 failed 结果；先确认 `/input` 存在 |
| 超长输入 | 按段落/句切分，分章节写 `contract_values.json`；超预算先保存 partial |
| 编码混乱（GBK/mojibake） | 脚本读入标注 `encoding_issues`，交付可读部分并在 `uncertainty` 说明 |
| 公式与引用混杂 | 公式、引用编号、图表指向视为受保护词元，不猜测含义、不改写 |
| 目标文体不明 | 默认期刊论文语域，标注假设，不来回切换语气 |
| 契约字段无自动映射 | 由 Agent 从材料填写；未填则 partial，不省略该键 |
| 术语表冲突 | 以材料首次定义为准，冲突写入 `uncertainty` |
| 预算/超时不足 | 使用已有 partial/complete 文件，说明覆盖范围，不重开空结果 |

## 9. 最小调用示例（仅说明接口，非正式案例结果）

输入目录含 `case.json`、`task.md` 和一段合成文本材料（示例中为虚构句，非正式案例答案）：

```bash
python "$SKILL_DIR/scripts/main.py" --input ./demo-input --output ./demo-output --work ./demo-work
# Agent 填写 demo-work/contract_values.json 与 answers.json 后：
python "$SKILL_DIR/scripts/main.py" --input ./demo-input --output ./demo-output --work ./demo-work --reuse
```

示意输出形状（数值与 ID 为示例）：

```json
{"case_id":"demo","status":"partial","main_result":{"polished_text":"<MISSING>","revision_log":"<MISSING>","terminology_consistency":"<MISSING>","unchanged_flags":"<MISSING>"},"sources":[{"source_id":"material.txt#p1#s1","quote":"The result were significant."}],"uncertainty":[],"delivery":{"status":"partial","contract_missing":["polished_text","revision_log","terminology_consistency","unchanged_flags"]}}
```

## 10. 方法与已知限制

采用“契约优先 + 两遍合成”内核：第一遍解析材料、句级切分并写骨架；第二遍由 Agent 逐句润色，脚本合并契约值并生成 DOCX/CSV 与交付审计。受保护词元扫描（数字单位、引用编号、图表指向、限定词）只作为语义守恒候选清单，不代答；术语表与逐句修改由 Agent 依据 `assets/style-guide.json` 完成。

已知限制：仅处理文本片段，不解析 PDF/Office 二进制；不翻译、不扩写、不新增材料外事实；本地无 LibreOffice，DOCX 预览由运行期渲染器负责；结构合法、文件可打开、契约检查通过都不证明所有科学语义正确，关键处需人工复核。

## 11. 提交资源约束

提交包只含 `SKILL.md` 及必要文本资源，不含稿件、预制答案、正式案例输出、缓存、`.log`、二进制、测试夹具或 `results/`/`outputs/` 镜像。遵循平台限制：最多 50 个 UTF-8 文本文件，单文件 500 KB、总量 2 MB，无符号链接。`SKILL.md` 首字节为 `---`，frontmatter 仅含 `name` 和 `description`。
