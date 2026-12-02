---
name: intro-related-work-writer
description: 基于事实底稿与真实文献原文，起草并核验论文引言和相关工作：研究背景、按问题/技术路线/评价方式分组的比较、由已引证据推导的研究空白、与本文方法/图表/结果对齐的贡献。逐论断绑定引用锚点，保留作者、年份、来源、DOI/URL等已核实元数据，交付可编辑DOCX、citation_anchors.csv和契约完整result.json。用户要求写引言、整理相关工作、补引用、核对贡献或审查研究空白时使用；不用于凭记忆写作、纯语言润色、参考文献格式转换或方法/实验章节。
---

# 证据型引言与相关工作写作

先保存诚实骨架，再做语义写作，最后独立核验。公开结构通过不等于科学内容正确；文献原文与 `case.json` 才是事实依据。

## 1. Workflow

遵守双遍顺序。`SKILL_DIR=/skills/weekly-skill`，输入 `/input`，中间文件 `/app/work`，最终产物 `/app/output`。预算上限为 **900 秒、64 次模型请求**；不要重新摄取已缓存材料，也不要为装饰性格式消耗预算。

1. **读取契约并启动第一遍。** 完整读取 `/input/case.json`、`/input/task.md` 和实际材料，运行：

   ```bash
   python "$SKILL_DIR/scripts/main.py" --input /input --output /app/output --work /app/work
   ```

   第一遍摄取 `.md/.txt/.json/.csv/.bib/.ris/.xml/.pdf`，写 `work/parse.json`、`work/related_work_candidates.json`，并尽早保存 `result.json` 骨架。骨架固定 `case_status=status=incomplete`；所有原始 `output_contract` 键已镜像到根目录。未填值是显式 `missing_information` 对象，不是特殊字符串。`parse.status` 仅描述材料解析：`ok/partial/failed`，与案例状态分离。

2. **通读并建立证据台账。** 阅读 `parse.json` 中全文、SHA-256 和来源定位；候选分组只是字段重排。区分本文事实底稿与他人文献。每个科学论断保存 `source_id` 与原文短引；PDF 用页码，文本用行号。找不到原文不得凭摘要标题扩写。

3. **写研究背景。** 按“领域脉络→具体任务/约束→为何此时需要解决”组织。背景中的他人结论逐句引用；重要性、趋势或时效性没有证据时删除或明确写成作者判断，不使用空泛热点陈述。

4. **按路线比较相关工作。** 选择最能解释问题的维度：问题设定、方法路线、数据与评价，可组合但不按年份堆叠。每组先准确转述各工作的结论、适用条件与局限，再写同维度的共同点、差异和取舍。不要把作者未报告的局限伪装成原文结论；可标为作者判断。

5. **由证据推出研究空白。** 每条空白至少对应一个 `derivation`：`from_ref`、原文支持的 `cited_limitation`、`gap_point`、`evidence`。合法基础为共同限制、未覆盖场景或相互冲突结论。再写 `how_this_work_fills`，与本文方法/实验一一对应。材料只能支持作者设想时，放入 `author_judgment`，不得声称已证实研究空白。

6. **对齐贡献并处理元数据。** 每条贡献含 `claim`、`method_evidence`、`figure_evidence` 或 `result_evidence`、`scope` 与原文 `evidence`。没有本文图表/结果支撑的性能贡献不写。被引文献须有真实的 title/authors/year/venue；DOI 可选但不得猜。输入缺元数据时可检索权威原始来源，并把完整记录与 `metadata_verification=externally_verified`、真实 `metadata_sources` 写入 `work/literature_overrides.json`；无法核实就保留缺口。

7. **写中间文件并第二遍合成。** `work/answers.json` 逐项逐字覆盖 `questions`；`work/contract_values.json` 按原始键填写，结构见 `references/usage.md`；可选 `work/draft_spec.json` 控制文稿。运行：

   ```bash
   python "$SKILL_DIR/scripts/main.py" --input /input --output /app/output --work /app/work --reuse
   ```

   输出 `intro_draft.docx`、`citation_anchors.csv`、`delivery_report.json`、`quality.json` 和最终 `result.json`。有渲染器时生成真实 PDF；无渲染器只标 unavailable。第二遍仍有必填缺失时 `case_status=status=blocked`；证据或语义校验失败为 `incomplete`；全部公开检查通过且 DOCX/CSV 可写才为 `complete`；顶层异常写诚实 `failed` 并非零退出。

8. **读回复核。** 打开 `result.json`、CSV 和 DOCX，逐项处理 `missing_information`、`validation_errors`、`uncertainty`。保持根字段与 `contract_fields` 一致；不得为追求 complete 删除契约键、编造占位事实或隐藏人工确认项。

## Validation

第二遍自动检查，Agent 还必须逐条阅读原文复核：

- 四个部分与引用锚点均非空，`questions` 和每个 `output_contract` 键均有直接回答，且根镜像无保留字覆盖。
- 每条 verified 锚点都有已知 `ref_id`、确切原文短引和可定位来源；unverified 不得作为完成事实交付。
- 被引记录的作者、年份、题名、来源完整，外部元数据有真实核验 URL；DOI/URL 不由题名推测。
- 每组相关工作含多件工作的同维度比较、适用条件与局限，而非逐篇摘要或时间线。
- 每条空白有 `from_ref`、被引局限/冲突、推导和本文填补关系；作者判断明确分栏。
- 每条贡献回指本文方法及实际图表/结果，范围不超出材料；无证据的“首次、显著、最优”删除。
- DOCX 可编辑、CSV 可逐条追溯；预览只能来自真实渲染，unavailable 不伪装为成功。

## Failure modes

| 症状 | 立即动作 |
|---|---|
| 文献库为空或全部解析失败 | 保留 `parse.status=failed` 与错误；只依据本文底稿保存 incomplete 骨架，不生成虚构相关工作。 |
| 某文献只有引文或摘要，缺论断原文 | 锚点标 unverified 并列为 incomplete；检索原文或请作者提供，不能凭记忆补写。 |
| 作者/年份/venue/DOI 不明 | 只保留已知字段；用权威来源核验后写 overrides，否则加入 `missing_information` 并 blocked。 |
| 空白只是“研究较少/值得关注” | 删除该断言；回到已引工作的共同限制、未覆盖场景或冲突证据重建推导。 |
| 贡献找不到方法、图表或结果 | 删除或收窄贡献，标缺失并请求人工确认；不得生成实验数字。 |
| 原始契约字段无法映射 | 在 `contract_values.json` 用原键显式填写；仍缺则保留 missing 对象并 blocked。 |
| DOCX 渲染器缺失或超时 | 保留可编辑 DOCX，记录 preview unavailable；不要创建假 PDF/PNG。 |
| 超时或预算将尽 | 复用第一遍缓存和已保存产物，优先补齐必填与证据错误，不重新开始或声称 complete。 |
| 顶层异常、损坏 JSON、缺 case.json | 写 `case_status=status=failed`、`parse.status=failed` 的 `result.json`，记录真实异常并非零退出。 |

## 依赖、接口与边界

Python ≥3.10；硬依赖 `python-docx`，PDF 文本提取可选 `pymupdf`。安装：`python -m pip install -r "$SKILL_DIR/requirements.txt"`。无需网络即可处理已给材料；网络只用于额外元数据/原文核验。LibreOffice 用于真实 PDF 预览，平台 office-renderer 可作权威预览。

最小接口示例仅为 **SYNTHETIC 示例**，不是正式答案：输入目录含 `case.json`、`task.md`、本文事实笔记和文献库，执行上述两条命令；第一遍应得 `case_status=incomplete`，第二遍状态由真实覆盖与校验决定。模板见 `assets/`，详细字段见 `references/usage.md`。

提交资源最多 50 个 UTF-8 文本文件，单文件 ≤500KB、总量 ≤2MB，无软链接；Skill 内不得包含 `.log`、`.pyc`、`__pycache__`、二进制、测试夹具、`results/` 或 `outputs/`。不提交、不推送由本说明之外的操作决定；本 Skill 运行本身不执行 Git 或网络提交。
