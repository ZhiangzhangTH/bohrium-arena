#!/usr/bin/env python3
"""Extract source-bound reproducibility candidates from parsed case materials.

Only explicit scalar leaves, assignments, command flags and text statements are
returned. Values are never defaulted, converted from guesses, or selected across
conflicting files. The Agent must choose facts and preserve their evidence.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True

CATEGORIES = ("method_steps", "environment", "parameters", "datasets", "baselines", "metrics",
              "results", "repetitions", "statistics", "limitations", "reproducibility", "other")


def norm(value) -> str:
    return re.sub(r"[^0-9a-z_\u4e00-\u9fff]+", "_", str(value or "").lower()).strip("_")


def scalar(value) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def classify(path: str, statement: str = "") -> str:
    name = norm(path)
    whole = norm(path + " " + statement)
    if any(token in name for token in ("seed", "random_state", "rng", "num_runs", "n_runs", "repeats", "repetitions", "trials")) or any(token in whole for token in ("runs_count", "seeds_", "repeat_count", "repetitions_")):
        return "repetitions"
    if any(token in whole for token in ("confidence_interval", "significance", "p_value", "pvalue", "std_dev", "standard_deviation", "multiple_testing", "bonferroni", "holm", "统计检验", "置信区间", "标准差")):
        return "statistics"
    if any(token in whole for token in ("limitation", "failure_mode", "fails_when", "constraint", "assumption", "limit_condition", "适用范围", "限制", "失效")):
        return "limitations"
    if any(token in whole for token in ("baseline", "compared_with", "comparison_method", "基线", "对照方法")):
        return "baselines"
    if any(token in whole for token in ("command", "entrypoint", "code_version", "commit", "repository", "data_access", "download_url", "复现命令", "代码版本")):
        return "reproducibility"
    if name in ("python", "python3", "torch", "tensorflow", "cuda", "cudnn") or name.endswith("_version") or any(token in whole for token in ("python_version", "environment_python", "environment_torch", "cuda", "cudnn", "driver", "torch_version", "tensorflow_version", "package_version", "dependencies", "operating_system", "hardware", "gpu", "cpu", "memory", "环境", "硬件", "软件版本")):
        return "environment"
    if any(token in whole for token in ("dataset", "data_split", "train_split", "val_split", "validation_split", "test_split", "train_size", "val_size", "test_size", "train_ratio", "val_ratio", "test_ratio", "num_train", "num_val", "num_test", "preprocess", "预处理", "数据集", "划分")):
        return "datasets"
    if any(token in whole for token in ("result", "score", "achieved", "final_loss", "test_loss", "实验结果", "取得")):
        return "results"
    if any(token in whole for token in ("metric", "accuracy", "f1", "auc", "bleu", "rouge", "rmse", "mae", "precision", "recall", "评价指标")):
        return "metrics"
    if any(token in whole for token in ("step", "stage", "pipeline", "algorithm", "procedure", "步骤", "流程")):
        return "method_steps"
    if any(token in name for token in ("lr", "learning_rate", "batch", "epoch", "weight_decay", "momentum", "dropout", "temperature", "threshold", "hidden", "layers", "optimizer", "scheduler", "param", "config", "hyperparameter", "参数")):
        return "parameters"
    return "other"


def scope_for(path: str) -> str:
    parts = [part for part in re.split(r"[/.]", path) if part and not part.isdigit()]
    return "/".join(parts[:-1]) or "global"


def fact(facts: list[dict], material: str, category: str, name: str, value, source_id: str,
         locator: str, quote: str, scope: str, context: str = "") -> None:
    if category not in CATEGORIES:
        category = "other"
    item = {"fact_id": f"f{len(facts) + 1}", "category": category, "name": name.strip() or "statement",
            "value": value, "unit": "", "scope": scope, "source_id": source_id, "material": material,
            "locator": locator, "quote": quote, "context": context[:1000], "extraction": "explicit_source_value"}
    signature = (category, norm(name), norm(str(value)), source_id, locator)
    if any((old["category"], norm(old["name"]), norm(str(old["value"])), old["source_id"], old["locator"]) == signature for old in facts):
        return
    facts.append(item)


def flatten(value, material: str, path: str, facts: list[dict]) -> None:
    pointer = path or "root"
    if isinstance(value, dict):
        for key, child in value.items():
            flatten(child, material, f"{path}.{key}" if path else str(key), facts)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            flatten(child, material, f"{path}[{index}]", facts)
    elif scalar(value):
        source_id = f"{material}#/{pointer}"
        quote = f"{pointer}: {json.dumps(value, ensure_ascii=False)}"
        fact(facts, material, classify(path, quote), path, value, source_id, f"JSON-like path {pointer}", quote, scope_for(path), quote)


def parse_assignment(line: str):
    # argparse defaults, command flags, key/value records and code assignments.
    argparse_default = re.search(r"add_argument\s*\([^)]*--([A-Za-z0-9_.-]+)[^)]*default\s*=\s*([^,)\s]+)", line)
    if argparse_default:
        return argparse_default.group(1), argparse_default.group(2).strip("'\"")
    flag = re.search(r"(--[A-Za-z0-9_.-]+)(?:=|\s+)([^\s,;]+)", line)
    if flag:
        return flag.group(1), flag.group(2).strip("'\"")
    assignment = re.match(r"\s*(?:export\s+|set\s+)?([A-Za-z_][\w.\-\[\]]*)\s*(?:=|:)\s*(.+?)\s*$", line)
    if assignment:
        return assignment.group(1), assignment.group(2).strip().rstrip(",;").strip("'\"")
    seed_call = re.search(r"(?:np\.random\.|random\.|torch\.|tf\.random\.)?(?:set[._]?seed|manual_seed|seed)\s*\(\s*(\d+)\s*\)", line, re.I)
    if seed_call:
        return "seed", seed_call.group(1)
    return None


def extract(materials: list[dict]) -> tuple[list[dict], list[dict]]:
    facts = []
    for material in materials:
        if not material.get("parsed"):
            continue
        name = material["name"]
        if "data" in material:
            flatten(material["data"], name, "", facts)
        for line_number, line in enumerate(material.get("text", "").splitlines(), 1):
            stripped = line.strip()
            if not stripped:
                continue
            parsed = parse_assignment(stripped)
            if parsed:
                key, value = parsed
                fact(facts, name, classify(key, stripped), key, value, f"{name}#L{line_number}",
                     f"line {line_number}", line, scope_for(key), line)
            elif re.match(r"^(?:python3?|torchrun|accelerate\s+launch|conda|pip|docker|sbatch)\s+", stripped, re.I):
                fact(facts, name, "reproducibility", "command", stripped, f"{name}#L{line_number}",
                     f"line {line_number}", line, "text", line)
            elif any(token in norm(stripped) for token in ("step", "stage", "command", "limitation", "limit", "fails", "baseline", "dataset", "metric", "seed", "version", "repeat", "parameter", "hyperparameter", "learning_rate", "batch_size", "步骤", "命令", "限制", "失效", "基线", "数据集", "指标", "版本", "重复", "参数")):
                fact(facts, name, classify(name, stripped), "statement", stripped, f"{name}#L{line_number}",
                     f"line {line_number}", line, "text", line)
    # Only same-scope observations are potential conflicts; distinct train/eval
    # scopes and repeated-run seeds are not silently called contradictions.
    groups = {}
    for item in facts:
        if item["category"] == "other" or norm(item["name"]) == "statement":
            continue
        groups.setdefault((item["category"], norm(item["name"]), norm(item["scope"])), []).append(item)
    conflicts = []
    for (category, name, scope), items in sorted(groups.items()):
        values = {json.dumps(item["value"], ensure_ascii=False, sort_keys=True) for item in items}
        if len(values) > 1:
            conflicts.append({"conflict_id": f"conflict{len(conflicts) + 1}", "category": category, "name": name,
                              "scope": scope, "fact_ids": [item["fact_id"] for item in items], "status": "unresolved"})
    return facts, conflicts


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parse", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    parse_path = Path(args.parse).resolve()
    if not parse_path.is_file():
        print("ERROR: parse.json not found", file=sys.stderr)
        return 2
    try:
        parsed = json.loads(parse_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"ERROR: invalid parse.json: {exc}", file=sys.stderr)
        return 2
    facts, conflicts = extract(parsed.get("material", []))
    counts = {category: sum(item["category"] == category for item in facts) for category in CATEGORIES}
    output = {"facts": facts, "potential_conflicts": conflicts, "counts": counts,
              "note": "候选只含显源值。Agent 必须结合上下文选择、补充结构化证据并解决同域冲突；空类别不得自动补默认值。"}
    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out_path} · facts={len(facts)} · potential_conflicts={len(conflicts)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
