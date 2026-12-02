# 输出结构与字段含义

## document.json

```
schema            "pdf-literature-doc/1.0"
status            success | partial | failed（解析器内部文档状态；平台 result.json 使用下方分离状态）
input             path, sha256, pages, parsed_pages, encrypted, needs_password, producer
metadata          title, title_source(layout|pdf_metadata), authors[], pdf_metadata, page_size, body_font_size, median_line_pitch
running_heads[]   text, page, bbox, reason(page_number|repeated_header|repeated_footer)
sections[]        id, level, number, title, page, bbox, parent, path
blocks[]          id, page, bbox, type, role, column, columns_on_page, section, text, raw, markup,
                  continuation[], flags[]
tables[]          id, page, bbox, caption, caption_bbox, n_rows, n_cols, source(lines_strict|lines|text),
                  continued_from, continued_to, markdown, html, cells[]
logical_tables[]  id, table_ids[], pages[], n_rows, n_cols, caption, combined_markdown
equations[]       id, page, bbox, number, text, markup, block
figures[]         page, bbox, caption, caption_bbox
references[]      id, index, text, page, bbox, numbered, evidence[source_id,page,bbox]
quality           pages, digital_chars, extracted_chars, char_coverage, running_heads_removed,
                  order_violations, order_violation_examples, tables, table_cells, merged_cells,
                  tables_with_caption, equations, numbered_equations, sections, references, figures,
                  ocr_pages, pages_without_text, glyph_report, column_layouts
uncertainties[]   人类可读的逐条说明（含页号）
runtime_seconds
```

### 坐标约定

- `page` 为 1 起的**物理页序**（含封面），不是印刷页码。
- `bbox` 为 `[x0, y0, x1, y1]`，单位 PDF point，原点在页面左上角，坐标系与 `page.rect` 一致。
- 表格 `cells[].bbox` 指向该单元格在页面上的矩形，可直接用 `page.get_textbox(bbox)` 复核。

### 类型与角色

| type | 含义 | role 示例 |
|-|-|-|
| title / authors | 首页题名与作者 | title, authors |
| abstract | 摘要段 | abstract |
| heading | 章节标题 | heading_h1..h6, heading_references |
| body | 正文段落 | text |
| caption | 图表题注 | table_caption, figure_caption |
| equation | 独立公式 | equation |
| footnote | 页脚注释 | footnote |
| reference | 参考文献条目 | reference |

## result.json（平台交付）

`compose_result.py` 生成。原 `output_contract` 每个键都镜像到根对象和 `contract_fields`。固定字段包括：

- `case_id`、`sources[]`、`uncertainty[]`（兼容别名 `uncertainties[]`）、`change_records[]`；
- `parse.status = ok | partial | failed`，只描述 PDF 解析与回读；
- `case_status = complete | incomplete | blocked | failed`，根 `status` 是其兼容镜像；
- 骨架为 `incomplete`；必填字段缺失时为 `blocked`，并写 `missing_information[] = {field, reason, needed, action}`；
- 顶层异常为 `failed`，不得把空骨架、占位符或局部产物标为成功。

`sources[]` 覆盖 block、表格、图、页眉页脚和参考文献；`answers[].evidence[]` 每条引文带 `verified`。参考文献另有 `evidence[]`，逐段记录 `source_id/page/bbox`。

## 质量指标解释

- `char_coverage`：正文块 + 表格单元格 + 页眉页脚的去空白字符数 / 页面文字层去空白字符数。数字版应 ≈ 1.0；整篇 OCR 时为 `null`。
- `order_violations`：同一栏内 y 倒退次数 + 栏号回退次数。正常应为 0。
- `merged_cells`：`rowspan>1` 或 `colspan>1` 的单元格数，用于确认合并表头被保留。
- `glyph_report`：连字展开数、软连字符、NBSP、替换字符、控制字符、Symbol 字体重映射、未知字形。非零即需在报告中披露。
