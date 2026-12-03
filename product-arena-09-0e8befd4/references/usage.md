# Nanopub-extractor usage and field dictionary

## Quick start

```bash
# 1) first pass: parse material, write skeleton + cache
python /skills/weekly-skill/scripts/main.py

# 2) read /app/output/document.md and /app/work/parse.json, then write
#    /app/work/answers.json and /app/work/contract_values.json

# 3) second pass: merge + quality checks + DOCX/MD checklist + export
python /skills/weekly-skill/scripts/main.py --reuse

# 4) standalone export of nanopublications.json
python /skills/weekly-skill/scripts/export_nanopub.py \
  --result /app/output/result.json --out /app/output/nanopublications.json
```

## work/contract_values.json shape

Keys must match the `output_contract` of `/input/case.json`. The five typical keys:

```json
{
  "assertions": [
    {
      "id": "a01",
      "subject": "treatment A",
      "predicate": "reduces",
      "object": "blood pressure",
      "direction": "subject_to_object",
      "negated": false,
      "modality": "assertion",
      "condition": "in patients with hypertension",
      "qualifier": "mean reduction 8.2 mmHg (95% CI 6.1-10.3)",
      "scope": "trial population",
      "text": "In patients with hypertension, treatment A reduces blood pressure by a mean 8.2 mmHg.",
      "source_ids": ["p2-b1"],
      "confidence": "high",
      "confidence_basis": ["direct quote contains subject, predicate, condition and numeric qualifier"],
      "identifier": "a01"
    }
  ],
  "evidence_bindings": [
    {
      "id": "b01",
      "assertion_id": "a01",
      "source_id": "p2-b1",
      "quote": "Treatment A reduced systolic blood pressure by a mean of 8.2 mmHg (95% CI 6.1-10.3) in hypertensive patients.",
      "position": {"page": 2, "block_id": "p2-b1", "bbox": [60.0, 300.0, 500.0, 340.0], "char_start": 0, "char_end": 120},
      "evidence_type": "direct",
      "relation": "supports",
      "minimality_rationale": "single sentence containing subject, predicate, condition and numeric qualifier"
    }
  ],
  "provenance": {
    "title": "Paper title", "authors": ["A. Author"], "year": "2023",
    "version": "v1", "source_type": "pdf", "doi": "10.xxxx/yyyy",
    "url": "", "identifier": "sha256:...", "input_path": "/input/paper.pdf"
  },
  "quality_checks": [
    {
      "id": "qc-manual-1", "assertion_id": "a01",
      "check_type": "overbroad", "severity": "warn", "verdict": "pass",
      "basis": "condition and qualifier are both present", "detail": "", "suggestion": ""
    }
  ],
  "machine_readable_export": {}
}
```

`machine_readable_export` may be left `{}`; `scripts/main.py` regenerates it from the
assertion/binding/provenance data so the export never drifts from the checklist.

## Field dictionary

| Field | Meaning | Required |
|---|---|---|
| `assertions[].id` | stable per-case assertion id (`a01`, `a02`, ...) | yes |
| `assertions[].subject` | entity the claim is about | yes |
| `assertions[].predicate` | controlled relation or closest raw relation | yes |
| `assertions[].object` | entity/value the subject relates to | yes |
| `assertions[].direction` | `subject_to_object` or `object_to_subject` | no, defaults |
| `assertions[].negated` | negative claim flag | no, defaults false |
| `assertions[].modality` | assertion/hypothesis/suggestion/observation/prediction | no |
| `assertions[].condition` | population/setup/dose/dataset condition; empty when none | no |
| `assertions[].qualifier` | magnitude, effect size, CI, p-value, time window | no |
| `assertions[].text` | full faithful natural-language assertion | yes |
| `assertions[].source_ids` | source block ids the assertion draws on | no |
| `assertions[].confidence` | high/medium/low/unset | no |
| `assertions[].confidence_basis` | list of reasons | no |
| `evidence_bindings[].id` | stable binding id (`b01`, ...) | yes |
| `evidence_bindings[].assertion_id` | links to an assertion | yes |
| `evidence_bindings[].source_id` | `pN-bM` or `<file>#pN` | yes |
| `evidence_bindings[].quote` | minimal verbatim fragment | yes |
| `evidence_bindings[].position` | `{page, block_id, bbox, char_start, char_end}` | yes |
| `evidence_bindings[].evidence_type` | `direct` (states the claim) or `inferred` (requires a step) | yes |
| `evidence_bindings[].relation` | `supports` / `contradicts` / `context` | no |
| `provenance.title/authors/year/version` | paper identity | title/year required |
| `provenance.doi/url/identifier/input_path` | external identity and source link | no |
| `quality_checks[].check_type` | overbroad / insufficient_evidence / subject_confusion / missing_source / relation_type_error | yes |
| `quality_checks[].basis` | reproducible rule or criterion that produced the verdict | yes |

## Evidence binding rules

- **Direct evidence** (`evidence_type: "direct"`): the quoted span states the claim
  itself (subject, predicate and, when present, condition/qualifier). Prefer the
  smallest span that still contains all three parts.
- **Indirect evidence** (`evidence_type: "inferred"`): the claim needs one
  additional inference step (e.g. combining two sentences or reading a figure).
  Keep the inference explicit in `minimality_rationale`.
- Position must be resolvable in `document.json`/`document.md`: page (1-based
  physical page), block id `pN-bM`, and when available the bbox and character range.

## Quality check rules (reproducible)

| check_type | trigger |
|---|---|
| `overbroad` | predicate in the strong causal/comparative set and both `condition` and `qualifier` are empty |
| `insufficient_evidence` | no binding references the assertion, or only inferred binding with quote shorter than 15 chars |
| `subject_confusion` | normalized subject is absent from the supporting quotes, or subject equals object |
| `missing_source` | any binding lacks `source_id`/`evidence_id` or `position` |
| `relation_type_error` | predicate not in `assets/relation-vocab.json` |

These are implemented in `scripts/main.py:auto_quality_checks` and run on every
second pass; the agent's manual checks are appended, never removed.

## Known limits

- OCR is not exercised locally unless `--ocr force` and RapidOCR/tesseract are
  installed; scanned pages without a text layer are reported, not silently guessed.
- DOCX-to-PDF rendering is delegated to the runtime office-renderer; when no
  LibreOffice is present the DOCX is still delivered and the missing preview is
  recorded honestly in `result.json`.
- Figure/table cross-references and values that live only inside bitmap figures
  require manual reading; the parser keeps the caption and page position.
