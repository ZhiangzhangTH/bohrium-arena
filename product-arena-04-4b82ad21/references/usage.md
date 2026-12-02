# intro-related-work-writer 使用说明

## 输入与输出

读取实际 `/input/case.json`、`task.md`、本文事实底稿与文献库。第一遍生成缓存和 incomplete 骨架；Agent 完成语义写作后，以 `--reuse` 第二遍合成。两条命令见 `SKILL.md`。

最终文件：

- `result.json`：`case_id`、同步的 `status/case_status`、独立 `parse.status`、全部原始 `output_contract` 根字段与 `contract_fields`、`main_result`、文献元数据、来源、缺口、不确定性、修改记录和产物清单。
- `intro_draft.docx`：可编辑的四部分成稿、锚点表与参考文献元数据表。
- `citation_anchors.csv`：逐论断的引用、source_id、原文短引和核对状态。
- `delivery_report.json`、`quality.json`：公开检查，不代表科学正确性的替代证明。
- `preview/`：只有真实渲染时才含 PDF；否则报告 unavailable。

## work/contract_values.json

原始 `output_contract` 键优先。五个规范字段使用以下形状；每个 `evidence` 都是可定位原文数组，不能用自己改写的话冒充 quote。

```json
{
  "background": {
    "text": "完整背景正文",
    "claims": [{"text": "具体论断", "citations": ["ref1"], "anchor_id": "a1"}]
  },
  "related_work": {
    "grouping_dimensions": ["方法路线", "数据与评价"],
    "groups": [{
      "name": "路线名", "dimension": "方法路线", "comparison": "同维度比较与取舍",
      "works": [{"ref_id": "ref1", "conclusion": "准确转述", "applicability": "原文条件", "limitation": "原文局限"}]
    }]
  },
  "research_gap": {
    "gap": "由证据支持的空白",
    "derivation": [{
      "from_ref": ["ref1"], "cited_limitation": "原文局限的忠实转述", "gap_point": "由此得到的缺口",
      "evidence": [{"source_id": "refs.md#L4", "quote": "原文短引"}]
    }],
    "how_this_work_fills": "与本文方法和实验的对应关系",
    "author_judgment": ["明确属于作者的判断"]
  },
  "contributions": [{
    "id": "c1", "claim": "有边界的贡献", "method_evidence": "第3节模块B",
    "figure_evidence": "Fig.2", "result_evidence": "Table 1实验A", "scope": "仅所述数据与条件",
    "evidence": [{"source_id": "notes.md#L8", "quote": "包含方法/图表/结果的原文"}]
  }],
  "citation_anchors": [{
    "anchor_id": "a1", "claim": "成稿中的逐字论断", "citations": ["ref1"],
    "evidence": [{"source_id": "refs.md#L2", "quote": "支持该论断的原文短引"}],
    "verified": "verified"
  }]
}
```

`verified` 仅取 `verified/unverified/author_judgment`。作者判断不得挂他人引用；unverified 会阻止 complete。引用文献的 title/authors/year/venue 必填，DOI 可选。需要外部核验时，在 `work/literature_overrides.json` 写同 `ref_id` 的完整记录、`metadata_verification=externally_verified` 和真实 `metadata_sources` URL。

## work/answers.json 与 draft_spec.json

`answers.json` 是数组，`question` 必须与输入逐字一致，`answer` 直接回答，`evidence` 为 source_id/quote 数组。可选 `draft_spec.json` 遵循 `assets/section-template.json`；未提供时，脚本从同一组契约值组装正文、参数化的贡献表、锚点表和元数据表，避免多份数值漂移。

## 状态与缺失规则

- 第一遍骨架始终 `case_status=status=incomplete`。
- 第二遍任何必填契约、问题、证据或元数据缺失：对应值或根 `missing_information` 中写显式对象，案例为 `blocked`。
- 有值但引用、空白或贡献校验失败：`incomplete`；修复前不得写成已核实事实。
- 全部公开检查通过且 DOCX/CSV 可写：`complete`；预览 unavailable 会保留不确定性，不伪造文件。
- 顶层异常：`failed`，真实错误写入 result 并非零退出。
- `parse.status=ok/partial/failed` 只表示全部/部分/无材料成功解析，与上述案例状态独立。

## 方法与限制

候选分组是字段启发式，不是语义聚类；短引匹配只能证明文字可定位，不能证明转述、因果推导或贡献强度正确。Agent 必须回到全文核对。渲染字体和分页可能随环境变化，应人工检查 DOCX/PDF。没有原文或元数据时，不得用模型记忆补齐。
