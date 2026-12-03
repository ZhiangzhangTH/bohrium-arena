#!/usr/bin/env python3
"""Prepare an honest partial case deliverable and immediately audit its contract.

The script reads actual case JSON, optionally copies explicitly identified editable
inputs, initializes an empty evidence ledger, and writes result.json with partial
status. It performs no literature analysis and creates no scientific content.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from audit_ledger import audit, contract_is_closed, contract_requirements


MANDATORY_RUNTIME_FIELDS = {"case_id", "status", "sources", "uncertainties", "change_records"}
RESERVED_ROOT_ARTIFACTS = {"result.json", "evidence_ledger.json", "citation_metadata_audit.json", "audit_report.json"}


class StructuredArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        print(json.dumps({
            "status": "failed",
            "error": {"code": "invalid_arguments", "message": message},
        }, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)


class PreparationError(Exception):
    def __init__(self, code: str, message: str, path: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path


def load_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise PreparationError("missing_input", f"Input file does not exist: {path}", str(path)) from exc
    except PermissionError as exc:
        raise PreparationError("permission_denied", f"Cannot read input: {path}", str(path)) from exc
    except json.JSONDecodeError as exc:
        raise PreparationError("invalid_json", f"Invalid JSON at line {exc.lineno}, column {exc.colno}", str(path)) from exc
    except OSError as exc:
        raise PreparationError("input_io_error", str(exc), str(path)) from exc


def write_json(path: Path, value: Any) -> None:
    temporary: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent,
            prefix=path.name + ".", suffix=".tmp", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
        os.replace(temporary, path)
    except PermissionError as exc:
        raise PreparationError("permission_denied", f"Cannot write output: {path}", str(path)) from exc
    except OSError as exc:
        raise PreparationError("output_io_error", str(exc), str(path)) from exc
    finally:
        if temporary is not None and temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass


def require_object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PreparationError("invalid_contract", f"{label} must be a JSON object")
    return value


def contract_shape(contract: Any) -> tuple[set[str], dict[str, Any], bool]:
    fields, properties = contract_requirements(contract)
    return fields, properties, contract_is_closed(contract)


def placeholder(schema: Any) -> Any:
    """Return a typed placeholder, never a measured or researched value."""
    if not isinstance(schema, dict):
        return ""
    if "const" in schema:
        return copy.deepcopy(schema["const"])
    if "default" in schema:
        return copy.deepcopy(schema["default"])
    if isinstance(schema.get("enum"), list) and schema["enum"]:
        for preferred in ("partial", "pending", "not_started", "unknown"):
            if preferred in schema["enum"]:
                return preferred
        return copy.deepcopy(schema["enum"][0])
    expected = schema.get("type")
    if isinstance(expected, list):
        if "null" in expected:
            return None
        expected = next((item for item in expected if isinstance(item, str)), "string")
    if expected == "array":
        return []
    if expected == "object":
        result: dict[str, Any] = {}
        properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        required = schema.get("required") if isinstance(schema.get("required"), list) else []
        for name in required:
            if isinstance(name, str):
                result[name] = placeholder(properties.get(name, {}))
        return result
    if expected == "boolean":
        return False
    if expected in {"number", "integer"}:
        return 0
    if expected == "null":
        return None
    return ""


def resolve_under_input(value: str, case_dir: Path, input_root: Path) -> Path:
    raw = Path(value)
    candidates = [raw] if raw.is_absolute() else [case_dir / raw, Path.cwd() / raw]
    resolved = candidates[0].resolve()
    for candidate in candidates:
        if candidate.exists():
            resolved = candidate.resolve()
            break
    try:
        resolved.relative_to(input_root)
    except ValueError as exc:
        raise PreparationError(
            "path_outside_input", f"Refusing material outside declared input root: {resolved}", str(resolved)
        ) from exc
    return resolved


def safe_artifact_path(output_root: Path, name: str) -> Path:
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts or not name.strip():
        raise PreparationError("unsafe_artifact_path", f"Artifact must be a safe relative path: {name}", name)
    target = (output_root / relative).resolve()
    try:
        target.relative_to(output_root.resolve())
    except ValueError as exc:
        raise PreparationError("unsafe_artifact_path", f"Artifact escapes output root: {name}", name) from exc
    return target


def declared_materials(case: dict[str, Any], case_dir: Path, input_root: Path) -> list[dict[str, Any]]:
    raw_materials = case.get("materials", [])
    if not isinstance(raw_materials, list):
        return [{"declared": raw_materials, "status": "invalid_materials_field"}]
    inventory: list[dict[str, Any]] = []
    for item in raw_materials:
        value = item if isinstance(item, str) else item.get("path") or item.get("file") if isinstance(item, dict) else None
        if not isinstance(value, str):
            inventory.append({"declared": item, "status": "unresolved_material_record"})
            continue
        try:
            path = resolve_under_input(value, case_dir, input_root)
            inventory.append({
                "declared": value,
                "path": str(path),
                "status": "available" if path.is_file() else "missing",
                "bytes": path.stat().st_size if path.is_file() else None,
            })
        except PreparationError as exc:
            inventory.append({"declared": value, "status": exc.code, "error": exc.message})
    return inventory


def uncertainty_records(fields: set[str], item_type: str | None) -> list[Any]:
    descriptions = [
        ("U-CONTRACT-PLACEHOLDERS", "missing_material",
         "Output-contract fields currently contain typed placeholders, not scientific results; analysis is incomplete.",
         sorted(fields), False),
    ]
    if item_type == "string":
        return [f"{identifier}: {description}" for identifier, _, description, _, _ in descriptions]
    return [
        {
            "uncertainty_id": identifier,
            "kind": kind,
            "description": description,
            "affected_ids": affected,
            "needs_author": needs_author,
        }
        for identifier, kind, description, affected, needs_author in descriptions
    ]


def change_record(text: str, evidence_ids: list[str], item_type: str | None) -> Any:
    if item_type == "string":
        return text
    return {
        "artifact": "result.json",
        "locator": "root",
        "before": "",
        "after": text,
        "reason": "Initialize an honest partial result before analysis; no scientific claim is made.",
        "evidence_ids": evidence_ids,
    }


def run(args: argparse.Namespace) -> dict[str, Any]:
    case_path = args.case.resolve()
    work_dir = args.work_dir.resolve()
    output_dir = args.output_dir.resolve()
    if work_dir == output_dir:
        raise PreparationError("mixed_work_output", "Work and output directories must differ")
    case = require_object(load_json(case_path), "case.json")
    case_id = case.get("case_id")
    if not isinstance(case_id, str) or not case_id.strip():
        raise PreparationError("missing_case_id", "Actual case.json must contain a non-empty case_id", str(case_path))
    input_root = args.input_root.resolve() if args.input_root else case_path.parent.resolve()
    for destination in (work_dir, output_dir):
        try:
            destination.relative_to(input_root)
        except ValueError:
            pass
        else:
            raise PreparationError("output_inside_input", "Work/output directories must be outside the read-only input root", str(destination))
    if input_root != case_path.parent.resolve():
        try:
            case_path.relative_to(input_root)
        except ValueError as exc:
            raise PreparationError("case_outside_input", "case.json must be inside --input-root", str(case_path)) from exc

    result_path = output_dir / "result.json"
    ledger_path = work_dir / "evidence_ledger.json"
    preparation_path = work_dir / "preparation_report.json"
    for path in (result_path, ledger_path, preparation_path):
        if path.exists():
            raise PreparationError("refuse_overwrite", f"Refusing to overwrite existing file: {path}", str(path))

    fields, properties, closed = contract_shape(case.get("output_contract"))
    conflicts = sorted(MANDATORY_RUNTIME_FIELDS - fields) if closed else []
    result = {field: placeholder(properties.get(field, {})) for field in sorted(fields)}
    result["case_id"] = case_id
    result["status"] = "partial"
    result["sources"] = []
    uncertainty_schema = properties.get("uncertainties", {})
    uncertainty_item_type = uncertainty_schema.get("items", {}).get("type") if isinstance(uncertainty_schema, dict) else None
    result["uncertainties"] = uncertainty_records(fields, uncertainty_item_type)
    change_schema = properties.get("change_records", {})
    change_item_type = change_schema.get("items", {}).get("type") if isinstance(change_schema, dict) else None
    result["change_records"] = [change_record("Initialized partial result and empty evidence ledger.", [], change_item_type)]

    inventory = declared_materials(case, case_path.parent, input_root)
    material_issues = [
        item for item in inventory
        if isinstance(item, dict) and item.get("status") not in {"available"}
    ]
    for index, item in enumerate(material_issues, start=1):
        identifier = f"U-MATERIAL-{index}"
        declared = str(item.get("declared", "unknown"))
        description = f"Declared material is not currently readable: {declared}; status={item.get('status')}."
        if uncertainty_item_type == "string":
            result["uncertainties"].append(f"{identifier}: {description}")
        else:
            result["uncertainties"].append({
                "uncertainty_id": identifier,
                "kind": "missing_material",
                "description": description,
                "affected_ids": [declared],
                "needs_author": True,
            })
    if not fields:
        description = "Actual case.json has no inferable output_contract fields; exact output compliance requires clarification."
        if uncertainty_item_type == "string":
            result["uncertainties"].append("U-CONTRACT-MISSING: " + description)
        else:
            result["uncertainties"].append({
                "uncertainty_id": "U-CONTRACT-MISSING",
                "kind": "format_unknown",
                "description": description,
                "affected_ids": ["output_contract"],
                "needs_author": True,
            })
    ledger = {
        "schema_version": "eg-irw-ledger/v1",
        "case_id": case_id,
        "sources": [],
        "evidence": [],
        "themes": [],
        "gaps": [],
        "contributions": [],
        "claims": [],
        "citation_audits": [],
        "uncertainties": [],
        "change_records": [],
    }

    copied: list[str] = []
    initialized_empty: list[str] = []
    editable_sources = args.editable_source or []
    if args.artifact_name and len(editable_sources) != 1:
        raise PreparationError("invalid_artifact_mapping", "--artifact-name requires exactly one --editable-source")
    if args.empty_artifact and editable_sources:
        raise PreparationError("invalid_artifact_mapping", "--empty-artifact is for generation without --editable-source")
    targets: list[tuple[Path, Path]] = []
    seen_targets: set[Path] = set()
    for index, value in enumerate(editable_sources):
        source = resolve_under_input(value, case_path.parent, input_root)
        if not source.is_file():
            raise PreparationError("missing_editable_source", f"Editable source is not a file: {source}", str(source))
        name = args.artifact_name or source.name
        target = safe_artifact_path(output_dir, name)
        relative_name = target.relative_to(output_dir).as_posix()
        if relative_name.casefold() in RESERVED_ROOT_ARTIFACTS:
            raise PreparationError("reserved_artifact_name", f"Editable target uses a reserved result/audit name: {relative_name}", str(target))
        if target in seen_targets or target.exists():
            raise PreparationError("refuse_overwrite", f"Editable target already exists or collides: {target}", str(target))
        seen_targets.add(target)
        targets.append((source, target))
    empty_targets: list[Path] = []
    if args.empty_artifact:
        target = safe_artifact_path(output_dir, args.empty_artifact)
        relative_name = target.relative_to(output_dir).as_posix()
        if relative_name.casefold() in RESERVED_ROOT_ARTIFACTS:
            raise PreparationError("reserved_artifact_name", f"Empty artifact uses a reserved result/audit name: {relative_name}", str(target))
        if target.exists():
            raise PreparationError("refuse_overwrite", f"Empty artifact target already exists: {target}", str(target))
        empty_targets.append(target)

    # All validation above occurs before writing or copying case artifacts.
    write_json(ledger_path, ledger)
    for source, target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.write_bytes(source.read_bytes())
        except (OSError, PermissionError) as exc:
            raise PreparationError("editable_copy_failed", str(exc), str(target)) from exc
        copied.append(str(target.relative_to(output_dir)).replace("\\", "/"))
    for target in empty_targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.write_text(
                "# Partial artifact\n\n"
                "Status: partial. No scientific content has been generated yet. "
                "See result.json for the current limits and uncertainties.\n",
                encoding="utf-8",
            )
        except (OSError, PermissionError) as exc:
            raise PreparationError("empty_artifact_failed", str(exc), str(target)) from exc
        initialized_empty.append(target.relative_to(output_dir).as_posix())
    if (copied or initialized_empty) and (not closed or "artifacts" in fields):
        result["artifacts"] = {
            "editable_sources": copied,
            "initialized_empty_artifacts": initialized_empty,
            "status": "partial",
        }
        if copied:
            result["change_records"].append(change_record("Copied editable source(s): " + ", ".join(copied), [], change_item_type))
        if initialized_empty:
            result["change_records"].append(change_record("Initialized empty partial artifact(s): " + ", ".join(initialized_empty), [], change_item_type))
    write_json(result_path, result)
    write_json(work_dir / "input_inventory.json", {
        "case_id": case_id,
        "case_path": str(case_path),
        "input_root": str(input_root),
        "materials": inventory,
        "copied_editable_sources": copied,
        "initialized_empty_artifacts": initialized_empty,
        "note": "Inventory only; availability does not imply that content has been read or analyzed.",
    })

    initial_audit = audit(ledger, result, case, output_dir)
    initial_audit_path = work_dir / "initial_contract_audit.json"
    write_json(initial_audit_path, initial_audit)
    if conflicts:
        initial_audit["contract_conflicts"] = conflicts
        write_json(initial_audit_path, initial_audit)
    report = {
        "schema_version": "eg-irw-preparation/v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "case_id": case_id,
        "status": "partial" if fields and not conflicts and not initial_audit["summary"]["errors"] else "error",
        "result": str(result_path),
        "ledger": str(ledger_path),
        "copied_editable_sources": copied,
        "initialized_empty_artifacts": initialized_empty,
        "output_contract_fields": sorted(fields),
        "missing_output_contract": not fields,
        "material_issue_count": len(material_issues),
        "closed_contract_conflicts": conflicts,
        "initial_audit": str(initial_audit_path),
        "initial_audit_status": initial_audit["status"],
        "network_used": False,
        "scientific_analysis_performed": False,
    }
    write_json(preparation_path, report)
    return report


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = StructuredArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, type=Path, help="Actual case.json")
    parser.add_argument("--work-dir", required=True, type=Path, help="Intermediate working directory")
    parser.add_argument("--output-dir", required=True, type=Path, help="Final editable output directory")
    parser.add_argument("--input-root", type=Path, help="Allowed input root; defaults to case.json directory")
    parser.add_argument(
        "--editable-source", action="append",
        help="Explicit editable input to copy, relative to case.json directory or current directory; repeatable",
    )
    parser.add_argument("--artifact-name", help="Safe output-relative target name for one editable source")
    parser.add_argument(
        "--empty-artifact",
        help="For generation without an editable source, initialize a safe output-relative partial artifact",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    try:
        report = run(args)
    except PreparationError as exc:
        error = {
            "schema_version": "eg-irw-preparation-error/v1",
            "status": "failed",
            "error": {"code": exc.code, "message": exc.message, "path": exc.path},
            "scientific_analysis_performed": False,
        }
        try:
            error_path = args.work_dir.resolve() / "preparation_error.json"
            write_json(error_path, error)
            error["error_report"] = str(error_path)
        except PreparationError:
            pass
        print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
        return 2
    except Exception as exc:
        # Preserve a structured failure artifact rather than exposing a bare traceback.
        error = {
            "schema_version": "eg-irw-preparation-error/v1",
            "status": "failed",
            "error": {"code": "internal_error", "message": f"{type(exc).__name__}: {exc}", "path": None},
            "scientific_analysis_performed": False,
        }
        try:
            error_path = args.work_dir.resolve() / "preparation_error.json"
            write_json(error_path, error)
            error["error_report"] = str(error_path)
        except PreparationError:
            pass
        print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps({
        "status": report["status"],
        "case_id": report["case_id"],
        "result": report["result"],
        "initial_audit_status": report["initial_audit_status"],
        "closed_contract_conflicts": report["closed_contract_conflicts"],
        "preparation_report": str(args.work_dir.resolve() / "preparation_report.json"),
    }, ensure_ascii=False))
    return 1 if report["status"] == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
