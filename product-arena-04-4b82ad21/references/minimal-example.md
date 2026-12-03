# 最小调用示例（完全虚构，仅演示接口）

> 本示例中的论文、数据、结果和引文均为合成占位，不是正式竞赛案例，不是科研事实，也不得复制到真实稿件。

## 1. 输入

目录包含：

```text
input/
├── case.json
├── task.md
└── materials/
    ├── current-draft.md
    ├── example-a.md
    └── example-b.md
```

`case.json` 示例：

```json
{
  "case_id": "dev-synthetic-001",
  "materials": [
    "materials/current-draft.md",
    "materials/example-a.md",
    "materials/example-b.md"
  ],
  "evidence_scope": "closed_materials_only",
  "output_contract": {
    "type": "object",
    "properties": {
      "introduction": {"type": "string"},
      "related_work": {"type": "string"},
      "sources": {"type": "array"},
      "uncertainties": {"type": "array"},
      "change_records": {"type": "array"}
    },
    "required": ["introduction", "related_work", "sources", "uncertainties", "change_records"],
    "additionalProperties": true
  }
}
```

`task.md` 示例：

```text
仅根据所给三份虚构材料，用中文起草引言和相关工作；保留研究空白推导、贡献与本文结果映射。不得联网。
```

三份材料的虚构内容分别为：示例 A、B 均在“平稳噪声”假设下研究示例信号去噪；本文草稿实际描述一种噪声状态门控方法，并在所给合成数据上报告示例误差由 0.8 降为 0.6。Agent 只能把这些内容当作开发夹具读取。

## 2. 调用

普通 Agent 请求：

```text
读取 <skill-dir>/SKILL.md，按其中的证据账本与审计流程处理 input/task.md；不得联网。将中间文件放入 work/，最终可编辑稿件和检查报告放入 output/。
```

最小准备与命令行检查（由 Agent 读取实际材料后执行）：

```bash
# 先建立合法 partial 闭环；这里已读取并确认 current-draft.md 是待编辑源稿
python <skill-dir>/scripts/prepare_case.py \
  --case input/case.json \
  --work-dir work \
  --output-dir output \
  --editable-source materials/current-draft.md \
  --artifact-name manuscript.md

# 纯生成且无源稿时，首次准备改用 --empty-artifact manuscript.md；
# 不得与 --editable-source 同用，也不得占用 result.json 或审计报告等保留文件名。

# 后续分析在同一 result.json 和 work/evidence_ledger.json 上增量进行
python <skill-dir>/scripts/verify_doi.py \
  --ledger work/evidence_ledger.json \
  --output output/citation_metadata_audit.json

python <skill-dir>/scripts/audit_ledger.py \
  --ledger work/evidence_ledger.json \
  --result output/result.json \
  --case input/case.json \
  --artifact-root output \
  --source-root input \
  --strict \
  --output output/audit_report.json
```

准备命令只生成 `partial` 占位结果、复制已确认源稿并立即运行初始合同审计，不生成科研内容。`verify_doi.py` 命令在本封闭示例中不会联网，应记录“未检查/无 DOI”，不能制造验证成功。`audit_ledger.py` 命令在最终分析后检查字段、产物文字和 ID 对齐；当证据记录添加 `text_path`（例如 `materials/example-a.md`）时，`--source-root input` 会实际回读该文本并反查 `quote`，否则该记录不进入 `source_quote_audit.verified`。脚本仍不能验证示例文字的科学含义。

## 3. 账本中的必要链条（示意）

以下为字段节选，不能替代完整账本：

```json
{
  "task_mode": "full_introduction",
  "sources": [
    {"source_id": "SRC-A", "role": "literature", "title": "示例研究甲（虚构）", "reading_depth": "full_text"},
    {"source_id": "SRC-B", "role": "literature", "title": "示例研究乙（虚构）", "reading_depth": "full_text"},
    {"source_id": "SRC-M", "role": "current_paper", "title": "本文示例稿（虚构）", "reading_depth": "full_text"}
  ],
  "gaps": [
    {
      "gap_id": "G1",
      "derivation_type": "shared_limitation",
      "status": "supported",
      "premise_evidence_ids": ["E-A-SCOPE", "E-B-SCOPE"],
      "depends_on_claim_ids": ["CL2"],
      "scope": "仅限三份虚构示例材料中的平稳噪声设定",
      "search_basis": "封闭材料，不进行领域外推",
      "challenge": "在示例设定中处理噪声状态变化",
      "response_contribution_ids": ["C1", "C2"]
    }
  ],
  "contributions": [
    {
      "contribution_id": "C1",
      "type": "method",
      "statement": "本文在噪声状态变化的合成条件下采用示例噪声状态门控方法",
      "status": "supported",
      "work_status": "completed",
      "gap_ids": ["G1"],
      "method_evidence_ids": ["E-M-METHOD"],
      "result_evidence_ids": [],
      "strength_limit": "不推广到真实数据或其他任务"
    },
    {
      "contribution_id": "C2",
      "type": "empirical",
      "statement": "在同一合成开发数据上比较固定门控与状态门控，报告示例误差分别为0.8和0.6",
      "status": "supported",
      "work_status": "completed",
      "gap_ids": ["G1"],
      "method_evidence_ids": ["E-M-METHOD"],
      "result_evidence_ids": ["E-M-RESULT"],
      "strength_limit": "仅为给定虚构数据的描述性结果，不主张统计显著性或普遍优越性"
    }
  ]
}
```

审计时，`E-A-SCOPE`、`E-B-SCOPE`、`E-M-METHOD`、`E-M-RESULT` 必须实际存在并含定位；`CL2` 必须是最终稿件中的 `synthesis` 论断，且其 `evidence_ids` 同时包含 `E-A-SCOPE` 与 `E-B-SCOPE`。`G1.response_contribution_ids` 与 `C1.gap_ids`、`C2.gap_ids` 必须互为镜像；已完成贡献标记 `work_status: completed`，性能句子还需建立指向 `E-M-RESULT` 的 `claims` 记录。

## 4. 主结果节选（示意）

```text
引言（完全虚构的示例输出）：示例 A 与示例 B 分别采用两类去噪机制，但二者的
实验均设定为平稳噪声 [示例A, 示例B]。这一共同范围使噪声状态变化下的处理
效果成为本示例要检验的问题。为此，本文示例稿采用噪声状态门控；在所给合成
数据上，示例误差由 0.8 变为 0.6。上述结果仅适用于本开发夹具。

相关工作（完全虚构的示例输出）：按噪声假设而非发表年份，可将两项示例工作
放在同一比较主题中。二者在机制上不同，但均未将状态变化纳入已报告评价 [示例A,
示例B]；因此，本示例比较的是适用条件，而非声称二者在真实任务中无效。
```

`result.json` 应包含合同要求的 `introduction`、`related_work`、`sources`、`uncertainties`、`change_records` 和原 `case_id`，并加入合同允许的 `status`、`artifacts`。主文本同时写入可编辑的 `manuscript.md`；账本和真实脚本输出写入输出目录。

## 5. 必须呈现的异常示例

- 若只有示例 A、B 的题名而没有正文/摘要：两条相关方法论断不能标为 `direct`，空白保留 `candidate`，`status` 至多为 `partial`。
- 若本文草稿删去结果段：贡献中的“误差由 0.8 降为 0.6”必须删除，`result_evidence_ids` 不能指向虚构结果。
- 若两项工作分别使用不同任务定义：不得以共同“平稳噪声”标签推出共同限制，需先证明问题设定可比。
- 若 `output_contract` 增加必填字段但未提供信息：保留该字段并按合同表达空值/部分结果，同时在不确定性中说明，不能省略字段或编造填充。

这些异常用于说明行为边界；开发测试的真实退出码和报告应另行保存，不在本示例中预写成正式成绩。
