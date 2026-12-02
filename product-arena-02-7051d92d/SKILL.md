---
name: academic-polisher
description: 对 Markdown/TXT/JSON/LaTeX/DOCX 学术稿件执行最小编辑润色，交付完整润色稿、覆盖每句的 before/after/type/reason、术语与缩写表、语义守恒审计及 DOCX 内容单元差分。用于学术语言润色、校对和表达优化；不用于纯问答、擅自改写、补造事实或强化结论。
---

# 学术语言润色：最小编辑、逐句复核、语义守恒

交付不是建议，而是完整可编辑稿件与审计链。只改语法、句法、搭配、标点、术语和语域；作者主张、证据范围与信息顺序优先保留。

## 1. Workflow

总预算 **900 秒、64 次模型请求**；单次回复含推理不超过 16384 tokens。先读实际 `/input/task.md`、`/input/case.json` 和全部材料，以 `case_id`、问题及 `output_contract` 为准，不用示例键替代真实键。

1. **第一遍立即落盘**：
   ```bash
   python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work
   ```
   读取 `/app/work/parse.json`。脚本支持文本与 DOCX 段落/表格行内容单元，生成稳定 `source_id`、原句和受保护词元。骨架 `case_status=incomplete`，每个契约键均有根级镜像；未填值是显式 `missing_information` 对象，不是伪内容。
2. **建立全文编辑清单**：逐段、逐句覆盖指定章节。先记录原句，再做最小编辑；未改句也写一条 `type=unchanged`，`reason` 说明无需修改。不得只交修改句而遗漏原句。
3. **维护术语表**：列出主术语、允许缩写、全称/首次出现位置、发现的变体、统一形式及冲突。术语冲突不能猜测时保留原写法并列入人工确认。
4. **回读语义**：逐句比较否定范围、量词、情态、因果/相关、限定强度、数字与单位、引用编号、图表/公式指向。任何不同都恢复原表达，除非题目明确要求实质订正且另有证据。
5. **写中间值**：`/app/work/contract_values.json` 必须按实际 `output_contract` 全键填写；`/app/work/answers.json` 覆盖全部问题并附原文证据。润色稿应含全部指定内容，不以修改表代替全文。
6. **第二遍合成**：
   ```bash
   python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
   ```
   生成 `polished.md/.docx`、`revision_log.csv/.docx`、`docx_content_diff.json/.csv`，DOCX 输入另生成 `docx_content_diff.docx`。脚本以内容单元对齐 before/after，并关联逐句类型和理由。
7. **预算内迭代**：先保全诚实骨架，再修失败检查。剩余不足时保留已完成的完整章节，标 `incomplete` 与具体缺口，不重开空结果。

`contract_values.json` 的典型形状仅作接口示例：

```json
{
  "polished_text": "完整润色稿",
  "revision_log": [{"source_id":"manuscript.docx#u1#s1","before":"原句逐字","after":"改句逐字","type":"grammar","reason":"修正主谓一致"}],
  "terminology_consistency": {"terms":[],"abbreviations":[],"conflicts":[]},
  "unchanged_flags": [{"item":"42.7 kPa","kind":"data_unit","status":"unchanged","location":"manuscript.docx#u3#s1"}]
}
```

`type` 仅用 `grammar`、`terminology`、`register`、`clarity`、`other`、`unchanged`。能用一词修复就不改整句；确需重写时在 `reason` 解释局部修改为何不足。

## 2. Validation

交付前逐项执行，不能为全绿删除检查：

1. **完整性**：根级、`main_result`、`contract_fields` 均含全部原契约键；全文覆盖所有指定章节，逐句表覆盖 `parse.json` 每个句子，未改句也有记录。
2. **可复核性**：每条 `before` 与原文逐字一致，`after/type/reason` 齐全且类型受控；`revision_validation.problems=[]`。
3. **语义守恒**：数字、单位、引用、图表指向及否定/量词/情态/限定/因果词按顺序精确比较；`conservation.status=pass`。自动通过仍须人工判断否定范围和限定强度。
4. **术语一致性**：同一概念全篇主术语唯一，缩写首次为“全称 (缩写)”且后文一致；冲突进入 `uncertainty`，不得静默任选。
5. **DOCX 差分**：原段落和表格行均出现在 `docx_content_diff`；检查误删单元、空 after、错位对齐及类型/理由关联。
6. **状态诚实**：`parse.status=ok/partial/failed` 与 `case_status=complete/incomplete/blocked/failed` 分离。骨架为 `incomplete`；第二遍必填缺失为 `blocked`；验证未过为 `incomplete`；只有全部检查通过才是 `complete`。
7. **文件与答案**：实际打开 DOCX/CSV/JSON，答案覆盖所有问题且引文可定位；预览仅在真实渲染后登记，不可用时不声称已渲染。

## 3. Failure modes

| 症状 | 动作 |
|---|---|
| 缺 `case.json`、JSON 损坏或顶层异常 | 写诚实 `failed` 的 `result.json` 和异常记录，退出 1；不伪造完成状态。 |
| 第二遍仍有必填契约字段 | 保留显式 `missing_information`，`case_status=blocked`，退出 2；列明需要谁补什么。 |
| 原句漏记、before 不一致或类型非法 | 按 `source_id` 补齐/纠正，保持 `incomplete`，不得删句规避。 |
| 数字、引用、否定或限定词发生变化 | 恢复受保护词元并重新审计；语义差异加入人工确认。 |
| DOCX 读取失败、编码错误或部分材料不可读 | 保留可解析部分，`parse.status=partial/failed`，说明文件和错误；不猜不可见文本。 |
| DOCX 差分出现错位或空 after | 提供 `polished_units`（`source_id` + `text`）显式对齐，再运行第二遍。 |
| 术语表冲突、目标文体不明 | 不擅自统一；采用材料明确定义或保留原样，写入 `uncertainty`。 |
| 超时或请求将尽 | 使用已有骨架和部分稿，标明覆盖范围与缺口；不声称完整。 |

## 4. 最小调用示例

以下为 **SYNTHETIC 接口示例，非正式案例结果**：准备含 `case.json`、`task.md`、稿件的目录，运行上述两条命令，在中间步骤写入合成原句对应的契约值。第二遍退出码：0=complete，1=failed，2=blocked/incomplete；第一遍骨架预期为 0 且 `incomplete`。

## 5. 限制与资源

自动词元守恒不能证明科学语义完全等价，术语合理性及否定范围仍需人工复核。PDF/旧版 Office/图片不自动解析；本地未实际渲染的 PDF/PNG 不登记为产物。依赖见 `requirements.txt`，规则见 `assets/style-guide.json`，详细接口见 `references/usage.md`。

提交包仅含 UTF-8 文本资源：最多 50 个文件、单文件不超过 500 KB、总计不超过 2 MB；不得含二进制、`.log`、`.pyc`、`__pycache__`、测试夹具、`results/` 或 `outputs/`。测试一律放在提交包外并标为 SYNTHETIC。
