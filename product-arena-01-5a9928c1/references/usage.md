# literature-translator 使用与维护

## 两遍调用

Python ≥3.10；安装 `requirements.txt`。平台路径为 `/skills/weekly-skill`、`/input`、`/app/work`、`/app/output`：

```bash
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work
# Agent 读 work/translation_plan.json 与 work/terms.json，填术语锁、全部译文和答案后：
python /skills/weekly-skill/scripts/main.py --input /input --output /app/output --work /app/work --reuse
```

第一遍在 PDF 解析前先写全契约键的 `incomplete result.json` 检查点，随后建立段号和术语索引；首遍不生成可选 Office 文件。第二遍使用 `--reuse`，此时才生成双语与术语 DOCX/CSV。只有缓存中的 `case_id` 与实际材料 SHA-256 清单完全一致才复用，否则重新解析。`--ocr auto|force|never` 控制扫描页策略，默认 `never`，无文字层不会猜写。默认安装仅需 `requirements.txt`；确需 OCR 时另装 `requirements-ocr.txt`。

## 输入与文件

输入为 `case.json`、`task.md` 和 PDF/JSON/Markdown/TXT 等实际材料。输出包括：

- `result.json`：全部 `output_contract` 字段的根镜像与 `contract_fields`，以及 `case_id/status/case_status/parse/sources/uncertainty/change_records/missing_information`。
- `bilingual_translation.docx`：按原章节分表的段号、原文、译文、译法依据。
- `terminology_table.docx`、`.csv`：可编辑术语表；CSV 是 UTF-8 BOM 的真实逗号分隔文件。
- `terminology_lock.json`：源变体、批准译名表层、真实出现段号和锁哈希。
- `document.json`、`quality.json`、`delivery_report.json`：解析缓存副本、保真检查与交付审计；`result.json.verification` 同步列出实际执行的检查、状态和统计。

## `work/contract_values.json`

键名来自当前案例 `output_contract`。典型值：

```json
{
  "terminology_table": [{
    "term_id": "T1", "term": "attention mechanism", "abbreviation": "AM",
    "full_form": "attention mechanism", "translation": "注意力机制",
    "source_variants": ["attention mechanism", "AM"],
    "target_surface_forms": ["注意力机制", "AM"],
    "locked": true, "keep_original": false, "domain": "深度学习",
    "translation_basis": "首见中文加缩写，后文可用批准表层", "note": ""
  }],
  "bilingual_paragraphs": {
    "P1": {"translation": "完整译文", "translation_basis": "直译；T1；数字原样", "uncertain": false},
    "P2": {"translation": "", "keep_original": true, "translation_basis": "公式保留原样", "uncertain": false}
  },
  "translation_notes": [{"note": "保留 however 的让步方向", "paragraph_ids": ["P3"]}],
  "untranslated_or_uncertain": []
}
```

以上是 **SYNTHETIC 接口示例**，不能复制成正式答案。`source_variants` 缺省时由 `term/abbreviation/full_form` 合并；`target_surface_forms` 缺省时仅允许 `translation`。所有条目必须 `locked:true`。脚本不自动翻译，也不会通过随意替换制造“一致”；漏用批准表层会产生 `locked_term_not_used` 并阻止完成。

公式或参考文献确需保留原文时可设 `keep_original:true`；公式的 `translation` 留空会由源式回填，其他类型仍须实际译文。每段可用 `uncertain:true` 和 `untranslated_or_uncertain` 记录原因，但存在不确定段时整案最多为 `incomplete`。

## 段号与跨页规则

`P1..Pn` 是本次材料清单下的全文稳定序号，`source_key` 来自材料名与源块 ID。跨页正文/摘要只有相邻页、前块 `continues_next_page`、后块 `continued_from_previous_page`、前块无句末标点且后块小写开头/前块连字符结尾时才合并。`continuation_links` 保存页码、源 ID 和连接方式；公式、标题、表格和参考文献不借该规则合并。

## `work/answers.json`

```json
[{"question":"原问题","answer":"带条件、数字和单位的完整答案","evidence":[{"source_id":"p2-b4","quote":"该源块内逐字原文"}],"uncertainty":""}]
```

问题数必须覆盖案例。quote 未定位会标 `verified:false`；第二遍为 `blocked`，不得删除证据字段伪装完成。

## 状态与缺失

- `parse.status=ok/partial/failed`：仅表示解析。
- `case_status=complete/incomplete/blocked/failed`，根 `status` 与其相同。
- 第一遍骨架始终 `incomplete`，待填项 `blocking:false`。
- 第二遍必填字段、译文、锁术语、证据或必需文件缺失/无效：`blocked`，对应项 `blocking:true`。
- 无 case/材料为 `blocked`；无可用解析内容或未处理顶层异常为 `failed`。异常处理器按实际 `--output` 写 `result.json` 并非零退出。
- 缺失值保留为类型相符的 `null/[]/{}`，原因、动作和是否阻塞写在 `missing_information.items[]`，不写占位字符串。

## 可机器复核的内容

`translation_quality` 与每段 `fidelity_checks` 比较数字/单位、引用、图表/公式引用、保护公式；检查否定、限定、确定性/模态、因果/让步线索。术语锁按源出现点检查译名。词典式线索检查可能漏掉意译或产生需人工判断的告警，因此通过不等于科学语义自动正确，失败必须回源修正或明确标不确定。

## 依赖、维护与限制

核心依赖 PyMuPDF、python-docx；OCR 依赖可选。无网络需求。平台负责 DOCX 预览，本地不伪造 PDF/PNG。三栏以上、旋转页、文字绕排、复杂矢量公式、纯图片表格和弱 OCR 仍需人工复核。

资源包最多 50 个 UTF-8 文本文件，单文件不超过 500KB，总量不超过 2MB；不得包含软链接、二进制、`.log/.pyc/__pycache__`、测试夹具或 `results/outputs`。SYNTHETIC 测试及真实运行记录只放外部 `bohrium/arena-tests/product-arena-01-5a9928c1`。
