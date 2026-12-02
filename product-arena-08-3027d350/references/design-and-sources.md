# 开源机制调研与自主设计边界

调研日期：2026-12-02。本文件记录设计依据，不表示本技能已经复现各项目的完整能力或跑分。本实现未直接复制下列项目的提示词或源码；复用的是公开库能力与工作流程思想，实际解析、契约组装、交付审计和证据型演示脚本在本工作副本中独立实现。

## 直接相关项目

### Docling（MIT）

- 仓库：[docling-project/docling](https://github.com/docling-project/docling)；[许可证](https://github.com/docling-project/docling/blob/086c8d105af27e471357b5c70723a28edbe81f59/LICENSE)。
- 代码依据：[阅读顺序](https://github.com/docling-project/docling/blob/086c8d105af27e471357b5c70723a28edbe81f59/docling/models/stages/reading_order/readingorder_model.py)、[规则排序](https://github.com/docling-project/docling/blob/086c8d105af27e471357b5c70723a28edbe81f59/docling/models/postprocessing/reading_order_rb.py)、[测试](https://github.com/docling-project/docling/blob/086c8d105af27e471357b5c70723a28edbe81f59/tests/test_reading_order.py)。
- 借鉴原因：空间关系驱动的阅读顺序、结构化转换状态和失败时保留原文，直接对应多栏论文串栏与局部失败问题。
- 本项目新增：不依赖 Docling 模型的轻量行级解析；把平台原 `output_contract` 提升到顶层并做文件覆盖审计；将证据接入原生 PPT 备注。

### MinerU（Apache-2.0 加附加条件）

- 仓库：[opendatalab/MinerU](https://github.com/opendatalab/MinerU)；[Skill](https://github.com/opendatalab/MinerU/blob/a42ef86cf9a92406685607ace87eb953891b1d16/skills/mineru/SKILL.md)；[许可证及附加条件](https://github.com/opendatalab/MinerU/blob/a42ef86cf9a92406685607ace87eb953891b1d16/LICENSE.md)。
- 借鉴原因：页/块定位器、按页续读、结构化错误和失败重试边界适合 Agent 阅读长文。
- 注意：其许可证不是可以省略附加义务说明的“纯 Apache-2.0”。本项目未捆绑其模型、权重或代码。

### Anthropic PPTX Skill（Apache-2.0）

- 仓库：[anthropics/skills](https://github.com/anthropics/skills)；[PPTX Skill](https://github.com/anthropics/skills/blob/main/skills/pptx/SKILL.md)；[子目录许可证](https://github.com/anthropics/skills/blob/main/skills/pptx/LICENSE.txt)。
- 代码依据：[备注读取](https://github.com/anthropics/skills/blob/main/skills/pptx/scripts/slide_text.py)、[真实缩略图流程](https://github.com/anthropics/skills/blob/main/skills/pptx/scripts/thumbnail.py)、[OOXML 验证](https://github.com/anthropics/skills/blob/main/skills/pptx/scripts/office/validate.py)。
- 借鉴原因：原生可编辑对象、notesSlide 和最终 PPTX 经 Office 渲染后再检查，解决“生成了文件但无法使用”的问题。
- 本项目新增：每条幻灯片论断与论文 `source_id/page/bbox/quote` 的机器可读映射，以及契约覆盖门禁。

### PPTAgent（MIT）

- 仓库：[icip-cas/PPTAgent](https://github.com/icip-cas/PPTAgent)；[Skill](https://github.com/icip-cas/PPTAgent/blob/main/skills/pptagent/SKILL.md)；[许可证](https://github.com/icip-cas/PPTAgent/blob/main/skills/pptagent/LICENSE)。
- 代码依据：[工作流状态与最终渲染](https://github.com/icip-cas/PPTAgent/blob/main/skills/pptagent/scripts/pptagent_runtime/core.py)、[测试](https://github.com/icip-cas/PPTAgent/blob/main/skills/pptagent/tests/test_workflow.py)。
- 借鉴原因：区分“文件已生成”和“检查已完成”，文件变化后旧预览失效，避免过期证据。
- 本项目新增：面向固定案例契约的交付报告、页级论文证据和逐页讲稿。

## 辅助参考项目

- [celestial-micha/paper2ppt](https://github.com/celestial-micha/paper2ppt)（[MIT](https://github.com/celestial-micha/paper2ppt/blob/main/LICENSE)）：参考 SlideSpec、checkpoint 和有限修复循环。其主路径的独立 Markdown 讲稿不等同于原生备注，本项目自行实现 notesSlide。
- [Chen-Po/research-slides-skill](https://github.com/Chen-Po/research-slides-skill)（[MIT](https://github.com/Chen-Po/research-slides-skill/blob/main/LICENSE)）：参考学术叙事、最终 PPTX 渲染和密度检查。本项目没有把“来源写进备注”当作自动核验，另行检查 quote 与来源。
- [GROBID](https://github.com/grobidOrg/grobid)（[Apache-2.0](https://github.com/grobidOrg/grobid/blob/9777fcc29454d38f258d6bff957c3bd80c720504/LICENSE)）：参考科研论文的章节、参考文献与 TEI 坐标模型；本项目没有捆绑 Java/GROBID 服务。
- [olmOCR](https://github.com/allenai/olmocr)（[Apache-2.0](https://github.com/allenai/olmocr/blob/f7cfe4c22098b154c76b6ec950d1c0a464eecf8d/LICENSE)）：参考 OCR 页级重试和语义回归思想；本项目不声称具有其 VLM OCR 能力。

## 自主新增的核心机制

1. **契约优先交付**：初始化时保留全部 `output_contract` 键；最终同时输出顶层字段、完整结构文档、质量/验证/交付报告，而不是只返回摘要。
2. **可恢复两阶段工作流**：第一阶段解析并发现缺口；Agent 填写任务专用字段、答案和可选 SlidePlan；第二阶段按 PDF 哈希安全复用解析，避免重复耗时。
3. **交付覆盖审计**：把缺字段、漏答、缺 PPTX/备注/证据/预览分别列为可执行检查，局部失败不抹掉其他结果。
4. **证据型演示**：论断、来源短引、物理页和 bbox 形成稳定映射；PPTX 重开检查 notesSlide 与页面关联，最终文件实际导出 PDF/PNG。
5. **真实回归**：本地合成夹具覆盖正常、契约缺失、错误数字、无输入和源文回读问题；这些测试输入与结果不随 Skill 资源提交。

## 维护与许可证结论

调研时 Docling、MinerU、PPTAgent 等有近期提交或发布记录；具体上游状态会变化，使用其代码或模型前仍需重新核对对应版本许可证。尤其是 MinerU 附加条件、Marker 模型权重许可及第三方 OCR 模型许可不能由仓库代码许可证推定。本包当前只声明实际实现的轻量功能，不声称上述上游项目的模型精度、CI 结果或科学解析能力已经在本环境复现。
