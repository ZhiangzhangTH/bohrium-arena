# Nanopub-extractor 使用与字段字典（2.0）

## 两遍调用

```bash
python /skills/weekly-skill/scripts/main.py
# Agent 读 work/source_index.json，按需读取 work/sources.jsonl 中的相关行，
# 不要一次性读入完整 work/parse.json 或 document.md；写下面两个真实工作文件
python /skills/weekly-skill/scripts/main.py --reuse
python /skills/weekly-skill/scripts/export_nanopub.py \
  --result /app/output/result.json --out /app/output/nanopublications.json \
  --trig /app/output/nanopublications.trig
```

第一遍在解析前先写检查点，随后只解析并建立骨架：`case_status=incomplete`，所有原始 `output_contract` 键在根和 `contract_fields` 中均为 null，`missing_information` 说明等待第二遍。`work/source_index.json` 是紧凑定位索引，`work/sources.jsonl` 每行保留一条完整来源；`result.json.sources` 仅保留 300 字符短引，避免重复整篇原文。第二遍缺少必填值时，相应键仍为 null/空容器，`missing_information[]` 为含 `field/required/phase/reason/action` 的对象，状态为 `blocked`。解析状态独立使用 `parse.status=ok|partial|failed`。默认安装仅需 `requirements.txt`，OCR 另装 `requirements-ocr.txt`。

## work/contract_values.json

键名必须逐字来自当前 case 的 `output_contract`。典型结构如下（仅 SYNTHETIC 字段形状，不是正式答案）：

```json
{
  "assertions": [{
    "id": "a01", "subject": "SYNTHETIC treatment A", "predicate": "decreases",
    "object": "SYNTHETIC blood pressure", "direction": "subject_to_object",
    "negated": false, "modality": "observation", "condition": "SYNTHETIC patients",
    "qualifier": "SYNTHETIC 8.2 mmHg (95% CI 6.1-10.3)", "scope": "SYNTHETIC trial",
    "text": "SYNTHETIC assertion text", "source_ids": ["p2-b1"],
    "confidence": "high", "confidence_basis": ["direct quote covers all claim components"],
    "identifier": "a01"
  }],
  "evidence_bindings": [{
    "id": "b01", "assertion_id": "a01", "source_id": "p2-b1",
    "quote": "copy the actual contiguous source sentence here",
    "position": {"page": 2, "block_id": "p2-b1"}, "evidence_type": "direct",
    "relation": "supports", "minimality_rationale": "one sentence covers subject, relation, object, condition and qualifier"
  }],
  "provenance": {
    "title": "", "authors": [], "year": "", "version": "", "source_type": "pdf",
    "doi": "", "url": "", "identifier": "", "input_path": "", "source_sha256": "", "license": ""
  },
  "quality_checks": [], "machine_readable_export": {}
}
```

`provenance` 的空值表示源未报告/尚未解析，不是可随意填写的示例元数据。`machine_readable_export` 总是由脚本从实际断言、证据、来源重算。

## 字段字典

| 字段 | 含义与约束 |
|---|---|
| `assertions[].id` | Agent 局部稳定 ID，如 a01；不能随排序漂移 |
| `subject/predicate/object/direction` | 一个命题的主体、受控关系、客体和方向；主客体不能混淆 |
| `condition/qualifier/scope` | 样品、人群、设置、数据集、时间窗、数值、单位、CI、p 值和范围 |
| `negated/modality` | 否定，以及 assertion/hypothesis/suggestion/observation/prediction |
| `text` | 忠实于来源的完整单命题自然语言表述 |
| `confidence/confidence_basis` | high/medium/low/unset 及可检查理由 |
| `evidence_bindings[].quote` | 声明 source_id 内的最短充分连续原文；脚本回读 |
| `position` | page/block_id/bbox/char_start/char_end/offset_basis；page 仅用于真实 PDF 物理页 |
| `evidence_type` | direct（原文直接陈述）或 inferred（显式额外推理；输入 indirect 会规范为 inferred） |
| `relation` | supports/contradicts/context |
| `minimality_rationale` | 为何删去更多文字会损失必要成分；间接证据的推理步骤也写在这里 |
| `verified/verification` | 脚本写出的回源结果、精确或空白规范化方法、匹配来源和字符偏移 |
| `provenance` | 论文完整身份链；空字段进入 uncertainty，不能虚构 |
| `quality_checks[]` | check_type/severity/verdict/basis/detail/suggestion；自动检查在前，人工检查追加 |

## 自动检查与状态

脚本检查：强因果/对比但无条件与限定（overbroad）、无证据或过短间接证据、quote 未回源、主体不在引文、缺 source/position、谓词不在词表、主客体相同。`result.json.verification` 与 `delivery_report.json` 同步列出实际执行的检查及 pass/fail。error 级问题或任何 quote 未验证使 case 至多为 incomplete；第二遍必填缺失为 blocked；全部解析失败为 failed。

## JSON 与 TriG

`nanopublications.json` 顶层含 `@context/schema/case_id/generated_at/count/nanopublications/quality_checks/serializations`。每条含稳定 `@id`、`assertion`、`evidence`、`provenance`、`publication_info`、`confidence`。URN 对同一科学内容稳定；命题或证据改变会生成新摘要。

`nanopublications.trig` 使用标准 `np:`、`prov:`、`dct:` 前缀，每条纳米出版物具有 assertion、provenance、publication info 三个 named graph。quote、direct/inferred、verified、论文标识和出版元数据均进入 RDF；空元数据保持空字面量，不伪造 DOI 或许可证。

## 限制

PDF 多栏、扫描页、OCR、复杂表格和位图数值可能需人工视觉复核。DOCX 是可选可读副本，PDF/PNG 预览必须由运行时渲染器真实生成。自动结构检查不证明科学命题为真。
