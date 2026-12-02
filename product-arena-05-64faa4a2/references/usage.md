# method-experiment-writer 使用说明

## 输入、两遍调用与产物

完整读取 `/input/case.json`、`task.md` 和材料。第一遍运行 `scripts/main.py` 生成 `work/parse.json`、显源候选 `work/repro_candidates.json` 和 incomplete 结果骨架。Agent 根据全文写中间文件后，以 `--reuse` 第二遍校验与合成。命令见 `SKILL.md`。

最终产物：

- `method_experiments.docx`：可编辑方法、环境、参数、数据、基线、指标、结果、统计、限制和复现章节。
- `parameter_table.csv`：参数名、原始值、单位、作用域、source_id 与短引。
- `evidence_table.json`：规范事实、来源、潜在冲突和解决记录。
- `result.json`：原始契约根镜像、独立解析/案例状态、主结果、缺口、不确定性、修改记录和产物清单。
- `delivery_report.json`、`quality.json`；`preview/` 只在真实渲染成功时含 PDF。

## work/contract_values.json

原始 `output_contract` 键优先。规范字段形状如下。所有 `evidence` 均为数组，含 `source_id` 和原样 `quote`；不要用转述代替短引。

```json
{
  "method_steps": [{
    "id": "s1", "input": "原始输入", "operation": "实际处理", "output": "实际输出",
    "decision": "有分支时填写", "command": "有实际命令时填写",
    "evidence": [{"source_id": "pipeline.md#L3", "quote": "原文步骤"}]
  }],
  "environment": [{
    "name": "torch", "value": "2.3.1", "scope": "training",
    "evidence": [{"source_id": "env.yaml#/runtime/torch", "quote": "runtime.torch: \"2.3.1\""}]
  }],
  "parameters": [{
    "name": "learning_rate", "value": 0.001, "unit": "dimensionless", "scope": "training",
    "evidence": [{"source_id": "run.txt#L12", "quote": "parameter learning_rate=0.001 unit=dimensionless scope=training"}]
  }],
  "datasets": [{
    "name": "实际数据集", "version": "实际版本", "preprocessing": "实际处理",
    "splits": [{"name": "train", "size": 800, "ratio": "80%", "random_method": "seeded split", "purpose": "training"}],
    "evidence": [{"source_id": "data.md#L5", "quote": "包含版本、处理和划分的原文"}]
  }],
  "baselines": [{
    "name": "实际基线", "version": "实际提交/版本", "conditions": "相同数据与评测条件", "budget": "实际训练/计算预算",
    "evidence": [{"source_id": "protocol.md#L8", "quote": "基线设置原文"}]
  }],
  "metrics": [{
    "name": "F1", "definition": "材料中的计算定义", "direction": "higher is better", "split": "test",
    "evidence": [{"source_id": "protocol.md#L10", "quote": "指标定义原文"}]
  }],
  "results": [{
    "experiment": "main", "method": "ours", "metric": "F1", "value": 0.81, "unit": "dimensionless", "split": "test",
    "evidence": [{"source_id": "run.txt#L12", "quote": "test F1=0.81"}]
  }],
  "repetitions": {
    "count": 3, "seeds": [11, 22, 33], "aggregation": "mean and standard deviation",
    "evidence": [{"source_id": "protocol.md#L14", "quote": "3 runs with seeds 11,22,33; mean and standard deviation"}]
  },
  "statistics": {
    "method": "实际检验或不适用依据", "reporting": "实际区间、离散性、校正等",
    "evidence": [{"source_id": "protocol.md#L15", "quote": "统计方法原文"}]
  },
  "limitations": [{
    "condition": "具体输入/资源/分布条件", "consequence": "材料支持的后果", "scope": "适用边界",
    "evidence": [{"source_id": "notes.md#L20", "quote": "具体限制原文"}]
  }],
  "reproducibility": {
    "code_version": "实际commit", "data_access": "实际获取方式", "commands": ["实际命令"],
    "evidence": [{"source_id": "README.md#L4", "quote": "commit与运行命令原文"}]
  }
}
```

示例仅展示字段形状，所有值必须由当前案例替换。数值不能从字段名或常见实践推定。`unit` 若确为无量纲可写 `dimensionless`，其他单位需有来源或人工确认。没有统计、多个种子或数据版本时，不填“常规值”；保留显式缺失并交人工确认。

## 其他中间文件

- `answers.json`：数组，`question` 逐字匹配输入，`answer` 直接回答，`evidence` 为 source_id/quote 数组。
- `draft_spec.json`：可选，结构见 `assets/section-template.json`。自定义正文也接受数字回源与参数一致性检查。未提供时从同一规范事实生成 DOCX 和 CSV，避免表格/正文漂移。
- `resolutions.json`：数组。对候选中的同域冲突写 `conflict_id`、`status=resolved` 或 `not_a_conflict`、`rationale`；选值时附 `selected_fact_ids`，需要作者决定时附 `human_confirmation`。不同训练/测试作用域不能仅靠同名判冲突，Agent 仍须语义检查。

## 状态、异常与限制

第一遍骨架始终 `incomplete`。第二遍任何必填字段、来源、数字依据或冲突解决缺失，写显式对象并 `blocked`；自定义正文数字无源或参数不一致为 `incomplete`；公开检查全部通过且 DOCX/CSV 可写为 `complete`。顶层异常为 `failed` 并非零退出。`parse.status=ok/partial/failed` 独立表示解析覆盖。

抽取器不理解科学语义，无法证明某配置实际执行、某基线公平或某统计方法适当。短引匹配与数字匹配是保守防漏检查，不替代全文阅读。扫描 PDF、复杂 YAML、压缩/二进制 notebook 输出或加密文件可能需要人工处理。无渲染器时 DOCX 仍可编辑，但分页与字体需另行复核。
