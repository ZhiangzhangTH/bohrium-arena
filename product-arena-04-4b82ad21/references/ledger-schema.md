# 证据账本结构与对齐规则

## 1. 设计原则

账本使用稳定 ID 连接事实，不依赖文学化表述维持逻辑。每条信息只在一个原子证据记录中定义，其余节点通过 ID 引用，避免改写后证据失联。账本保存 Agent 的分析状态，不等于最终论文；候选、冲突和负面结果不得为提高“完成度”而删除。

根对象为 JSON，必含：

```json
{
  "schema_version": "eg-irw-ledger/v1",
  "case_id": "原始案例标识；普通项目使用用户给定标识",
  "sources": [],
  "evidence": [],
  "themes": [],
  "gaps": [],
  "contributions": [],
  "claims": [],
  "citation_audits": [],
  "uncertainties": [],
  "change_records": []
}
```

可增加 `task_constraints`、`search_log`、`notes` 等过程字段，不得改变以下既有字段含义。所有 ID 在其类别内唯一，建议使用 `SRC-...`、`E-...`、`T-...`、`G-...`、`C-...`、`CL-...` 前缀。

可选根字段 `task_mode` 取 `full_introduction`、`related_work_only`、`rewrite`、`contribution_check`、`citation_check`、`targeted_edit` 或 `custom`。省略时按 `full_introduction` 处理，不能借此绕过任何空白证据门禁。`full_introduction` 要求完整空白↔贡献闭环；仅相关工作、贡献核对、引文检查和局部改写不强制与当前任务无关的全局桥接，但所有已经提供的证据、链接和合同字段仍照常检查。`custom` 因范围未结构化而保留完整桥接，不能作为宽松模式使用。若改写范围实际上是完整引言，应使用 `full_introduction`，不得以 `rewrite` 规避闭环。无论采用何种模式，每个 `supported` 空白都必须通过 `depends_on_claim_ids` 指向最终比较论断。

## 2. `sources`：来源及阅读边界

每项字段：

| 字段 | 含义 |
|---|---|
| `source_id` | 稳定来源标识，不随引用编号变化 |
| `role` | `literature`、`current_paper`、`task_material` 或 `external_resource` |
| `title` | 已确认的题名；未知时为 `null`，不得猜测 |
| `authors` | 已确认作者字符串数组；未知为空数组 |
| `year` | 已确认年份字符串或整数；未知为 `null` |
| `venue` | 已确认期刊、会议或预印本平台；未知为 `null` |
| `doi` | 裸 DOI 或 DOI URL；未知为 `null` |
| `path_or_url` | 实际读取的本地路径或官方 URL |
| `metadata_status` | `verified`、`provided_unverified`、`not_checked`、`conflict`、`check_failed` |
| `reading_depth` | `full_text`、`partial_text`、`abstract_only`、`metadata_only`、`not_accessed` |
| `scope_note` | 实际读取章节、版本、无法访问部分和证据范围 |

`verified` 只表示当前注明的元数据已核对，不表示全文已读或论断已支持。`current_paper` 用于本文稿，`task_material` 用于事实底稿、实验记录、作者贡献说明等。经授权读取的官方文档可用 `external_resource`，但不能冒充同行评议论文。

## 3. `evidence`：最小可复核观察

每项必含：

- `evidence_id`；
- `source_id`：必须指向已有来源；
- `locator`：页码、章节、图表、段落、JSON 路径或稳定文本锚点；
- `observation`：忠实写明材料实际支持的方法、设置、结果或范围；
- `quote`：明确证据的短引句；结构化数据无法逐字引用时说明字段路径；
- `text_path`：可选，实际提取的 UTF-8 纯文本路径，相对于审计命令的 `--source-root`；提供后脚本会对 `quote` 做 NFKC 与空白归一化子串反查；
- `kind`：推荐 `bibliographic`、`background`、`method`、`scope`、`result`、`author_limitation`、`current_method`、`current_result`、`current_analysis`、`current_resource`、`current_limitation`；
- `stance`：`explicit`、`agent_inferred` 或 `conflicting`。

`agent_inferred` 必须在 `observation` 中体现推断边界，不能使用“作者指出”之类措辞。比较实验结果时，把数据集、指标、基线、单位及条件一并记录；单摘一个数值不构成可比较证据。`metadata_only` 或 `not_accessed` 来源只能建立 `bibliographic` 记录，不能建立方法、结果、局限或其他技术内容证据。

`text_path` 必须指向已经正确提取的文本，不得把 PDF 二进制按 UTF-8 强行解码，也不得为了通过反查而改写源文本。短引匹配只证明该字符串存在于指定文本，不证明页码定位、数值单位、否定范围或语义支持均正确；这些仍需结合 `locator` 和上下文复核。未提供可读文本时保留 `quote` 与 `locator`，并在审计范围中说明未执行机械反查。

## 4. `themes`：主题分类与横向比较

每项字段：

```json
{
  "theme_id": "T1",
  "name": "能够表达技术分歧或问题设定的主题名",
  "classification_basis": "分组依据及成员纳入理由",
  "source_ids": ["SRC-A", "SRC-B"],
  "dimensions": ["关键技术假设", "数据与评价条件"],
  "comparisons": [
    {
      "dimension": "关键技术假设",
      "evidence_ids": ["E-A1", "E-B1"],
      "synthesis": "基于所列证据的横向比较，而非两篇分别摘要"
    }
  ]
}
```

每个 `comparison` 应引用同一维度下至少两个来源的证据；若只有单来源，必须在 `synthesis` 中明确“无法形成跨研究比较”的原因。`agent_inferred` 可帮助形成假设，但不能伪装成原作者立场。主题成员应来自 `literature`；本文位置通过后续空白和贡献连接，不把本文伪装成已有研究。

若 `synthesis` 声称结论一致、重复或形成共识，应同时记录表面研究数与独立支持数；共享实验、数据集、样本或团队的工作只计一个独立支持。没有这些信息时，使用“所分析材料报告了相近结果”等有界表述，不使用“已重复验证”或“领域共识”。

## 5. `gaps`：研究空白及推导

每项字段：

| 字段 | 要求 |
|---|---|
| `gap_id`、`statement` | 稳定 ID 与有范围的研究空白表述 |
| `derivation_type` | `shared_limitation`、`uncovered_condition`、`conflicting_findings`、`unvalidated_assumption` |
| `status` | `supported`：证据前提满足；`candidate`：仍需检索/作者确认；`rejected`：被反证或不再采用 |
| `premise_evidence_ids` | 推出此前提所用的文献证据 |
| `depends_on_claim_ids` | 空白依赖的最终 `synthesis` 比较论断；所有 `supported` 空白必填，且该论断须覆盖空白的全部前提证据 |
| `derivation` | 逐步说明“已解决什么 → 边界/冲突是什么 → 为何仍未解决目标问题” |
| `scope` | 学科、任务、方法、数据和评价条件的适用范围 |
| `search_basis` | 使用的材料集、查询切面、滚雪球种子、日期、反证/null result 检索和停止原因，或禁止外检说明；不是完整性证明 |
| `challenge` | 从空白提炼出的、本文实际面对的研究挑战 |
| `response_contribution_ids` | 回应该空白的本文贡献 ID |
| `why_it_matters` | 与应用或科学问题的具体关系；如无依据则标为推断 |
| `counterevidence_or_limits` | 可能推翻或缩小空白的证据、未查范围及替代解释 |

补强规则：

1. `supported` 至少需要一条非推断文献前提；不得只由 `agent_inferred` 支撑。
2. `shared_limitation` 和 `conflicting_findings` 至少涉及两个独立文献来源。
3. `supported` 必须有完整推导、范围、材料/检索边界、研究挑战及回应贡献。
4. `uncovered_condition` 只能说明所分析来源的实验/方法范围未覆盖该条件，不能由“未检索到”升级为全领域不存在。
5. 只有单篇摘要或元数据时，必须保留 `candidate`。单篇系统综述只有在实际阅读所需全文、核实其综合证据并将 `reading_depth` 如实更新后，才可依据该综合证据重新评估。

## 6. `contributions`：贡献与本文证据

每项字段：

```json
{
  "contribution_id": "C1",
  "statement": "最终准备主张的、有范围贡献",
  "type": "method",
  "status": "supported",
  "work_status": "completed",
  "gap_ids": ["G1"],
  "method_evidence_ids": ["E-M1"],
  "result_evidence_ids": ["E-R1"],
  "strength_limit": "仅适用于所报告数据、指标和比较条件"
}
```

`type` 可取 `method`、`empirical`、`analysis`、`dataset`、`system`、`resource`、`other`；`status` 为 `supported` 或 `unsupported`。新记录应显式写出 `work_status: completed | planned`：`completed` 表示材料证明工作已经实施，`planned` 表示拟开展或尚未完成的工作。`planned` 的贡献句必须使用“拟”“计划”“预期”“propose”“plan”“expected”等前瞻性措辞，不能用完成时态伪装成既有成果；初步结果若确实存在，可单独保留其实际范围，但不能据此把后续计划写成已完成。旧账本缺少该字段时不会因兼容性而直接报错。

- `method`、`system`、`dataset`、`resource` 类型需要正文方法/实现/资源证据。
- `empirical`、`analysis` 类型需要结果或正式分析证据。
- 任何含性能、效果或优越性主张的贡献均需要 `current_result` 证据，不能只靠方法描述。
- 证据来源必须是 `current_paper` 或 `task_material`。引用他人论文不能证明本文完成了某项方法或实验。
- `gap_ids` 与各空白的 `response_contribution_ids` 必须互为镜像；只有单向链接视为断链。

## 7. `claims`：最终产物中的论断绑定

每项字段：

| 字段 | 含义 |
|---|---|
| `claim_id` | 稳定论断 ID |
| `artifact` | 最终产物相对路径 |
| `locator` | 章节、段落、句子或表格单元定位 |
| `text` | 最终论断原文或足以唯一识别的文本片段 |
| `origin` | `literature_fact`、`user_fact`、`synthesis`、`agent_inference`、`unresolved` |
| `evidence_ids` | 支撑该最终句子的证据，不仅是相关主题 |
| `citation_source_ids` | 此处实际展示的引用来源 |
| `support_status` | `direct`、`partial`、`conflicting`、`inferred`、`unsupported` |

直接事实必须有证据；`synthesis` 应连接全部被综合的来源。`partial`、`conflicting`、`agent_inference` 和 `unresolved` 需要相应降格、显式标注或人工确认，不能在正文中写成确定事实。`citation_source_ids` 必须能在该论断的证据来源中找到；仅主题相关但没有支撑该句的来源不得挂接。

## 8. 引用审计、不确定性与修改记录

`citation_audits` 每项包含：

```json
{
  "source_id": "SRC-A",
  "existence_status": "verified",
  "metadata_status": "verified",
  "checked_fields": ["title", "authors", "year", "venue", "doi"],
  "semantic_support_claim_ids": ["CL1"],
  "checked_via": "原始 PDF 与出版社记录的实际路径或 URL",
  "notes": "版本差异、摘要限制、冲突或检查失败"
}
```

`existence_status` 可取 `verified`、`unverified`、`not_checked`、`conflict`、`check_failed`；`metadata_status` 使用与 `sources` 相同的受控值。`checked_fields` 必须是数组，未检查任何字段时使用空数组，不能为满足格式而虚构检查记录。关键来源的撤稿/更正与版本状态可在 `notes` 或可选 `publication_status` 中记录；未实际检查时写 `not_checked`，不得从 DOI 注册推断“未撤稿”。直接引语核对和普通转述的语义支持也应分开记录。工具生成的 DOI 报告放在独立文件中；此处的语义检查必须回到实际原文。

`uncertainties` 每项至少含 `uncertainty_id`、`kind`、`description`、`affected_ids`、`needs_author`。`kind` 推荐 `missing_material`、`metadata_conflict`、`evidence_conflict`、`access_limited`、`unsupported_claim`、`format_unknown`、`external_check_unavailable`。

`change_records` 每项至少含 `artifact`、`locator`、`before`、`after`、`reason`、`evidence_ids`。新增内容可将 `before` 设为空字符串；纯粹格式调整也需说明，但不必虚构学术证据。

## 9. 审计报告的判定范围

`audit_ledger.py` 检查 ID 唯一性、引用完整性、任务模式、空白前提和来源数、贡献双向链接、计划/完成状态、效果贡献的结果证据、最终论断支持及输出合同字段。提供 `--artifact-root` 时，还会检查论断所声明的文件是否存在、是否越出输出目录，以及 `claims.text` 是否逐字（空白归一化后）出现在最终可编辑产物中。提供 `--source-root` 时，对声明了 `evidence.text_path` 的记录执行短引反查，并在 `source_quote_audit` 中分别报告声明数、实际读取检查数与通过数；未声明 `text_path` 的记录不会伪装成已核验。报告保存 ledger/result/case 的规范化 JSON SHA-256、实际读取源文本和论断稿件文本 SHA-256；修改任一相关文件后必须重跑，旧 PASS 不能覆盖新版本。运行中会先写入 `running`，输入错误写为 `error`，避免中断后遗留旧通过状态。它不能判断一段引文是否真正蕴含某句话，也不能发现所有夸大、遗漏或学科性错误。通过机械审计后，仍需人工或使用不同上下文进行语义复核；若采用独立子 Agent，应保存其论断表、来源指针、逐项结论和主 Agent 的冲突处置，不能只保存“PASS”。
