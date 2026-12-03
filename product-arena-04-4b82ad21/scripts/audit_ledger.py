#!/usr/bin/env python3
"""Deterministically audit an evidence-grounded Introduction/Related Work ledger.

This checker validates structure and cross-references. It cannot determine whether
natural-language evidence semantically supports a claim.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


ROOT_LISTS = (
    "sources", "evidence", "themes", "gaps", "contributions",
    "claims", "citation_audits", "uncertainties", "change_records",
)
CURRENT_METHOD_KINDS = {"current_method", "current_resource"}
CURRENT_RESULT_KINDS = {"current_result", "current_analysis"}
CURRENT_SOURCE_ROLES = {"current_paper", "task_material"}
EFFECT_PATTERN = re.compile(
    r"improv|outperform|increase|decrease|reduce[sd]?\b|faster|superior|"
    r"提升|提高|降低|减少|优于|超过|加速|显著|改善|增强",
    re.IGNORECASE,
)
PROSPECTIVE_PATTERN = re.compile(
    r"拟|计划|预期|有望|propos|plan|expect|will|aim", re.IGNORECASE
)
TASK_MODES = {
    "full_introduction", "related_work_only", "rewrite", "contribution_check",
    "citation_check", "targeted_edit", "custom",
}


class StructuredArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        print(json.dumps({
            "status": "error",
            "error": {"code": "invalid_arguments", "message": message},
        }, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)


class Issues:
    def __init__(self) -> None:
        self.items: list[dict[str, str]] = []

    def add(self, severity: str, code: str, path: str, message: str) -> None:
        self.items.append({
            "severity": severity,
            "code": code,
            "path": path,
            "message": message,
        })

    def error(self, code: str, path: str, message: str) -> None:
        self.add("error", code, path, message)

    def warning(self, code: str, path: str, message: str) -> None:
        self.add("warning", code, path, message)

    @property
    def errors(self) -> list[dict[str, str]]:
        return [item for item in self.items if item["severity"] == "error"]

    @property
    def warnings(self) -> list[dict[str, str]]:
        return [item for item in self.items if item["severity"] == "warning"]


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def canonical_sha256(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def atomic_write_json(path: Path, value: Any) -> None:
    """Replace a report atomically so a killed run cannot leave partial JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent,
            prefix=path.name + ".", suffix=".tmp", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def schema_violations(value: Any, schema: dict[str, Any], path: str) -> list[tuple[str, str, str]]:
    """Validate the small JSON-schema subset used by the runtime contract."""
    violations: list[tuple[str, str, str]] = []
    expected = schema.get("type")
    if isinstance(expected, (str, list)) and not matches_json_type(value, expected):
        violations.append(("output_field_type_mismatch", path, f"expected {expected}"))
        return violations
    if "const" in schema and value != schema["const"]:
        violations.append(("output_field_const_mismatch", path, "value differs from const"))
    enum = schema.get("enum")
    if isinstance(enum, list) and enum and value not in enum:
        violations.append(("output_field_enum_mismatch", path, "value is not in enum"))
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            violations.extend(schema_violations(item, schema["items"], f"{path}[{index}]"))
    if isinstance(value, dict):
        required = schema.get("required")
        if isinstance(required, list):
            for name in required:
                if isinstance(name, str) and name not in value:
                    violations.append(("output_object_required_missing", f"{path}.{name}", "required object field missing"))
        properties = schema.get("properties")
        if isinstance(properties, dict):
            for name, nested in properties.items():
                if name in value and isinstance(nested, dict):
                    violations.extend(schema_violations(value[name], nested, f"{path}.{name}"))
    return violations


def string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item.strip()]


def dict_list(root: dict[str, Any], key: str, issues: Issues) -> list[dict[str, Any]]:
    value = root.get(key)
    if not isinstance(value, list):
        issues.error("missing_or_invalid_array", key, f"{key} must be an array")
        return []
    result: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        if isinstance(item, dict):
            result.append(item)
        else:
            issues.error("invalid_record", f"{key}[{index}]", "record must be an object")
    return result


def index_records(
    records: Iterable[dict[str, Any]], id_field: str, label: str, issues: Issues
) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for position, record in enumerate(records):
        path = f"{label}[{position}]"
        identifier = record.get(id_field)
        if not isinstance(identifier, str) or not identifier.strip():
            issues.error("missing_id", f"{path}.{id_field}", "non-empty ID required")
            continue
        if identifier in indexed:
            issues.error("duplicate_id", f"{path}.{id_field}", f"duplicate ID {identifier}")
            continue
        indexed[identifier] = record
    return indexed


def nonempty(record: dict[str, Any], field: str) -> bool:
    value = record.get(field)
    if isinstance(value, str):
        return bool(value.strip())
    return value is not None and value != [] and value != {}


def normalized_source_text(value: Any) -> str:
    """NFKC plus whitespace folding for literal quote checks; never matches empty text."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value))).strip()


def check_refs(
    values: Any,
    valid: dict[str, Any],
    path: str,
    issues: Issues,
    code: str = "broken_reference",
) -> list[str]:
    if not isinstance(values, list):
        issues.error("invalid_reference_array", path, "reference list must be an array")
        return []
    refs: list[str] = []
    for index, item in enumerate(values):
        if not isinstance(item, str) or not item.strip():
            issues.error("invalid_reference_item", f"{path}[{index}]", "each reference must be a non-empty string ID")
            continue
        refs.append(item)
        if item not in valid:
            issues.error(code, f"{path}[{index}]", f"unknown ID {item}")
    return refs


def record_required(
    record: dict[str, Any], fields: Iterable[str], path: str, issues: Issues
) -> None:
    for field in fields:
        if not nonempty(record, field):
            issues.error("missing_required_content", f"{path}.{field}", "non-empty value required")


def contract_requirements(contract: Any) -> tuple[set[str], dict[str, Any]]:
    """Return expected fields and simple property schemas from common contract forms."""
    if isinstance(contract, list):
        fields: set[str] = set()
        properties: dict[str, Any] = {}
        for item in contract:
            if isinstance(item, str):
                fields.add(item)
            elif isinstance(item, dict):
                name = item.get("name") or item.get("key") or item.get("field")
                if isinstance(name, str):
                    fields.add(name)
                    properties[name] = item.get("schema") if isinstance(item.get("schema"), dict) else item
        return fields, properties
    if not isinstance(contract, dict):
        return set(), {}
    if isinstance(contract.get("properties"), dict):
        properties = contract["properties"]
        # The task asks for all original contract fields, not only the required subset.
        return set(properties), properties
    if isinstance(contract.get("fields"), list):
        return contract_requirements(contract["fields"])
    metadata_keys = {
        "title", "description", "type", "required", "additionalProperties",
        "$schema", "definitions", "$defs", "examples",
    }
    fields = {key for key in contract if key not in metadata_keys}
    schemas = {key: value for key, value in contract.items() if isinstance(value, dict)}
    return fields, schemas


def matches_json_type(value: Any, expected: Any) -> bool:
    if isinstance(expected, list):
        return any(matches_json_type(value, candidate) for candidate in expected if isinstance(candidate, str))
    if not isinstance(expected, str):
        return True
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


def audit(
    ledger: dict[str, Any],
    result: dict[str, Any] | None,
    case: dict[str, Any] | None,
    artifact_root: Path | None,
    source_root: Path | None = None,
) -> dict[str, Any]:
    issues = Issues()
    if ledger.get("schema_version") != "eg-irw-ledger/v1":
        issues.error(
            "unsupported_schema", "schema_version",
            "expected eg-irw-ledger/v1",
        )
    case_id = ledger.get("case_id")
    if not isinstance(case_id, str) or not case_id.strip():
        issues.error("missing_case_id", "case_id", "original case_id required")

    task_mode = ledger.get("task_mode", "full_introduction")
    if not isinstance(task_mode, str) or task_mode not in TASK_MODES:
        issues.error("invalid_task_mode", "task_mode", f"expected one of {sorted(TASK_MODES)}")
        task_mode = "custom"
    # Legacy ledgers retain the full-chain bridge. Scoped tasks opt out explicitly;
    # every supported gap must still depend on a final comparison over all its premises.
    require_gap_contribution_bridge = task_mode in {"full_introduction", "custom"}

    arrays = {key: dict_list(ledger, key, issues) for key in ROOT_LISTS}
    sources = index_records(arrays["sources"], "source_id", "sources", issues)
    evidence = index_records(arrays["evidence"], "evidence_id", "evidence", issues)
    themes = index_records(arrays["themes"], "theme_id", "themes", issues)
    gaps = index_records(arrays["gaps"], "gap_id", "gaps", issues)
    contributions = index_records(
        arrays["contributions"], "contribution_id", "contributions", issues
    )
    claims = index_records(arrays["claims"], "claim_id", "claims", issues)
    citation_audits = index_records(
        arrays["citation_audits"], "source_id", "citation_audits", issues
    )
    index_records(arrays["uncertainties"], "uncertainty_id", "uncertainties", issues)

    valid_source_roles = {"literature", "current_paper", "task_material", "external_resource"}
    valid_depths = {"full_text", "partial_text", "abstract_only", "metadata_only", "not_accessed"}
    valid_metadata = {"verified", "provided_unverified", "not_checked", "conflict", "check_failed"}
    for source_id, source in sources.items():
        path = f"sources[{source_id}]"
        role = source.get("role")
        if role not in valid_source_roles:
            issues.error("invalid_source_role", f"{path}.role", str(role))
        if source.get("reading_depth") not in valid_depths:
            issues.error("invalid_reading_depth", f"{path}.reading_depth", "controlled value required")
        if source.get("metadata_status") not in valid_metadata:
            issues.error("invalid_metadata_status", f"{path}.metadata_status", "controlled value required")
        if not nonempty(source, "scope_note"):
            issues.warning("missing_scope_note", f"{path}.scope_note", "record actual access/version scope")

    valid_stances = {"explicit", "agent_inferred", "conflicting"}
    source_texts: dict[str, str] = {}
    source_quote_declared: list[str] = []
    source_quote_checked: list[str] = []
    source_quote_verified: list[str] = []
    resolved_source_root = source_root.resolve() if source_root is not None else None
    for evidence_id, item in evidence.items():
        path = f"evidence[{evidence_id}]"
        record_required(item, ("source_id", "locator", "observation", "kind", "stance"), path, issues)
        source_id = item.get("source_id")
        if source_id not in sources:
            issues.error("broken_reference", f"{path}.source_id", f"unknown source {source_id}")
        elif (
            sources[source_id].get("reading_depth") in {"metadata_only", "not_accessed"}
            and item.get("kind") != "bibliographic"
        ):
            issues.error(
                "evidence_exceeds_reading_depth", path,
                "metadata-only or inaccessible sources cannot support technical/scientific observations",
            )
        if item.get("stance") not in valid_stances:
            issues.error("invalid_stance", f"{path}.stance", "controlled value required")
        if item.get("stance") == "explicit" and not nonempty(item, "quote"):
            issues.warning(
                "missing_evidence_quote", f"{path}.quote",
                "explicit evidence should retain a short quote or structured field anchor",
            )
        text_path = item.get("text_path")
        if text_path is not None and resolved_source_root is None:
            issues.warning(
                "source_quote_check_requires_root", f"{path}.text_path",
                "pass --source-root to verify the quote against this extracted UTF-8 text",
            )
        if text_path is not None and resolved_source_root is not None:
            source_quote_declared.append(evidence_id)
            if not isinstance(text_path, str) or not text_path.strip():
                issues.error("invalid_source_text_path", f"{path}.text_path", "non-empty relative path required")
                continue
            candidate = (resolved_source_root / text_path).resolve()
            try:
                candidate.relative_to(resolved_source_root)
            except ValueError:
                issues.error("source_text_outside_root", f"{path}.text_path", "source text must stay under --source-root")
                continue
            if not candidate.is_file():
                issues.error("missing_source_text", f"{path}.text_path", "extracted UTF-8 source text does not exist")
                continue
            try:
                source_key = str(candidate)
                if source_key not in source_texts:
                    source_texts[source_key] = candidate.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError) as exc:
                issues.error("unreadable_source_text", f"{path}.text_path", str(exc))
                continue
            source_quote_checked.append(evidence_id)
            quote = normalized_source_text(item.get("quote", ""))
            if not quote:
                issues.error("source_quote_empty", f"{path}.quote", "a non-empty quote is required when text_path is supplied")
            elif quote not in normalized_source_text(source_texts[source_key]):
                issues.error(
                    "evidence_quote_not_in_source", f"{path}.quote",
                    "quote is not an NFKC/whitespace-normalized substring of the declared source text",
                )
            else:
                source_quote_verified.append(evidence_id)

    for theme_id, theme in themes.items():
        path = f"themes[{theme_id}]"
        record_required(theme, ("name", "classification_basis", "dimensions"), path, issues)
        member_ids = check_refs(theme.get("source_ids"), sources, f"{path}.source_ids", issues)
        for source_id in member_ids:
            if source_id in sources and sources[source_id].get("role") != "literature":
                issues.error("invalid_theme_member", f"{path}.source_ids", f"{source_id} is not literature")
        dimensions = string_list(theme.get("dimensions"))
        if len(dimensions) < 2:
            issues.warning("few_comparison_dimensions", f"{path}.dimensions", "at least two dimensions recommended")
        comparisons = theme.get("comparisons")
        if not isinstance(comparisons, list) or not comparisons:
            issues.error("missing_comparisons", f"{path}.comparisons", "a declared theme needs explicit comparisons")
            continue
        for index, comparison in enumerate(comparisons):
            cpath = f"{path}.comparisons[{index}]"
            if not isinstance(comparison, dict):
                issues.error("invalid_record", cpath, "comparison must be an object")
                continue
            record_required(comparison, ("dimension", "synthesis"), cpath, issues)
            evidence_ids = check_refs(
                comparison.get("evidence_ids"), evidence, f"{cpath}.evidence_ids", issues
            )
            compared_sources = {
                evidence[eid].get("source_id") for eid in evidence_ids if eid in evidence
            }
            if len(compared_sources) < 2 and len(member_ids) >= 2:
                issues.error(
                    "not_cross_source_comparison", f"{cpath}.evidence_ids",
                    "comparison must cite evidence from at least two theme sources",
                )
            if len(compared_sources) == 1 and len(member_ids) == 1:
                synthesis = str(comparison.get("synthesis", ""))
                if not re.search(r"无法|不能|单篇|cannot|single", synthesis, re.IGNORECASE):
                    issues.warning(
                        "single_source_comparison_scope", f"{cpath}.synthesis",
                        "single-source theme must state why cross-study comparison is impossible",
                    )
            for source_id in compared_sources:
                if source_id not in member_ids:
                    issues.error(
                        "comparison_outside_theme", f"{cpath}.evidence_ids",
                        f"evidence source {source_id} is not a theme member",
                    )
            if comparison.get("dimension") not in dimensions:
                issues.warning("undeclared_dimension", f"{cpath}.dimension", "add this dimension to dimensions")

    gap_links: dict[str, set[str]] = {}
    contribution_links: dict[str, set[str]] = {}
    valid_gap_types = {
        "shared_limitation", "uncovered_condition", "conflicting_findings", "unvalidated_assumption",
    }
    for gap_id, gap in gaps.items():
        path = f"gaps[{gap_id}]"
        record_required(gap, ("statement", "derivation_type", "status"), path, issues)
        gap_type = gap.get("derivation_type")
        status = gap.get("status")
        if gap_type not in valid_gap_types:
            issues.error("invalid_gap_type", f"{path}.derivation_type", str(gap_type))
        if status not in {"supported", "candidate", "rejected"}:
            issues.error("invalid_gap_status", f"{path}.status", str(status))
        premise_ids = check_refs(
            gap.get("premise_evidence_ids"), evidence, f"{path}.premise_evidence_ids", issues
        )
        premise_items = [evidence[eid] for eid in premise_ids if eid in evidence]
        premise_sources = {item.get("source_id") for item in premise_items}
        for item in premise_items:
            source = sources.get(item.get("source_id"), {})
            if source.get("role") != "literature":
                issues.error("invalid_gap_premise_source", f"{path}.premise_evidence_ids", "literature evidence required")
        comparison_claim_ids = check_refs(
            gap.get("depends_on_claim_ids", []), claims,
            f"{path}.depends_on_claim_ids", issues,
        )
        for claim_id in comparison_claim_ids:
            comparison_claim = claims.get(claim_id, {})
            if comparison_claim.get("origin") != "synthesis":
                issues.error(
                    "gap_dependency_not_comparison", f"{path}.depends_on_claim_ids",
                    f"{claim_id} must be a final synthesis/comparison claim",
                )
            claim_evidence = set(string_list(comparison_claim.get("evidence_ids")))
            missing_premises = sorted(set(premise_ids) - claim_evidence)
            if missing_premises:
                issues.error(
                    "gap_comparison_missing_premise", f"{path}.depends_on_claim_ids",
                    f"{claim_id} does not contain all gap premise evidence: {missing_premises}",
                )
        response_ids = check_refs(
            gap.get("response_contribution_ids"), contributions,
            f"{path}.response_contribution_ids", issues,
        )
        gap_links[gap_id] = set(response_ids)
        if status == "candidate" and not premise_ids:
            issues.warning("candidate_without_premise", f"{path}.premise_evidence_ids", "record why this is only a hypothesis")
        if status != "supported":
            continue
        record_required(
            gap,
            ("derivation", "scope", "search_basis", "challenge", "why_it_matters", "counterevidence_or_limits"),
            path,
            issues,
        )
        if not premise_ids:
            issues.error("unsupported_gap_without_evidence", f"{path}.premise_evidence_ids", "supported gap needs evidence")
        if not comparison_claim_ids:
            issues.error(
                "gap_without_comparison_claim", f"{path}.depends_on_claim_ids",
                "every supported gap must derive from a final comparison claim covering all its premises",
            )
        if premise_items and all(item.get("stance") == "agent_inferred" for item in premise_items):
            issues.error("inference_only_gap", f"{path}.premise_evidence_ids", "explicit evidence required")
        if gap_type in {"shared_limitation", "conflicting_findings"} and len(premise_sources) < 2:
            issues.error("insufficient_independent_gap_sources", f"{path}.premise_evidence_ids", "two literature sources required")
        if len(premise_sources) == 1:
            only_source = sources.get(next(iter(premise_sources)), {})
            if only_source.get("reading_depth") in {"abstract_only", "metadata_only", "not_accessed"}:
                issues.error(
                    "shallow_single_source_gap", f"{path}.premise_evidence_ids",
                    "single abstract/metadata source cannot establish a supported gap",
                )
        if require_gap_contribution_bridge and not response_ids:
            issues.error("gap_without_contribution", f"{path}.response_contribution_ids", "supported gap needs a response in full-introduction mode")

    valid_contribution_types = {"method", "empirical", "analysis", "dataset", "system", "resource", "other"}
    for contribution_id, contribution in contributions.items():
        path = f"contributions[{contribution_id}]"
        record_required(contribution, ("statement", "type", "status", "strength_limit"), path, issues)
        contribution_type = contribution.get("type")
        status = contribution.get("status")
        if contribution_type not in valid_contribution_types:
            issues.error("invalid_contribution_type", f"{path}.type", str(contribution_type))
        if status not in {"supported", "unsupported"}:
            issues.error("invalid_contribution_status", f"{path}.status", str(status))
        work_status = contribution.get("work_status")
        if work_status is not None and (
            not isinstance(work_status, str) or work_status not in {"completed", "planned"}
        ):
            issues.error("invalid_work_status", f"{path}.work_status", "expected completed or planned")
        if work_status == "planned" and not PROSPECTIVE_PATTERN.search(str(contribution.get("statement", ""))):
            issues.error(
                "planned_work_presented_as_completed", f"{path}.statement",
                "planned work must use explicit prospective wording; do not present it as an achieved result",
            )
        gap_ids = check_refs(contribution.get("gap_ids"), gaps, f"{path}.gap_ids", issues)
        contribution_links[contribution_id] = set(gap_ids)
        method_ids = check_refs(
            contribution.get("method_evidence_ids"), evidence, f"{path}.method_evidence_ids", issues
        )
        result_ids = check_refs(
            contribution.get("result_evidence_ids"), evidence, f"{path}.result_evidence_ids", issues
        )
        for evidence_id in method_ids + result_ids:
            item = evidence.get(evidence_id)
            if not item:
                continue
            source = sources.get(item.get("source_id"), {})
            if source.get("role") not in CURRENT_SOURCE_ROLES:
                issues.error(
                    "external_contribution_evidence", f"{path}.evidence_ids",
                    f"{evidence_id} does not come from current paper/task materials",
                )
        if status != "supported":
            continue
        if require_gap_contribution_bridge and not gap_ids:
            issues.error("contribution_without_gap", f"{path}.gap_ids", "supported contribution needs a gap in full-introduction mode")
        for gap_id in gap_ids:
            if gap_id in gaps and gaps[gap_id].get("status") != "supported":
                issues.error("contribution_links_unsupported_gap", f"{path}.gap_ids", f"{gap_id} is not supported")
        if contribution_type in {"method", "system", "dataset", "resource", "other"} and not method_ids:
            issues.error("missing_method_evidence", f"{path}.method_evidence_ids", "current-paper method evidence required")
        if contribution_type in {"empirical", "analysis"} and not result_ids:
            issues.error("missing_result_evidence", f"{path}.result_evidence_ids", "result/analysis evidence required")
        if not method_ids and not result_ids:
            issues.error("contribution_without_evidence", path, "at least one current-paper evidence record required")
        for evidence_id in method_ids:
            if evidence_id in evidence and evidence[evidence_id].get("kind") not in CURRENT_METHOD_KINDS:
                issues.error("invalid_method_evidence_kind", f"{path}.method_evidence_ids", evidence_id)
        for evidence_id in result_ids:
            if evidence_id in evidence and evidence[evidence_id].get("kind") not in CURRENT_RESULT_KINDS:
                issues.error("invalid_result_evidence_kind", f"{path}.result_evidence_ids", evidence_id)
        if work_status != "planned" and EFFECT_PATTERN.search(str(contribution.get("statement", ""))):
            has_actual_result = any(
                evidence_id in evidence and evidence[evidence_id].get("kind") == "current_result"
                for evidence_id in result_ids
            )
            if not has_actual_result:
                issues.error(
                    "effect_claim_without_result", f"{path}.result_evidence_ids",
                    "effect/performance wording requires current_result evidence",
                )

    for gap_id, responses in gap_links.items():
        for contribution_id in responses:
            if contribution_id in contribution_links and gap_id not in contribution_links[contribution_id]:
                issues.error(
                    "asymmetric_gap_contribution_link", f"gaps[{gap_id}].response_contribution_ids",
                    f"{contribution_id} does not link back to {gap_id}",
                )
    for contribution_id, linked_gaps in contribution_links.items():
        for gap_id in linked_gaps:
            if gap_id in gap_links and contribution_id not in gap_links[gap_id]:
                issues.error(
                    "asymmetric_contribution_gap_link", f"contributions[{contribution_id}].gap_ids",
                    f"{gap_id} does not link back to {contribution_id}",
                )

    artifact_texts: dict[str, str] = {}
    if artifact_root is not None:
        root = artifact_root.resolve()
        artifact_names = {
            str(claim.get("artifact")) for claim in claims.values() if claim.get("artifact")
        }
        for artifact_name in sorted(artifact_names):
            candidate = (root / artifact_name).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                issues.error("artifact_outside_root", f"artifacts[{artifact_name}]", "artifact must stay under --artifact-root")
                continue
            if not candidate.is_file():
                issues.error("missing_claim_artifact", f"artifacts[{artifact_name}]", "final editable artifact does not exist")
                continue
            try:
                artifact_texts[artifact_name] = candidate.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError) as exc:
                issues.error("unreadable_claim_artifact", f"artifacts[{artifact_name}]", str(exc))

    valid_origins = {"literature_fact", "user_fact", "synthesis", "agent_inference", "unresolved"}
    valid_support = {"direct", "partial", "conflicting", "inferred", "unsupported"}
    cited_sources: set[str] = set()
    for claim_id, claim in claims.items():
        path = f"claims[{claim_id}]"
        record_required(claim, ("artifact", "locator", "text", "origin", "support_status"), path, issues)
        origin = claim.get("origin")
        support = claim.get("support_status")
        if origin not in valid_origins:
            issues.error("invalid_claim_origin", f"{path}.origin", str(origin))
        if support not in valid_support:
            issues.error("invalid_support_status", f"{path}.support_status", str(support))
        evidence_ids = check_refs(claim.get("evidence_ids"), evidence, f"{path}.evidence_ids", issues)
        citation_ids = check_refs(
            claim.get("citation_source_ids"), sources, f"{path}.citation_source_ids", issues
        )
        cited_sources.update(citation_ids)
        evidence_sources = {
            evidence[eid].get("source_id") for eid in evidence_ids if eid in evidence
        }
        for source_id in citation_ids:
            if source_id not in evidence_sources:
                issues.error(
                    "citation_not_bound_to_evidence", f"{path}.citation_source_ids",
                    f"{source_id} is not among the claim's evidence sources",
                )
        artifact_name = str(claim.get("artifact", ""))
        if artifact_name in artifact_texts:
            normalize_ws = lambda value: re.sub(r"\s+", " ", str(value)).strip()
            if normalize_ws(claim.get("text", "")) not in normalize_ws(artifact_texts[artifact_name]):
                issues.error(
                    "claim_text_not_in_artifact", f"{path}.text",
                    "claim text is not an exact whitespace-normalized substring of the final artifact",
                )
        if origin in {"literature_fact", "user_fact", "synthesis"} and not evidence_ids:
            issues.error("factual_claim_without_evidence", f"{path}.evidence_ids", "evidence required")
        if origin == "agent_inference" and support == "direct":
            issues.error("inference_presented_as_fact", f"{path}.support_status", "use inferred, not direct")
        if support == "unsupported":
            issues.error("unsupported_final_claim", f"{path}.support_status", "revise or remove the final claim")
        if support in {"partial", "conflicting", "inferred"} or origin in {"agent_inference", "unresolved"}:
            issues.warning("claim_needs_visible_qualification", path, "retain qualification and author-confirmation status")
        if origin == "literature_fact" and not citation_ids:
            issues.warning("literature_claim_without_citation", f"{path}.citation_source_ids", "citation normally required")

    valid_existence = {"verified", "unverified", "not_checked", "conflict", "check_failed"}
    for source_id in sorted(cited_sources):
        if source_id not in citation_audits:
            issues.error(
                "missing_citation_audit", "citation_audits",
                f"cited source {source_id} has no existence/metadata/semantic audit",
            )
    for source_id, audit_record in citation_audits.items():
        path = f"citation_audits[{source_id}]"
        record_required(audit_record, ("existence_status", "metadata_status"), path, issues)
        if not isinstance(audit_record.get("checked_fields"), list):
            issues.error("invalid_checked_fields", f"{path}.checked_fields", "use an array; it may be empty when nothing was checked")
        if audit_record.get("metadata_status") not in valid_metadata:
            issues.error("invalid_citation_metadata_status", f"{path}.metadata_status", "controlled value required")
        if source_id not in sources:
            issues.error("broken_reference", f"{path}.source_id", f"unknown source {source_id}")
        if audit_record.get("existence_status") not in valid_existence:
            issues.error("invalid_existence_status", f"{path}.existence_status", "controlled value required")
        if not nonempty(audit_record, "checked_via"):
            issues.warning("missing_citation_check_route", f"{path}.checked_via", "record actual check route")
        semantic_ids = check_refs(
            audit_record.get("semantic_support_claim_ids"), claims,
            f"{path}.semantic_support_claim_ids", issues,
        )
        for claim_id in semantic_ids:
            cited = set(string_list(claims[claim_id].get("citation_source_ids")))
            if source_id not in cited:
                issues.error(
                    "semantic_audit_not_attached_to_claim", f"{path}.semantic_support_claim_ids",
                    f"{claim_id} does not cite {source_id}",
                )
    for claim_id, claim in claims.items():
        if claim.get("support_status") != "direct":
            continue
        for source_id in string_list(claim.get("citation_source_ids")):
            audit_record = citation_audits.get(source_id)
            if audit_record and claim_id not in string_list(audit_record.get("semantic_support_claim_ids")):
                issues.error(
                    "missing_semantic_support_link", f"citation_audits[{source_id}].semantic_support_claim_ids",
                    f"direct claim {claim_id} needs a semantic review link",
                )

    affected_uncertain_ids = {
        affected
        for record in arrays["uncertainties"]
        for affected in string_list(record.get("affected_ids"))
    }
    for uncertainty in arrays["uncertainties"]:
        record_required(
            uncertainty, ("kind", "description", "needs_author"),
            f"uncertainties[{uncertainty.get('uncertainty_id', '?')}]",
            issues,
        )
    for claim_id, claim in claims.items():
        if (
            claim.get("support_status") in {"partial", "conflicting", "inferred", "unsupported"}
            or claim.get("origin") in {"agent_inference", "unresolved"}
        ) and claim_id not in affected_uncertain_ids:
            issues.warning(
                "missing_claim_uncertainty", f"claims[{claim_id}]",
                "link this qualified claim from uncertainties.affected_ids",
            )

    for position, change in enumerate(arrays["change_records"]):
        path = f"change_records[{position}]"
        record_required(change, ("artifact", "locator", "after", "reason"), path, issues)
        if "before" not in change:
            issues.warning("missing_before_value", f"{path}.before", "use empty string for additions")
        check_refs(change.get("evidence_ids", []), evidence, f"{path}.evidence_ids", issues)

    if result is not None:
        if not isinstance(result.get("case_id"), str) or not result.get("case_id"):
            issues.error("missing_result_case_id", "result.case_id", "original case_id required")
        elif isinstance(case_id, str) and result.get("case_id") != case_id:
            issues.error("case_id_mismatch", "result.case_id", "result and ledger differ")
    if result is not None:
        for field in ("case_id", "status", "sources", "uncertainties", "change_records"):
            if field not in result:
                issues.error("missing_runtime_result_field", f"result.{field}", "runtime result field missing")
    if case is not None:
        original_case_id = case.get("case_id")
        if not isinstance(original_case_id, str) or not original_case_id:
            issues.error("missing_original_case_id", "case.case_id", "input case_id required")
        elif original_case_id != case_id:
            issues.error("original_case_id_mismatch", "case_id", "ledger does not preserve original case_id")
        contract = case.get("output_contract")
        required_fields, properties = contract_requirements(contract)
        if not required_fields:
            issues.warning("no_output_contract_fields", "case.output_contract", "no fields could be inferred")
        if result is not None:
            for field in sorted(required_fields):
                if field not in result:
                    issues.error("missing_output_contract_field", f"result.{field}", "original contract field missing")
                elif field in properties and isinstance(properties[field], dict):
                    for code, path, detail in schema_violations(result[field], properties[field], f"result.{field}"):
                        issues.error(code, path, detail)
            if contract_is_closed(case.get("output_contract")):
                runtime_fields = {"case_id", "status", "sources", "uncertainties", "change_records"}
                for field in sorted(runtime_fields - required_fields):
                    issues.error(
                        "runtime_contract_conflict", f"case.output_contract.{field}",
                        "closed output contract omits a mandatory runtime field; human/platform resolution required",
                    )
                allowed = required_fields | runtime_fields
                for field in sorted(set(result) - allowed):
                    issues.warning("undisclosed_extra_result_field", f"result.{field}", "contract sets additionalProperties=false")

    if result is not None and str(result.get("status", "")).lower() in {"complete", "completed", "success"}:
        if case is not None:
            for field in sorted(contract_required_fields(case.get("output_contract"))):
                if field in result and result[field] in ("", None):
                    issues.error("empty_required_field_at_complete", f"result.{field}", "required field is still empty")
        for field in ("sources", "change_records"):
            if not isinstance(result.get(field), list) or not result[field]:
                issues.error("empty_runtime_record_at_complete", f"result.{field}", "non-empty array required at completion")
        serialized = json.dumps(result, ensure_ascii=False)
        if "U-CONTRACT-PLACEHOLDERS" in serialized:
            issues.error("placeholder_at_complete", "result.uncertainties", "initial typed placeholders must be resolved or replaced")
        for field in ("sources", "evidence", "claims"):
            if not arrays[field]:
                issues.error("incomplete_evidence_chain_at_complete", field, f"complete result requires at least one {field} record")
        if issues.errors:
            issues.error("premature_complete_status", "result.status", "cannot be complete while audit errors remain")

    status = "error" if issues.errors else ("warning" if issues.warnings else "pass")
    return {
        "schema_version": "eg-irw-audit/v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "case_id": case_id,
        "task_mode": task_mode,
        "status": status,
        "scope": "Structural/cross-reference checks and optional literal source-quote lookup; source semantics require separate review.",
        "input_fingerprints": {
            "algorithm": "sha256",
            "normalization": "Canonical JSON for ledger/result/case; NFKC/whitespace for source quotes; decoded UTF-8 text for claim artifacts.",
            "ledger": canonical_sha256(ledger),
            "result": canonical_sha256(result) if result is not None else None,
            "case": canonical_sha256(case) if case is not None else None,
            "source_texts": {
                name: hashlib.sha256(text.encode("utf-8")).hexdigest()
                for name, text in source_texts.items()
            },
            "artifacts": {
                name: hashlib.sha256(text.encode("utf-8")).hexdigest()
                for name, text in artifact_texts.items()
            },
        },
        "summary": {
            "errors": len(issues.errors),
            "warnings": len(issues.warnings),
            **{key: len(arrays[key]) for key in ROOT_LISTS},
        },
        "source_quote_audit": {
            "enabled": source_root is not None,
            "declared": len(source_quote_declared),
            "checked": len(source_quote_checked),
            "verified": len(source_quote_verified),
            "evidence_ids": source_quote_verified,
        },
        "issues": issues.items,
    }


def contract_is_closed(contract: Any) -> bool:
    return isinstance(contract, dict) and contract.get("additionalProperties") is False


def contract_required_fields(contract: Any) -> set[str]:
    """Separate schema-required fields from fields that must merely be preserved."""
    if isinstance(contract, dict) and isinstance(contract.get("properties"), dict):
        required = contract.get("required")
        return {item for item in required if isinstance(item, str)} if isinstance(required, list) else set()
    if isinstance(contract, dict) and isinstance(contract.get("required"), list):
        return {item for item in contract["required"] if isinstance(item, str)}
    if isinstance(contract, dict) and isinstance(contract.get("fields"), list):
        return contract_required_fields(contract["fields"])
    if isinstance(contract, list):
        required: set[str] = set()
        for item in contract:
            if isinstance(item, str):
                required.add(item)
            elif isinstance(item, dict) and item.get("required", True):
                name = item.get("name") or item.get("key") or item.get("field")
                if isinstance(name, str):
                    required.add(name)
        return required
    return contract_requirements(contract)[0]


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = StructuredArgumentParser(description=__doc__)
    parser.add_argument("--ledger", required=True, type=Path, help="Input evidence ledger JSON")
    parser.add_argument("--output", required=True, type=Path, help="Audit report JSON to write")
    parser.add_argument("--result", type=Path, help="Optional final result.json to check")
    parser.add_argument("--case", type=Path, help="Optional original case.json with output_contract")
    parser.add_argument("--artifact-root", type=Path, help="Optional root used to verify claim artifact paths and exact text")
    parser.add_argument("--source-root", type=Path, help="Optional root for evidence.text_path UTF-8 quote verification")
    parser.add_argument("--strict", action="store_true", help="Return exit 1 for warnings too")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    input_paths = {
        args.ledger.resolve(),
        args.result.resolve() if args.result else None,
        args.case.resolve() if args.case else None,
    }
    output_path = args.output.resolve()
    can_write_report = output_path.suffix.lower() == ".json" and output_path not in input_paths
    try:
        if not can_write_report:
            raise ValueError("--output must be a separate .json report, not an input or artifact")
        # Read the ledger first so a report can never overwrite a declared artifact.
        ledger = load_json(args.ledger)
        if not isinstance(ledger, dict):
            raise ValueError("ledger root must be an object")
        if args.artifact_root:
            artifact_root = args.artifact_root.resolve()
            claims = ledger.get("claims")
            if isinstance(claims, list):
                for claim in claims:
                    if not isinstance(claim, dict) or not isinstance(claim.get("artifact"), str):
                        continue
                    if (artifact_root / claim["artifact"]).resolve() == output_path:
                        can_write_report = False
                        raise ValueError("--output must not overwrite a declared claim artifact")
        if args.source_root:
            source_root = args.source_root.resolve()
            evidence_records = ledger.get("evidence")
            if isinstance(evidence_records, list):
                for evidence_record in evidence_records:
                    if not isinstance(evidence_record, dict) or not isinstance(evidence_record.get("text_path"), str):
                        continue
                    if (source_root / evidence_record["text_path"]).resolve() == output_path:
                        can_write_report = False
                        raise ValueError("--output must not overwrite a declared evidence source text")
        # Invalidate any previous PASS only after all output collisions are excluded.
        atomic_write_json(args.output, {
            "schema_version": "eg-irw-audit/v1",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "status": "running",
            "scope": "A running or interrupted audit is not a current PASS.",
        })
        result = load_json(args.result) if args.result else None
        case = load_json(args.case) if args.case else None
        if result is not None and not isinstance(result, dict):
            raise ValueError("result root must be an object")
        if case is not None and not isinstance(case, dict):
            raise ValueError("case root must be an object")
        report = audit(ledger, result, case, args.artifact_root, args.source_root)
        atomic_write_json(args.output, report)
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        error_report = {
            "schema_version": "eg-irw-audit/v1",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "status": "error",
            "error": {"code": "input_error", "message": str(exc)},
        }
        if can_write_report:
            try:
                atomic_write_json(args.output, error_report)
            except OSError:
                pass
        print(json.dumps(error_report, ensure_ascii=False), file=sys.stderr)
        return 2

    print(
        f"AUDIT {report['status'].upper()}: "
        f"{report['summary']['errors']} error(s), {report['summary']['warnings']} warning(s); "
        f"report={args.output}"
    )
    if report["summary"]["errors"] or (args.strict and report["summary"]["warnings"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
