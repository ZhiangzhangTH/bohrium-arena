#!/usr/bin/env python3
"""Contract-first method and experiment chapter writer with source validation.

Pass 1 extracts explicit facts from configurations, code, run text, data notes
and prose, then saves an incomplete result skeleton. Pass 2 validates the Agent's
structured chapter values, source quotes, numeric claims, parameter/prose
alignment and reproducibility gaps before writing editable DOCX/CSV artifacts.
No scientific value is inferred or defaulted by this kernel.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import build_docx  # noqa: E402
import extract_repro  # noqa: E402
import render_docx  # noqa: E402

CANONICAL = ("method_steps", "environment", "parameters", "datasets", "baselines", "metrics",
             "results", "repetitions", "statistics", "limitations", "reproducibility")
SUPPORTED = {".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".xml", ".csv",
             ".py", ".sh", ".bash", ".ps1", ".r", ".jl", ".java", ".c", ".cc", ".cpp", ".h",
             ".ipynb", ".pdf", ".log"}
SKIP = {"case.json", "task.md"}
RESERVED = {"case_id", "status", "case_status", "parse", "sources", "uncertainty", "change_records"}
NUMBER = re.compile(r"(?<![A-Za-z_])[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?%?")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def norm(value) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or "")).lower()).strip()


def key_norm(value) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", norm(value))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path: Path, default=None, strict: bool = False):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        if strict:
            raise
        return default


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def missing(field: str, reason: str) -> dict:
    return {"missing_information": {"field": field, "reason": reason,
            "required_action": "Provide an explicit source-backed value, scope and evidence, or record human confirmation of the unresolved gap.",
            "status": "needs_human_confirmation"}}


def is_missing(value) -> bool:
    return value is None or value == "" or value == [] or value == {} or (
        isinstance(value, dict) and set(value) == {"missing_information"})


def unwrap(value):
    return value.get("value") if isinstance(value, dict) and "value" in value else value


def contract_of(case: dict) -> dict:
    contract = case.get("output_contract") or case.get("output") or {}
    if isinstance(contract, list):
        contract = {str(key): "" for key in contract}
    return contract if isinstance(contract, dict) else {}


def match_canonical(key: str) -> str | None:
    normalized = key_norm(key)
    mapping = (
        ("method_steps", ("method", "step", "pipeline", "方法", "步骤", "流程")),
        ("environment", ("environment", "hardware", "software", "version", "环境", "硬件", "软件")),
        ("parameters", ("parameter", "hyperparameter", "config", "参数", "配置")),
        ("datasets", ("dataset", "split", "preprocess", "数据集", "划分", "预处理")),
        ("baselines", ("baseline", "comparison", "control", "基线", "对照")),
        ("metrics", ("metric", "evaluationmeasure", "评价指标", "指标定义")),
        ("results", ("result", "experimentresult", "实验结果", "结果表")),
        ("repetitions", ("repeat", "repetition", "seed", "runs", "重复", "随机种子")),
        ("statistics", ("statistic", "significance", "confidence", "统计", "显著性", "置信")),
        ("limitations", ("limitation", "constraint", "failure", "限制", "约束", "失效")),
        ("reproducibility", ("reproduc", "command", "codeversion", "复现", "命令", "代码版本")),
    )
    # Results precedes the broader metric token only when the contract says result.
    if "result" in normalized or "实验结果" in normalized:
        return "results"
    for canonical, tokens in mapping:
        if any(token in normalized for token in tokens):
            return canonical
    return None


def find_materials(input_dir: Path) -> list[Path]:
    paths = []
    for path in sorted(input_dir.rglob("*")):
        if not path.is_file() or path.name.lower() in SKIP:
            continue
        relative = path.relative_to(input_dir)
        if any(part.startswith(".") or part in {"__pycache__", "work", "output"} for part in relative.parts):
            continue
        if path.suffix.lower() in SUPPORTED:
            paths.append(path)
    return paths


def parse_structured(path: Path, raw: str):
    extension = path.suffix.lower()
    if extension in (".json", ".ipynb"):
        return json.loads(raw), None
    if extension == ".toml":
        import tomllib
        return tomllib.loads(raw), None
    if extension in (".yaml", ".yml"):
        try:
            import yaml
            return yaml.safe_load(raw), None
        except ImportError:
            return None, "PyYAML unavailable; YAML retained as text but structured leaves were not decoded"
    if extension == ".csv":
        reader = csv.DictReader(raw.splitlines())
        return list(reader), None
    return None, None


def ingest(path: Path, input_dir: Path) -> dict:
    extension = path.suffix.lower()
    relative = str(path.relative_to(input_dir)).replace("\\", "/")
    record = {"name": relative, "kind": extension.lstrip("."), "sha256": sha(path), "parsed": False, "warnings": []}
    try:
        if extension == ".pdf":
            import pymupdf
            document = pymupdf.open(str(path))
            pages = [page.get_text() for page in document]
            record["pages"], record["text"] = pages, "\n".join(pages)
        else:
            raw = path.read_text(encoding="utf-8-sig", errors="strict")
            record["text"] = raw
            try:
                data, warning = parse_structured(path, raw)
                if data is not None:
                    record["data"] = data
                if warning:
                    record["warnings"].append(warning)
            except Exception as exc:
                record["warnings"].append(f"Structured parse failed; raw text retained: {type(exc).__name__}: {exc}")
        record["parsed"] = True
    except Exception as exc:
        record["error"] = f"{type(exc).__name__}: {exc}"
    return record


def parse_summary(materials: list[dict]) -> dict:
    errors = [{"material": item["name"], "error": item.get("error", "unparsed")} for item in materials if not item.get("parsed")]
    warnings = [{"material": item["name"], "warning": warning} for item in materials for warning in item.get("warnings", [])]
    parsed = len(materials) - len(errors)
    status = "failed" if not materials or parsed == 0 else ("partial" if errors or warnings else "ok")
    return {"status": status, "materials_total": len(materials), "materials_parsed": parsed, "errors": errors, "warnings": warnings}


def build_sources(materials: list[dict], facts: list[dict]) -> list[dict]:
    sources = []
    for material in materials:
        name = material["name"]
        base = {"material": name, "kind": material.get("kind", "unknown"), "sha256": material.get("sha256", "")}
        if material.get("pages"):
            for index, page in enumerate(material["pages"]):
                sources.append({**base, "source_id": f"{name}#page{index + 1}", "locator": f"page {index + 1}", "quote": page})
        else:
            for index, line in enumerate(material.get("text", "").splitlines()):
                if line.strip():
                    sources.append({**base, "source_id": f"{name}#L{index + 1}", "locator": f"line {index + 1}", "quote": line})
        if not material.get("parsed"):
            sources.append({**base, "source_id": name, "locator": "file", "quote": "", "parse_error": material.get("error", "unparsed")})
    known = {source["source_id"] for source in sources}
    for item in facts:
        if item["source_id"] not in known:
            sources.append({"source_id": item["source_id"], "material": item["material"], "kind": "structured_value",
                            "locator": item["locator"], "quote": item["quote"]})
            known.add(item["source_id"])
    return sources


def questions_of(case: dict) -> list[str]:
    output = []
    for question in case.get("questions") or []:
        if isinstance(question, str):
            output.append(question)
        elif isinstance(question, dict):
            output.append(str(question.get("question") or question.get("prompt") or question.get("text") or ""))
    return [question for question in output if question]


def compose(case: dict, materials: list[dict], facts: list[dict], answers: list, values: dict) -> tuple[dict, list[dict]]:
    contract = contract_of(case)
    canonical, omissions = {}, []
    for key in CANONICAL:
        canonical[key] = unwrap(values.get(key)) if key in values else missing(key, "Required method/experiment component has not been supplied from actual materials.")
        if is_missing(canonical[key]):
            canonical[key] = canonical[key] if isinstance(canonical[key], dict) and "missing_information" in canonical[key] else missing(key, "Required component is empty.")
            omissions.append(canonical[key]["missing_information"])
    fields = {}
    for key in contract:
        if key in values:
            value = unwrap(values[key])
        else:
            matched = match_canonical(key)
            value = canonical.get(matched) if matched else missing(key, "No source-backed value was supplied for this output_contract field.")
        if is_missing(value):
            value = value if isinstance(value, dict) and "missing_information" in value else missing(key, "Required output_contract field is empty.")
            omissions.append(value["missing_information"])
        fields[key] = value
    answered = {answer.get("question") for answer in answers if isinstance(answer, dict)} if isinstance(answers, list) else set()
    for question in questions_of(case):
        if question not in answered:
            omissions.append(missing(f"question:{question}", "This required question has no exact question/answer entry.")["missing_information"])
    result = {
        "case_id": str(case.get("case_id") or case.get("id") or case.get("caseId") or "unknown"),
        "status": "incomplete", "case_status": "incomplete", "parse": parse_summary(materials),
        "task": case.get("task", ""), "answers": answers, "main_result": canonical, "contract_fields": fields,
        "sources": build_sources(materials, facts), "uncertainty": [], "missing_information": omissions,
        "change_records": [], "generated_at": now(),
    }
    for key, value in fields.items():
        if key in RESERVED:
            result["uncertainty"].append({"kind": "contract_key_collision", "field": key,
                                          "detail": "Reserved root key is preserved in contract_fields and cannot overwrite runtime state."})
        else:
            result[key] = value
    for key, value in canonical.items():
        if key not in result:
            result[key] = value
    return result, omissions


def evidence_error(evidence, source_map: dict, material_text: dict, field: str) -> str | None:
    if not isinstance(evidence, list) or not evidence:
        return f"{field}: non-empty source_id/quote evidence is required"
    for item in evidence:
        if not isinstance(item, dict) or not item.get("source_id") or item.get("quote") in (None, ""):
            return f"{field}: every evidence item requires source_id and exact quote"
        source = source_map.get(item["source_id"])
        if source is None:
            return f"{field}: unknown source_id {item['source_id']}"
        if norm(item["quote"]) not in norm(source.get("quote", "")):
            return f"{field}: quote not found at {item['source_id']}"
    return None


def numeric_leaves(value, path=""):
    if isinstance(value, dict):
        for key, child in value.items():
            if key in {"evidence", "id", "fact_id", "source_id", "quote", "locator"}:
                continue
            yield from numeric_leaves(child, f"{path}.{key}" if path else key)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from numeric_leaves(child, f"{path}[{index}]")
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        yield path, str(value)
    elif isinstance(value, str):
        for token in NUMBER.findall(value):
            yield path, token


def require_fields(item, required, field, add_missing) -> None:
    if not isinstance(item, dict):
        add_missing(field, "Expected a structured object with explicit values and evidence.")
        return
    for key in required:
        if item.get(key) in (None, "", [], {}):
            add_missing(f"{field}.{key}", "This reproducibility attribute is required; do not substitute a conventional default.")


def validate_semantics(result: dict, materials: list[dict], conflicts: list[dict], resolutions: list,
                       omissions: list[dict]) -> list[dict]:
    errors = []

    def add_missing(field, reason):
        if not any(old.get("field") == field for old in omissions):
            omissions.append(missing(field, reason)["missing_information"])

    def error(field, detail):
        errors.append({"field": field, "detail": detail})

    source_map = {source["source_id"]: source for source in result["sources"]}
    material_text = {material.get("name"): material.get("text", "") for material in materials}
    main = result["main_result"]
    specs = {
        "method_steps": ("list", ("operation", "input", "output")),
        "environment": ("list", ("name", "value", "scope")),
        "parameters": ("list", ("name", "value", "unit", "scope")),
        "datasets": ("list", ("name", "version", "preprocessing", "splits")),
        "baselines": ("list", ("name", "version", "conditions", "budget")),
        "metrics": ("list", ("name", "definition", "direction", "split")),
        "results": ("list", ("experiment", "method", "metric", "value", "split")),
        "repetitions": ("object", ("count", "seeds", "aggregation")),
        "statistics": ("object", ("method", "reporting")),
        "limitations": ("list", ("condition", "consequence", "scope")),
        "reproducibility": ("object", ("code_version", "data_access", "commands")),
    }
    for canonical, (shape, required) in specs.items():
        value = unwrap(main.get(canonical))
        if is_missing(value):
            continue
        if shape == "object":
            require_fields(value, required, canonical, add_missing)
            items = [(canonical, value)] if isinstance(value, dict) else []
        else:
            if not isinstance(value, list) or not value:
                add_missing(canonical, "A non-empty list of source-backed records is required.")
                continue
            items = []
            for index, item in enumerate(value):
                field = f"{canonical}[{index}]"
                require_fields(item, required, field, add_missing)
                items.append((field, item))
        for field, item in items:
            problem = evidence_error(item.get("evidence"), source_map, material_text, field)
            if problem:
                add_missing(field, problem)
                continue
            quote_corpus = "\n".join(str(entry.get("quote", "")) for entry in item.get("evidence", []) if isinstance(entry, dict))
            quote_tokens = set(NUMBER.findall(quote_corpus))
            for value_path, token in numeric_leaves(item):
                if token not in quote_tokens:
                    add_missing(f"{field}.{value_path}", f"Numeric token {token} is absent from the item's cited evidence; use an exact source value.")

    resolution_map = {entry.get("conflict_id"): entry for entry in resolutions if isinstance(entry, dict)}
    for conflict in conflicts:
        resolution = resolution_map.get(conflict["conflict_id"])
        if not resolution or resolution.get("status") not in ("resolved", "not_a_conflict") or not resolution.get("rationale"):
            add_missing(f"conflict:{conflict['conflict_id']}", "Same-scope values differ; select by source/scope or record explicit human resolution.")
    return errors


def draft_validation(spec: dict, parameters, result: dict) -> list[dict]:
    errors = []
    corpus = "\n".join(str(source.get("quote", "")) for source in result["sources"])
    source_tokens = set(NUMBER.findall(corpus))
    parameter_list = parameters if isinstance(parameters, list) else []
    for section_index, section in enumerate(spec.get("sections") or []):
        paragraphs = [str(paragraph) for paragraph in section.get("paragraphs") or []]
        table = section.get("table") or {}
        cells = [str(cell) for row in table.get("rows") or [] for cell in row]
        for text in paragraphs + cells:
            for token in NUMBER.findall(text):
                if token not in source_tokens:
                    errors.append({"field": f"draft_spec.sections[{section_index}]", "detail": f"Numeric token {token} is not present in supplied sources."})
        if isinstance(parameter_list, list):
            for parameter in parameter_list:
                if not isinstance(parameter, dict):
                    continue
                name, value = norm(parameter.get("name")), norm(parameter.get("value"))
                for paragraph in paragraphs:
                    if not name or name not in norm(paragraph):
                        continue
                    value_tokens = NUMBER.findall(value)
                    aligned = all(token in NUMBER.findall(norm(paragraph)) for token in value_tokens) if value_tokens else value in norm(paragraph)
                    if not aligned:
                        errors.append({"field": f"draft_spec.sections[{section_index}]", "detail": f"Parameter {name} appears in prose without its table value {value}."})
    return errors


def display(value) -> str:
    if isinstance(value, dict) and "missing_information" in value:
        info = value["missing_information"]
        return f"【待人工确认】{info['field']}：{info['reason']}"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value if value is not None else "")


def evidence_text(item: dict) -> str:
    return " | ".join(f"{entry.get('source_id', '')}: {entry.get('quote', '')}" for entry in item.get("evidence", []) if isinstance(entry, dict))


def spec_from_values(values: dict, title: str, case_id: str) -> dict:
    get = lambda key: unwrap(values.get(key))
    sections = []
    steps = get("method_steps")
    step_rows = [[str(index + 1), item.get("input", ""), item.get("operation", ""), item.get("output", ""), item.get("decision", ""), evidence_text(item)]
                 for index, item in enumerate(steps) if isinstance(item, dict)] if isinstance(steps, list) else []
    sections.append({"heading": "1 方法步骤", "paragraphs": [display(steps)] if not step_rows else ["每一步均按输入、操作、输出和判断条件列示。"],
                     "table": {"headers": ["步骤", "输入", "操作", "输出", "判断条件", "来源"], "rows": step_rows}})
    environment = get("environment")
    env_rows = [[item.get("name", ""), item.get("value", ""), item.get("scope", ""), evidence_text(item)] for item in environment if isinstance(item, dict)] if isinstance(environment, list) else []
    sections.append({"heading": "2 实验环境", "paragraphs": [display(environment)] if not env_rows else ["硬件、软件与版本按实际作用域列示。"],
                     "table": {"headers": ["环境项", "版本/取值", "作用域", "来源"], "rows": env_rows}})
    parameters = get("parameters")
    parameter_rows = [[item.get("name", ""), item.get("value", ""), item.get("unit", ""), item.get("scope", ""), evidence_text(item)] for item in parameters if isinstance(item, dict)] if isinstance(parameters, list) else []
    sections.append({"heading": "3 参数设置", "paragraphs": [display(parameters)] if not parameter_rows else ["参数值、单位与作用对象来自同一证据表。"],
                     "table": {"headers": ["参数", "取值", "单位", "作用对象", "来源"], "rows": parameter_rows}})
    datasets = get("datasets")
    dataset_rows = []
    if isinstance(datasets, list):
        for item in datasets:
            if isinstance(item, dict):
                dataset_rows.append([item.get("name", ""), item.get("version", ""), item.get("preprocessing", ""), display(item.get("splits", "")), evidence_text(item)])
    sections.append({"heading": "4 数据集与划分", "paragraphs": [display(datasets)] if not dataset_rows else ["版本、预处理、子集规模/比例、随机方式与用途须一并复核。"],
                     "table": {"headers": ["数据集", "版本", "预处理", "划分及用途", "来源"], "rows": dataset_rows}})
    baselines, metrics = get("baselines"), get("metrics")
    baseline_rows = [[item.get("name", ""), item.get("version", ""), item.get("conditions", ""), item.get("budget", ""), evidence_text(item)] for item in baselines if isinstance(item, dict)] if isinstance(baselines, list) else []
    metric_rows = [[item.get("name", ""), item.get("definition", ""), item.get("direction", ""), item.get("split", ""), evidence_text(item)] for item in metrics if isinstance(item, dict)] if isinstance(metrics, list) else []
    sections.append({"heading": "5 基线与评价指标", "paragraphs": [display(baselines)] if not baseline_rows and not metric_rows else ["基线版本、对照条件和预算与指标定义分开报告。"]})
    sections[-1]["table"] = {"headers": ["基线", "版本", "对照条件", "预算", "来源"], "rows": baseline_rows}
    sections.append({"heading": "5.1 指标定义", "paragraphs": [], "table": {"headers": ["指标", "定义", "方向", "评测集", "来源"], "rows": metric_rows}})
    results = get("results")
    result_rows = [[item.get("experiment", ""), item.get("method", ""), item.get("metric", ""), item.get("value", ""), item.get("unit", ""), item.get("split", ""), evidence_text(item)] for item in results if isinstance(item, dict)] if isinstance(results, list) else []
    sections.append({"heading": "6 实验结果", "paragraphs": [display(results)] if not result_rows else ["仅转录有日志或结果材料直接支持的数值。"],
                     "table": {"headers": ["实验", "方法", "指标", "数值", "单位", "划分", "来源"], "rows": result_rows}})
    repetitions, statistics = get("repetitions"), get("statistics")
    sections.append({"heading": "7 重复与统计", "paragraphs": [f"重复与聚合：{display(repetitions)}", f"统计方法与报告：{display(statistics)}"]})
    limitations = get("limitations")
    limitation_rows = [[item.get("condition", ""), item.get("consequence", ""), item.get("scope", ""), evidence_text(item)] for item in limitations if isinstance(item, dict)] if isinstance(limitations, list) else []
    sections.append({"heading": "8 具体限制", "paragraphs": [display(limitations)] if not limitation_rows else ["限制以触发条件、后果和适用范围描述，不使用泛化套话。"],
                     "table": {"headers": ["触发条件", "具体后果", "适用范围", "来源"], "rows": limitation_rows}})
    reproducibility = get("reproducibility")
    sections.append({"heading": "9 复现清单", "paragraphs": [display(reproducibility)]})
    return {"title": title, "meta": [f"case_id: {case_id}", "方法与实验章节；所有数值须回源，待确认项不是实验事实。"], "sections": sections}


def write_parameter_csv(path: Path, parameters) -> bool:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["name", "value", "unit", "scope", "source_ids", "quotes"])
        if isinstance(parameters, list):
            for item in parameters:
                if isinstance(item, dict):
                    evidence = item.get("evidence") or []
                    writer.writerow([item.get("name", ""), item.get("value", ""), item.get("unit", ""), item.get("scope", ""),
                                     ";".join(str(entry.get("source_id", "")) for entry in evidence if isinstance(entry, dict)),
                                     " | ".join(str(entry.get("quote", "")) for entry in evidence if isinstance(entry, dict))])
    return path.is_file() and path.stat().st_size > 0


def write_audit(output_dir: Path, result: dict, docx_ok: bool, csv_ok: bool, preview_status: str) -> None:
    checks = [
        {"name": "case_id", "status": "pass" if result.get("case_id") not in ("", "unknown") else "fail"},
        {"name": "output_contract_root_mirror", "status": "pass" if all(key in result or key in RESERVED for key in result.get("contract_fields", {})) else "fail"},
        {"name": "required_information", "status": "pass" if not result.get("missing_information") else "blocked"},
        {"name": "numeric_and_parameter_validation", "status": "pass" if not result.get("validation_errors") else "fail"},
        {"name": "editable_docx", "status": "pass" if docx_ok else "fail"},
        {"name": "parameter_csv", "status": "pass" if csv_ok else "fail"},
        {"name": "real_preview", "status": "pass" if preview_status == "rendered" else "warn", "detail": preview_status},
    ]
    write_json(output_dir / "delivery_report.json", {"schema": "method-experiment-writer/delivery-report/2.0",
               "case_status": result["case_status"], "checks": checks,
               "summary": {"missing": len(result.get("missing_information") or []), "validation_errors": len(result.get("validation_errors") or [])},
               "limitations": result.get("uncertainty", [])})


def run(args) -> int:
    input_dir, output_dir, work_dir = Path(args.input).resolve(), Path(args.output).resolve(), Path(args.work).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    case_path = input_dir / "case.json"
    if not case_path.is_file():
        raise ValueError("case.json is required under the input directory")
    case = read_json(case_path, strict=True)
    if not isinstance(case, dict):
        raise ValueError("case.json must contain an object")
    parse_path = work_dir / "parse.json"
    if args.reuse:
        cached = read_json(parse_path, strict=True)
        materials = cached.get("material")
        if not isinstance(materials, list):
            raise ValueError("reuse requires valid work/parse.json")
    else:
        materials = [ingest(path, input_dir) for path in find_materials(input_dir)]
        write_json(parse_path, {"case_id": case.get("case_id") or case.get("id"), "case": case, "material": materials})
    facts, conflicts = extract_repro.extract(materials)
    if not args.reuse:
        write_json(work_dir / "repro_candidates.json", {"facts": facts, "potential_conflicts": conflicts,
                   "note": "Explicit source values only; empty categories require investigation, never defaults."})
    answers = read_json(work_dir / "answers.json", [])
    if isinstance(answers, dict):
        answers = answers.get("answers", [])
    if not isinstance(answers, list):
        answers = []
    values = read_json(work_dir / "contract_values.json", {})
    if not isinstance(values, dict):
        raise ValueError("contract_values.json must contain an object")
    resolutions = read_json(work_dir / "resolutions.json", [])
    if isinstance(resolutions, dict):
        resolutions = resolutions.get("resolutions", [])
    if not isinstance(resolutions, list):
        resolutions = []
    result, omissions = compose(case, materials, facts, answers, values)
    task_path = input_dir / "task.md"
    result["task"] = task_path.read_text(encoding="utf-8-sig") if task_path.is_file() else str(case.get("task", ""))
    result["change_records"].append({"at": now(), "pass": "reuse" if args.reuse else "first_pass",
                                     "action": "Cached materials and mirrored output_contract; no value inferred or defaulted."})
    write_json(output_dir / "result.json", result)
    result["validation_errors"] = validate_semantics(result, materials, conflicts, resolutions, omissions) if args.reuse else []
    for problem in result["parse"]["errors"]:
        result["uncertainty"].append({"kind": "material_parse", **problem})
    for warning in result["parse"].get("warnings", []):
        result["uncertainty"].append({"kind": "structured_parse", **warning})
    if args.reuse:
        if omissions:
            result["case_status"] = result["status"] = "blocked"
        elif result["validation_errors"]:
            result["case_status"] = result["status"] = "incomplete"
    result["missing_information"] = omissions

    draft_spec = read_json(work_dir / "draft_spec.json")
    custom_spec = isinstance(draft_spec, dict) and isinstance(draft_spec.get("sections"), list)
    if not custom_spec:
        draft_spec = spec_from_values(values, str(case.get("title") or case.get("paper_title") or "方法与实验"), result["case_id"])
    elif args.reuse:
        result["validation_errors"].extend(draft_validation(draft_spec, unwrap(values.get("parameters")), result))
        if result["validation_errors"] and not omissions:
            result["case_status"] = result["status"] = "incomplete"
    write_json(work_dir / "docx_spec.used.json", draft_spec)
    docx_ok = False
    try:
        build_docx.build(draft_spec, output_dir / "method_experiments.docx")
        docx_ok = (output_dir / "method_experiments.docx").stat().st_size > 0
    except Exception as exc:
        result["uncertainty"].append({"kind": "docx_build", "detail": f"{type(exc).__name__}: {exc}"})
    csv_ok = write_parameter_csv(output_dir / "parameter_table.csv", unwrap(result["main_result"].get("parameters")))
    write_json(output_dir / "evidence_table.json", {"case_id": result["case_id"], "facts": result["main_result"],
               "potential_conflicts": conflicts, "resolutions": resolutions, "sources": result["sources"]})
    preview_status = "unavailable"
    if docx_ok:
        render_docx.main(["--docx", str(output_dir / "method_experiments.docx"), "--out-dir", str(output_dir / "preview")])
        render_report = read_json(output_dir / "preview" / "render_report.json", {})
        preview_status = "rendered" if render_report.get("status") == "rendered" else "unavailable"
        if preview_status != "rendered":
            result["uncertainty"].append({"kind": "preview", "detail": render_report.get("error", "No real renderer available."),
                                          "required_action": "Inspect the editable DOCX or render with an available office renderer."})
    if args.reuse and not omissions and not result["validation_errors"] and docx_ok and csv_ok:
        result["case_status"] = result["status"] = "complete"
    result["artifacts"] = {"result": "result.json", "delivery_report": "delivery_report.json",
                           "evidence_table": "evidence_table.json", "method_experiments.docx": "method_experiments.docx" if docx_ok else None,
                           "parameter_table.csv": "parameter_table.csv" if csv_ok else None, "preview": "preview/" if preview_status == "rendered" else None}
    result["artifacts"] = {key: value for key, value in result["artifacts"].items() if value}
    result["change_records"].append({"at": now(), "pass": "reuse" if args.reuse else "first_pass",
                                     "action": "Validated evidence and numbers; generated editable chapter and parameter table.",
                                     "docx": docx_ok, "parameter_csv": csv_ok, "preview": preview_status})
    write_json(output_dir / "quality.json", {"case_status": result["case_status"], "parse": result["parse"],
               "contract_fields": len(result["contract_fields"]), "candidate_facts": len(facts), "potential_conflicts": len(conflicts),
               "missing_information": len(omissions), "validation_errors": len(result["validation_errors"]),
               "docx_editable": docx_ok, "preview": preview_status})
    write_audit(output_dir, result, docx_ok, csv_ok, preview_status)
    result["delivery"] = {"case_status": result["case_status"], "report": "delivery_report.json"}
    write_json(output_dir / "result.json", result)
    print(f"wrote result.json · case_status={result['case_status']} · parse={result['parse']['status']} · facts={len(facts)} · missing={len(omissions)} · docx={docx_ok} · preview={preview_status}")
    return 0


def failure_result(case: dict, exc: Exception) -> dict:
    fields = {key: missing(key, "Execution failed before this field could be supplied.") for key in contract_of(case)}
    result = {"case_id": str(case.get("case_id") or case.get("id") or "unknown"), "status": "failed", "case_status": "failed",
              "parse": {"status": "failed", "materials_total": 0, "materials_parsed": 0, "errors": [{"error": f"{type(exc).__name__}: {exc}"}], "warnings": []},
              "main_result": {key: missing(key, "Execution failed.") for key in CANONICAL}, "contract_fields": fields,
              "sources": [], "uncertainty": [{"kind": "execution_failure", "detail": f"{type(exc).__name__}: {exc}"}],
              "missing_information": [value["missing_information"] for value in fields.values()],
              "change_records": [{"at": now(), "action": "Top-level failure captured honestly; no method or experiment content generated."}],
              "error": {"type": type(exc).__name__, "message": str(exc)}, "generated_at": now()}
    for key, value in fields.items():
        if key not in RESERVED:
            result[key] = value
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    parser.add_argument("--reuse", action="store_true")
    args = parser.parse_args()
    try:
        return run(args)
    except Exception as exc:
        case = read_json(Path(args.input) / "case.json", {})
        if not isinstance(case, dict):
            case = {}
        try:
            write_json(Path(args.output) / "result.json", failure_result(case, exc))
        except Exception as write_exc:
            print(f"FAILED: {exc}; additionally could not write result.json: {write_exc}", file=sys.stderr)
            return 2
        print(f"FAILED: {type(exc).__name__}: {exc}; wrote honest failed result.json", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
