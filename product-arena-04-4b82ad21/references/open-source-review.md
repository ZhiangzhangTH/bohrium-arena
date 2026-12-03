# 开源 Agent Skills 机制比较与本项目取舍

## 1. 调研范围

2026-12-01 至 2026-12-02 检索并阅读了以下采用 `SKILL.md` 的开源项目或其官方公开页面。调研目标是提取可执行机制，而非拼接提示词。由于本机 Git 克隆受到 Schannel 凭据错误影响，本次改用公开网页、原始文本、GitHub API 与 codeload 快照；仅对 `daaixx114514/buct-research-skills` 做了指定提交与当前快照的文件级比对，其余项目未核实提交级 Git 历史。许可证字段按实际读取页面或快照记录。

| 项目 | 可借鉴机制 | 不直接采用的部分 | 许可证与本项目使用边界 |
|---|---|---|---|
| `jin-s13/ai-research-writing-skill` | 将写作视为论断—证据工程；草稿前设定故事和贡献门禁；将存在/元数据、BibTeX 结构和论断支持分开；质量门禁与真实构建记录。 [Jin 2026](https://github.com/jin-s13/ai-research-writing-skill) [citation workflow](https://raw.githubusercontent.com/jin-s13/ai-research-writing-skill/main/references/citation-workflow.md) | 完整代码仓库到 LaTeX 全论文、图表、投稿包的流程超出本题；专用锁文件和 venue 工具链会增加固定案例运行成本。 | 页面声明 MIT；仅借鉴设计思想，未复制代码或文档段落。 [Jin 2026](https://github.com/jin-s13/ai-research-writing-skill) |
| `SNL-UCSB/literature-survey-skill` | Intent → Triage → Deepen → Synthesize；按任务分配阅读深度；不变量矩阵迫使不同论文在共同维度比较；保留依赖图谱和本地过程状态。 [SNL 2026](https://github.com/SNL-UCSB/literature-survey-skill) [SKILL.md](https://raw.githubusercontent.com/SNL-UCSB/literature-survey-skill/main/SKILL.md) | 依赖 NotebookLM MCP，不符合独立、可移植的最小 Skill；其“缺失组合/没有论文处理 Z”仍需要更强证据门禁，否则可能把当前语料边界误写成领域空白。 | 页面声明 MIT；未嵌入其模板、提示或第三方服务配置。 [SNL 2026](https://github.com/SNL-UCSB/literature-survey-skill) |
| `K-Dense-AI/scientific-agent-skills` 的 `literature-review` | 明确系统综述与叙述综述规范；记录查询、筛选、阅读和证据限制；提供真实 DOI 注册/元数据脚本，并明确其不等于语义支持。 [K-Dense 2026](https://github.com/k-dense-ai/scientific-agent-skills/blob/main/skills/literature-review/SKILL.md) [verify_citations.py](https://raw.githubusercontent.com/K-Dense-AI/scientific-agent-skills/main/skills/literature-review/scripts/verify_citations.py) | PRISMA、多数据库完整检索、文档渲染和可选付费服务对固定 900 秒写作案例过重；本题允许封闭材料，不能默认要求外检。 | 文件声明 MIT；本项目脚本独立编写，未复制源码。 [K-Dense 2026](https://github.com/k-dense-ai/scientific-agent-skills/blob/main/skills/literature-review/SKILL.md) |
| `SkillMedev/academic-researcher` 的 `literature-review` | 把综述定位为论证而非注释书目；主题由比较命题表达；明确共识、冲突、证据质量及空白与本文问题的对齐。 [SkillMedev](https://github.com/SkillMedev/academic-researcher/blob/main/skills/literature-review/SKILL.md) | 未提供本题所需的机器可检查账本和贡献双向链接；“所有工作均未回答”的表述还需与代表性综述的非完备性协调。 | 本次读取材料未确认许可证，因此不复制该项目的受保护表达或代码，仅记录一般方法观察。 [SkillMedev](https://github.com/SkillMedev/academic-researcher/blob/main/skills/literature-review/SKILL.md) |
| `kinqsradio/academic-research-skills` | 提供者中立；保留来源 ID、页/节定位和缺失证据；区分注册文献与已获全文；将检索、写作、审阅分为可复用过程。 [kinqsradio 2026](https://github.com/kinqsradio/academic-research-skills) | 项目级目录约定和通用全流程超出固定引言/相关工作运行合同。 | 页面声明 MIT；未复制其项目脚手架或模板。 [kinqsradio 2026](https://github.com/kinqsradio/academic-research-skills) |

## 2. 本轮 GitHub 补充调研与赛题映射

本轮新增八个原始 `SKILL.md` 进行全文阅读。只吸收能够增强本题四个评价维度的机制，不复制其提示词、代码或项目脚手架。

| 项目 | 确认的机制及本题借鉴 | 不直接采用的部分与许可边界 |
|---|---|---|
| `Aclexoe/research-literature-analysis` | 用“问题→方法→暴露约束→后续设计”的因果链替代纯年份排列；区分真实问题与“没人把 A 用于 B”的伪空白；共识检查关注团队与数据独立性。 [原始 SKILL.md](https://raw.githubusercontent.com/Aclexoe/research-literature-analysis/main/SKILL.md) | 不把固定学科分类、实验清单或“两篇独立团队即共识”当成跨领域充分规则。页面声明 MIT；未复制文本或代码。 [项目页](https://github.com/Aclexoe/research-literature-analysis) |
| `Gonzolt/claude-skills` 收集的 `lit-review` | 对“一致/重复”分别记录表面研究数与独立支持数；对 headline finding 查找 null result 和失败重复；在全新上下文中以论断表、核验问题和来源指针独立复核。 [原始 SKILL.md](https://raw.githubusercontent.com/Gonzolt/claude-skills/main/collected/pedrohcgs__claude-code-my-workflow/lit-review/SKILL.md) | 不采用少量论文即跳过复核的默认豁免，也不附加其私有目录和专用 Agent 依赖。收集仓库与原上游许可未在本次确认，只记录一般方法思想，不复制表达。 [收集仓库](https://github.com/Gonzolt/claude-skills) |
| `phamquiluan/dotfiles` 的 `search-related-works` | 查询覆盖问题、方法、基线/数据集和应用切面；从核心论文前向/后向滚雪球；结果大多为重复项时停止；引用量只作相对信号，避免淹没近期工作。 [原始 SKILL.md](https://raw.githubusercontent.com/phamquiluan/dotfiles/master/skills/search-related-works/SKILL.md) | 不引入其 OpenAlex Key 保存方式、arXiv 下载器或系统配置；未确认该路径许可，不复制其实现。 [项目页](https://github.com/phamquiluan/dotfiles) |
| `Gonglitian/agent-skills` 的 `paper-related` | 引文图、语义相似和共同引文是互补覆盖视角；语义检索可补充尚未互相引用的同期工作，不能仅依引用关系判断覆盖。 [原始 SKILL.md](https://raw.githubusercontent.com/Gonglitian/agent-skills/main/skills/paper-related/SKILL.md) | 不采用自动 OmniBox 摄入、专用 Semantic Scholar Key 或固定图谱输出；“共同被引”不自动等于科学共识。页面声明 MIT；未复制代码。 [项目页](https://github.com/Gonglitian/agent-skills) |
| `wasabihu/claimcite` | 将标识符/题名年份、撤稿、悬空引用、直接引语和页面不可访问分别报告；普通转述不能被直接引语匹配工具自动判为支持或不支持。 [原始 SKILL.md](https://raw.githubusercontent.com/wasabihu/claimcite/main/skills/claimcite/SKILL.md) | 不 vendoring 其 CLI/MCP，也不把“找不到”升级为“不存在”。本项目 DOI 工具继续只查注册与元数据，并在 scope 中明确不检查撤稿和论断支持。页面声明 MIT。 [项目页](https://github.com/wasabihu/claimcite) |
| `Phorbol/research-story-harness` 的 `manuscript-editor` | 正式正文围绕科学对象、方法和结果；账本 ID、本地路径与审阅状态留在工作记录；修改按 issue、resolution test 和 diff 验收；限定语应指出具体条件，而非重复防御性声明。 [原始 SKILL.md](https://raw.githubusercontent.com/Phorbol/research-story-harness/main/skills/manuscript-editor/SKILL.md) | 不引入完整绘图、汇报和多 Skill Harness。原创代码与文档页面声明 Apache-2.0，第三方材料另有许可；本项目未复制其文件。 [项目页](https://github.com/Phorbol/research-story-harness) |
| `daaixx114514/buct-research-skills` 的 `evidence-led-introduction` | 将贡献区分为 `completed/planned`，让空白依赖最终比较论断，并把短引与声明的提取文本做机械反查。本项目据此补充 `work_status`、`depends_on_claim_ids` 和 `text_path` 审计，但采用现有的完整证据图与合同门禁重新实现。 [项目页](https://github.com/daaixx114514/buct-research-skills) | 不采用其固定段式、独立输出合同或简单字符串质量阈值；不复制源码。下载快照中未确认许可证，因此仅吸收一般机制思想并保留归属。 |
| `gelandema/writing-08-introduction-v6` | 按完整引言、仅相关工作、改写和贡献核对区分任务范围；在重型映射前保存完整草稿；只修复可操作错误。本项目将其转化为显式 `task_mode`、完整但 `partial` 的早期检查点及严格模式的退出码解释。 [项目页](https://github.com/gelandema/writing-08-introduction-v6) | 不直接采用其自测结论、固定模板或较轻的证据要求；不复制文本和代码。下载快照中未确认许可证，因此仅借鉴流程思想。 |

这些来源直接对应本题：**立得住**依靠独立支持、反证和来源状态；**分得清**依靠机制比较与有证据的演进；**说得实**依靠 null result、版本/撤稿及具体边界；**对得上**依靠独立论断核验、最小补丁和最终正文清理。

## 3. 现有机制尚未稳定解决的问题

1. **阅读深度与论断强度容易脱节**：即使要求记录全文/摘要，也较少在空白与贡献门禁中强制使用。
2. **比较矩阵不必然形成比较论证**：表格可能填满，但最终相关工作仍退化为逐篇摘要；需要把比较记录绑定到最终论断。
3. **“未发现”与“研究空白”容易混淆**：主题矩阵、WYSIATI 检查和缺失象限能够生成候选，但不能单独证明领域空白。
4. **空白与本文贡献常只有修辞联系**：即使两者语义相近，也未必各有正文方法、图表和结果证据。
5. **引用真实性常被误当作引用有效性**：DOI 脚本只能处理注册和元数据，句级支持仍需原文语义检查。
6. **质量门禁容易成为自评分**：如果只生成“通过”陈述而没有可执行检查、稳定 ID 与错误输出，独立复核仍然困难。

这些问题是基于上述已读实现的比较结论，不表示所有科研写作工具均缺乏相应能力。

## 4. 本项目的新增机制组合

本项目不主张发明主题综述或引用管理，而是针对本题新增以下紧耦合机制：

- **原子证据图**：来源、证据、主题、空白、贡献和最终论断通过稳定 ID 连接，减少写作轮次中的证据漂移。
- **空白支持门禁**：区分四类推导；共同限制和结论冲突要求至少两个文献来源；推断不得成为 `supported` 空白的唯一前提；材料/检索边界为必填项。
- **双向贡献映射**：完整引言的空白与贡献必须互相指向，方法证据必须来自本文材料，效果型措辞必须连接实际结果；`completed/planned` 防止计划与成果混写。
- **最终论断绑定**：比较和综合不止停留在中间表，而要与最终句子和实际引用来源绑定；所有 `supported` 空白必须依赖覆盖其全部前提的最终比较论断。
- **声明文本短引反查**：对给出 `text_path` 的证据执行 NFKC/空白归一化子串检查，保存实际读取文本指纹；不把字面匹配冒充语义支持。
- **任务范围与完整草稿检查点**：按实际任务控制全局桥接范围，同时对所有已提供证据保持严格检查；主线证据齐备后先保存结构完整但状态为 `partial` 的可编辑草稿。
- **分离的机械与语义审计**：脚本负责确定性的断链和合同检查；Agent 回到原文负责语义支持，二者均留下真实记录。
- **封闭材料可运行**：联网是显式可选项；无网络、无 DOI、空文献库或摘要-only 时交付标有边界的部分结果，而非补造证据。

## 5. 独立实现与维护说明

`SKILL.md`、参考协议和三个 Python 脚本均针对本赛题重新设计，采用 Python 标准库，不 vendoring 上述项目文件。引用源仅用于方法调研和归属说明，不构成其作者对本项目的背书。后续修改应保持三点：提交目录不包含正式案例或答案；任何自动检查不得宣称代替语义复核；新增第三方资源时先核验许可证及运行必要性。
