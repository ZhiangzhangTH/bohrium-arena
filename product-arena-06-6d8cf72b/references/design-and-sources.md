# 方法与来源边界

调研日期：2026-12-02。本文件记录设计依据，不表示本技能已经复现下列项目的完整能力或跑分。

## 直接复用的公开机制

- [Docling (MIT)](https://github.com/docling-project/docling)：空间关系驱动的阅读顺序、结构化转换与失败保留思想。
- [MinerU (Apache-2.0 加附加条件)](https://github.com/opendatalab/MinerU)：页/块定位、按页续读、结构化错误与重试边界。
- [GROBID (Apache-2.0)](https://github.com/grobidOrg/grobid)：科研论文章节/参考文献/坐标模型。
- [olmOCR (Apache-2.0)](https://github.com/allenai/olmocr)：OCR 页级重试与语义回归思想。

本包只实现轻量功能，未捆绑上述项目的模型、权重或代码；上游许可证细节使用前需重新核对。

## 本技能自主新增的核心机制

1. **契约优先 + 两遍式**：第一遍解析并写全键 `incomplete` 骨架，第二遍按 case_id + PDF SHA-256 复用解析、合并 Agent 笔记、审计；`parse.status` 与 `case_status` 分离，必填缺口用显式对象披露。
2. **章节一一对应**：以解析出的 `(section_id,path,order)` 为骨架，机器检查每个原章节恰好一条笔记且顺序一致；Agent 按原有章节提炼目的/方法/结果/结论并保留承接关系，不套通用摘要模板。
3. **统一论文卡片字段**：`research_question / data / method / conditions / main_findings / limitations` 六字段 + 每字段证据；Agent 未填与原文未报告分开表达。
4. **知识点归一条目**：`term + type + aliases + statement + evidence`，术语/缩写/同义归一，每条强制锚点，避免重复矛盾。
5. **来源回链与严格 quote 校验**：证据只保留原字符，最多归一空白；声明的 source_id 是约束，不能跨块替换。命中才回填 `page/bbox/kind` 并标 verified，失败进入缺失对象。
6. **可编辑交付**：同一份笔记同时产出可编辑 DOCX、可检索 Markdown 与机器可读 `paper_card.json`；有 LibreOffice 时产出真实 PDF/PNG 预览，没有时明示 unavailable。

## 已知限制

- OCR 依赖 rapidocr-onnxruntime/onnxruntime，本地未安装引擎时扫描页只能标记未恢复。
- 三栏以上、文字绕排、旋转页、无框无题注表格、纯图片表格与复杂矢量图仍可能退化。
- 标题/作者/章节启发式识别不等同于人工元数据校对；结构合法、文件可打开、公开检查通过都不证明所有科学语义正确。
