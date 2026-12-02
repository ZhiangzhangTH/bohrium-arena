---
name: paper-evidence-slides
description: 解析真实科研 PDF，重建双栏/多栏阅读顺序，提取标题、作者、摘要、章节、表格、公式、图表题注、脚注、参考文献及页眉页脚，并以物理页码和 bbox 回读证据；支持扫描页 OCR 降级、契约优先双遍交付，以及仅在任务明确要求时生成带原生备注和真实渲染预览的可编辑 PPTX。适用于论文结构化解析、原文问答、证据型阅读笔记和论文汇报；不用于无源文件写作或凭记忆补全。
---

# 论文完整解析与证据交付

先读取实际材料，再回答问题。默认交付 `result.json`、`document.json`、带锚点的 `document.md`、`quality.json`、`verification.json` 和 `delivery_report.json`；不得用摘要代替结构化全文，不得删除局部失败之外仍可用的产物。

## Workflow

1. **读取契约与真实输入。** 读取 `/input/task.md`、`/input/case.json` 和实际 PDF，以 `case_id`、问题、材料路径、`output_contract` 为边界。正式 PDF 没有预提取答案层；不得按文件名或领域标签补造内容。运行产物写 `/app/output`，中间文件写 `/app/work`，Skill 安装目录为 `/skills/weekly-skill`。
2. **第一遍立即写骨架并解析。** 执行：

   ```bash
   python /skills/weekly-skill/scripts/main.py --overlay
   ```

   骨架先镜像全部 `output_contract` 键，状态为 `incomplete`。随后逐行提取 PDF，以栏缝和真正跨栏元素做带状 XY-cut；单栏图表不得切断另一栏。保留标题、作者、单位、摘要、章节、正文、表格、公式、图与题注、参考文献、页眉页脚和脚注，不以印刷页码替代 1-based 物理页码。
3. **回读并定位缺口。** 读取 `/app/output/verification.json`、`delivery_report.json` 和 `document.md`。每个 block、表格单元格、参考文献证据段、页眉页脚都回读其 `page/bbox`；图框检查页内位置。用 `find_evidence.py` 检索问题证据，短引必须来自实际来源块。
4. **第二遍只填有证据的任务字段。** 将当前契约需要的语义值写入 `/app/work/contract_values.json`，键名取自本案例而非示例：

   ```json
   {
     "research_question": {
       "value": "示例：原文实际研究问题",
       "evidence": [{"source_id": "p1-b6", "quote": "示例：来源块内逐字短引"}]
     }
   }
   ```

   问答任务在 `/app/work/answers.json` 为每个问题写 `question/answer/evidence/uncertainty`。未报告就明确说未报告；引文无法定位时 `verified:false`，不能改成确定事实。然后复用同一 PDF 哈希的解析结果：

   ```bash
   python /skills/weekly-skill/scripts/main.py --reuse-parse
   ```

5. **仅在任务明确要求时制作 PPT。** 契约或任务要求 PPT/幻灯片时，才依据论文论证顺序编写 `/app/work/slide_plan.json`，并运行：

   ```bash
   python /skills/weekly-skill/scripts/main.py --reuse-parse --require-slides
   ```

   即使工作目录遗留 `slide_plan.json`，普通解析任务也不会生成 PPT。每页 1–4 条论断，每条有来源 ID 与逐字短引；数字和单位必须出现在证据中。输出 `presentation.pptx`、原生 `notesSlide`、`evidence_map.json`，再由最终 PPTX 实际导出 `preview/presentation.pdf` 和逐页 PNG。没有真实渲染器就报告失败，绝不用 HTML、设计稿或空白图冒充预览。
6. **最终审计并保留边界。** 逐项处理 `delivery_report.json` 的失败检查。`complete` 只表示当前公开契约、证据与文件检查通过，不代表隐藏评分或科学语义必然正确。在 900 秒、64 次模型请求总预算内先保存可用交付，再增量修复；不要为重跑而清空已有结果。

## Output contract

`result.json` 根对象必须包含 `case_id/status/case_status/parse/sources/uncertainty/change_records`，并将原 `output_contract` 的**每个键原样镜像到根对象**；`contract_fields` 同时保存镜像。固定字段如下：

| 字段 | 规则 |
|---|---|
| `parse.status` | 仅表示解析/回读：`ok`、`partial`、`failed` |
| `case_status` | 仅表示案例交付：`complete`、`incomplete`、`blocked`、`failed`；根 `status` 是其兼容镜像 |
| `missing_information[]` | 必填缺失时写 `{field, reason, needed, action}` 对象，并将案例置为 `blocked` |
| `sources[]` | block、表格、图、页眉页脚、参考文献的稳定 ID、物理页和 bbox |
| `uncertainty[]` | OCR、未报告、冲突、乱码、图片表格、未覆盖范围；兼容别名 `uncertainties[]` |
| `main_result` | `title/authors/abstract/sections/tables/logical_tables/equations/references/figures/running_heads/blocks/markdown` |
| `change_records[]` | 初始化、解析、回读、组装、可选幻灯片、真实渲染、审计及异常事件 |

空数组不自动等于“论文没有该结构”；若契约把它列为必填而解析无法确认，按缺失处理。骨架为 `incomplete`，可恢复但尚未满足交付要求也是 `incomplete`，必填信息或必需产物缺失为 `blocked`，输入/解析/顶层异常为 `failed`。禁止占位符和乐观完成状态。CLI 退出码：0=`complete`，2=`incomplete` 或 `blocked`，1=`failed`。

每个正文块含 `id/page/bbox/type/role/column/section/text/raw/markup/flags`；bbox 为 `[x0,y0,x1,y1]` PDF point，原点左上。表格保留 `cells[r,c,rowspan,colspan,bbox]`、Markdown/HTML 和题注；公式保留编号、原字符及上下标标记；参考文献 `evidence[]` 逐段记录来源。

## Validation

1. **输入与契约：** PDF 可打开并记录 SHA-256；根对象及 `contract_fields` 覆盖全部契约键，必填缺失均有显式 `missing_information` 对象。
2. **双栏与完整性：** 对照页面图像检查跨栏、同栏图表和跨页续接；字符覆盖目标不低于 0.98，检查标题作者摘要、章节、图表、公式、参考文献、页眉页脚与脚注是否漏项或串栏。
3. **页码/bbox 回读：** block 和表格单元格重新取文，公式比较字符，参考文献逐证据段核对，图框与页眉页脚检查坐标；`review` 不得记为通过。
4. **问答证据：** 问题数量全覆盖，答案的数字、单位、条件和限制有逐字短引；未定位引文保持 `verified:false` 并进入不确定性。
5. **可选演示：** 只有任务要求才检查 PPTX；重开验证 16:9、原生可编辑对象、逐页 notesSlide 和证据映射，最终 PDF 页数等于幻灯片数，PNG 可解码且非空白。
6. **状态与退出码：** `parse.status` 不替代 `case_status`；失败和降级必须与真实文件一致。运行 `audit_delivery.py` 后仍需读回最终 `result.json`，不能用“检查已运行”代替“检查已通过”。

## Failure modes

| 症状 | 动作 |
|---|---|
| 无 PDF、加密或损坏 PDF | 写 `case_status=failed`、`parse.status=failed` 和具体错误，保留契约镜像，退出 1，不猜正文 |
| 双栏中右栏讨论跑到左栏公式前 | 检查单栏图/表是否被误作通栏带；只让跨栏对象切带，再用 overlay 和块 ID 复核 |
| 扫描页无文字层且无 OCR | 受影响页标未恢复，其他页继续；案例降级并指出人工接管页，不把 OCR 文本当作已回读文字层 |
| 图片表格、无框表或复杂矢量图 | 保留题注、文字和 bbox，说明行列未恢复；不得编造单元格 |
| 公式缺 ToUnicode 或符号乱码 | 保留原字符、markup 和位置，披露 glyph 问题，不按语义猜写 LaTeX |
| 脚注被并入最后一条参考文献 | 将脚注排除出参考文献续条，分别保留来源并重新跑 bbox 回读 |
| 契约语义字段无自动映射 | 从原文填写第二遍输入；仍缺必填值时写 `missing_information` 并置 `blocked` |
| 普通任务目录中存在 SlidePlan | 跳过幻灯片生成，不创建 PPTX 或预览 |
| PPT 引文/数字不匹配 | 修正计划后重跑；保留解析结果，不降低证据校验来强行通过 |
| 渲染器缺失、超时或 PDF/PNG 校验失败 | 可保留真实 PPTX，但预览记失败，案例不得为 `complete`，不得伪造预览 |
| 顶层未处理异常 | 异常边界写诚实 `failed result.json`、错误和 `change_records`，退出 1 |
| 接近 900 秒或 64 请求预算 | 保存当前真实产物和覆盖范围，优先修复必填缺口，不重新开始空结果 |

## Dependencies and example

Python ≥3.10；核心依赖见 `requirements.txt`：PyMuPDF、python-pptx、Pillow。RapidOCR/onnxruntime 为可选离线 OCR，tesseract 为备选。真实 PPT 渲染使用 PATH 上的 LibreOffice，Windows 也可用本机 PowerPoint COM；运行脚本本身不需要网络。

```bash
python -m pip install -r /skills/weekly-skill/requirements.txt
# 最小普通解析；目录中需有 case.json、task.md 和实际 PDF
python /skills/weekly-skill/scripts/main.py --input ./demo-input --output ./demo-output --work ./demo-work
# 第二遍填值后
python /skills/weekly-skill/scripts/main.py --input ./demo-input --output ./demo-output --work ./demo-work --reuse-parse
```

以下仅展示接口形状，不是正式案例结果：

```json
{"case_id":"demo","status":"blocked","case_status":"blocked","parse":{"status":"ok"},"research_question":null,"sources":[],"uncertainty":["required field has no evidence-backed value"],"missing_information":[{"field":"research_question","reason":"required value absent","needed":"source-backed text","action":"read PDF and supply value"}],"change_records":[]}
```

方法阈值见 `references/layout-rules.md`，字段见 `references/output-schema.md`，设计边界见 `references/design-and-sources.md`。三栏以上、文字绕排、旋转页、无框无题注表格、纯图片表格和复杂矢量图仍可能退化；结构合法不等于所有科学语义正确。

提交包仅含 UTF-8 文本资源：最多 50 文件、单文件 ≤500KB、总计 ≤2MB、无符号链接；不得包含 `.log`、`.pyc`、`__pycache__`、二进制、测试夹具、`results/`、`outputs/` 或预制答案。`SKILL.md` frontmatter 只保留 `name` 和 `description`。
