---
name: method-experiment-writer
description: 从真实配置、代码、运行日志、数据说明、结果文本和论文底稿提取可复现的方法与实验章节。逐步记录输入/操作/输出/判断条件，核验环境版本、随机种子、参数及单位、数据集版本与划分、基线版本与预算、指标、实验数值、重复次数、统计方法和具体失效限制；所有数值逐条回源，参数表与正文对齐，缺口转为显式人工确认。输出可编辑method_experiments.docx、parameter_table.csv、evidence_table.json及契约完整result.json。用户要求写方法、整理实验设置、提取超参数、补复现细节、核对基线/指标/统计或写实验章节时使用；不用于无材料补数值或仅做语言润色。
---

# 可复现的方法与实验章节写作

核心不是把模板填满，而是把散落材料变成可执行、可回源、可复核的章节。脚本只抽取显式值，不做科学推断；Agent 负责结合上下文选择与组织，作者负责确认材料没有回答的缺口。

## 1. Workflow

严格执行双遍流程。安装目录 `SKILL_DIR=/skills/weekly-skill`，输入 `/input`，中间文件 `/app/work`，最终产物 `/app/output`。总预算 **900 秒、64 次模型请求**；先保存产物，再增量补全，避免重复读取大日志和无依据润色。

1. **读取任务并运行第一遍。** 完整读取 `/input/case.json`、`/input/task.md` 和实际文件，执行：

   ```bash
   python "$SKILL_DIR/scripts/main.py" --input /input --output /app/output --work /app/work
   ```

   支持配置（JSON/YAML/TOML/INI/CSV/XML）、常见代码与命令脚本、运行文本、notebook、PDF 和数据/结果说明。产物包括 `work/parse.json`、`work/repro_candidates.json` 和提前保存的 `result.json` 骨架。骨架固定 `case_status=status=incomplete`；全部原始 `output_contract` 键镜像到结果根目录，未填值使用 `missing_information` 对象。`parse.status=ok/partial/failed` 只表示材料解析，不与案例完成状态混用。

2. **按实验作用域读候选，不直接拼接。** `repro_candidates.json` 含显式 scalar leaves、赋值、命令行 flag、source_id、定位与上下文。区分训练、验证、测试和不同运行；配置默认值不等于本次运行实际值，代码声明不等于已执行，计划命令不等于已完成实验。优先采用能证明实际运行的记录，并保留其原始作用域；不得自行决定优先级而不说明。

3. **还原方法步骤。** 每一步写 `input`、`operation`、`output`，有分支时写 `decision`，可附实际 `command`。覆盖预处理、模型/算法关键模块、训练、验证与测试，保持执行顺序。公式、变量和伪代码只能来自底稿/代码；每步附原文 evidence，不把多步压缩成一句不可执行概述。

4. **提取环境与参数。** 环境逐项记录名称、版本/取值、作用域；覆盖硬件、OS、Python、框架、CUDA/驱动和关键依赖中材料实际给出的部分。参数表逐项含 `name/value/unit/scope/evidence`。配置、代码、日志不一致时保留各值并解决冲突，不能平均、择优或填常见默认值。正文提到某参数时必须使用同一值。

5. **写数据、基线、指标与结果。** 数据集含名称、版本、预处理及 split 的规模/比例、随机方式和用途。基线含版本、对照条件和预算，不能仅列名称。指标含定义、方向和评测集。实验结果逐条记录 experiment/method/metric/value/unit/split/evidence；只转录实际结果，不根据曲线、标签或领域常识补数。

6. **写重复、统计、限制与复现清单。** 重复记录 count、seeds、aggregation；统计记录 method 和 reporting（检验、区间/离散性、多重比较等实际信息）。限制必须写触发条件、后果和适用范围，例如在哪类输入、资源或分布下失效，不写“仍有提升空间”。复现清单含代码版本、数据获取方式和可执行命令；缺失项显式追问，不把“未报告”改写成具体设置。

7. **写中间文件并第二遍合成。** `work/answers.json` 逐字覆盖所有 `questions`；`work/contract_values.json` 使用原契约键及 `references/usage.md` 的规范结构；可选 `work/draft_spec.json` 控制叙述；`work/resolutions.json` 对 `potential_conflicts` 给出 resolved/not_a_conflict、选择理由和必要人工确认。随后运行：

   ```bash
   python "$SKILL_DIR/scripts/main.py" --input /input --output /app/output --work /app/work --reuse
   ```

   输出 `method_experiments.docx`、`parameter_table.csv`、`evidence_table.json`、审计文件和最终 `result.json`。第二遍必填缺失为 `blocked`，数值/一致性校验错误为 `incomplete`，全部公开检查通过且 DOCX/CSV 可写才为 `complete`；顶层异常写 `failed` 并非零退出。

8. **读回并关闭缺口。** 检查根镜像、`missing_information`、`validation_errors`、冲突、参数 CSV 与 DOCX。所有正文数字和结构化数字都须出现在对应证据短引中；不要用“约”“通常”掩盖不一致。渲染不可用时保留可编辑 DOCX 和真实 unavailable 状态。

## Validation

- 所有 `output_contract` 键都保留在根目录与 `contract_fields`，所有问题有逐项回答；骨架与案例状态符合状态机。
- 每个步骤、环境项、参数、数据划分、基线、指标、结果、重复/统计与限制都有 source_id 和可在原材料命中的 quote。
- 每个数值 token 都能在对应 evidence 中找到；没有默认学习率、猜测种子、补造划分、重复次数或统计显著性。
- 参数表的 name/value/unit/scope 与正文一致；训练、验证、测试以及不同运行的条件不串台。
- 数据集版本、基线版本与对照预算、指标定义/方向、重复与聚合足以支持可复查比较。
- 同域冲突均有分辨理由或人工确认；限制具有具体触发条件、后果与范围，复现命令不冒称已执行。
- DOCX/CSV/证据表可编辑可读；真实预览缺失只记 unavailable，公开检查通过不替代科学复核。

## Failure modes

| 症状 | 立即动作 |
|---|---|
| 没有任何可解析材料 | 保留 `parse.status=failed` 和 incomplete 骨架；第二遍缺必填则 blocked，不凭经验写章节。 |
| 配置损坏、YAML 解码器缺失或部分文件不可读 | 保留可读原文、警告和 `parse.status=partial`；只使用已解析值并列出受影响范围。 |
| 配置、代码和日志数值不同 | 保留作用域与全部候选；在 resolutions 中选择有执行证据的值或请求人工确认，不自行合并。 |
| 种子、重复次数、划分或统计未报告 | 写显式 `missing_information`，第二遍为 blocked；不得写 0、1、42 或“无显著差异”。 |
| 只有默认参数，没有实际运行证据 | 明确标为配置默认并保留 scope；若契约要求实际运行值，列缺口请作者确认。 |
| 正文与参数表不一致 | 以同一证据记录重写两者；无法判断哪个正确时 blocked，而不是选择更顺眼的数字。 |
| 基线只有名称或结果没有 split/指标上下文 | 保留已知内容并补 source-backed 版本、预算、指标和 split；否则显式缺失。 |
| 限制是泛化套话 | 回到材料找触发条件和失效后果；证据不足时标作者确认项，不编造失效场景。 |
| 渲染器缺失或超时 | 继续交付 DOCX/CSV/JSON，记录 preview unavailable，不生成假预览。 |
| 预算将尽或顶层异常 | 复用缓存和已有产物；异常写诚实 failed result、真实错误和非零退出，不声称完成。 |

## 依赖、接口与边界

Python ≥3.11；依赖 `python-docx` 与 `PyYAML`，PDF 提取可选 `pymupdf`。安装：`python -m pip install -r "$SKILL_DIR/requirements.txt"`。LibreOffice 可提供真实 PDF 预览，平台 office-renderer 可作权威预览。无需联网处理已给材料。

最小接口示例是 **SYNTHETIC 示例**：目录含 `case.json`、`task.md`、一个配置、代码片段和运行文本，依次执行上述两条命令。第一遍应得 `case_status=incomplete`；第二遍状态取决于实际覆盖、冲突与证据校验，示例不构成正式案例答案。

提交资源最多 50 个 UTF-8 文本文件，单文件 ≤500KB、总量 ≤2MB，无软链接；Skill 内不得包含 `.log`、`.pyc`、`__pycache__`、二进制、测试夹具、`results/` 或 `outputs/`。运行期可以读取日志并生成二进制 DOCX/PDF，这些不属于 Skill 资源。
