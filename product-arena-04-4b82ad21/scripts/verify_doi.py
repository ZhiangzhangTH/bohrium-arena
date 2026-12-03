#!/usr/bin/env python3
"""Check DOI registration and Crossref metadata without changing the ledger.

Network access happens only with --online. Registration and metadata checks do
not establish that a cited work supports any manuscript claim.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode
from urllib.request import Request, urlopen


DOI_PREFIX = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)
DOI_SYNTAX = re.compile(r"^10\.\d{4,9}/\S+$", re.IGNORECASE)
TRANSIENT_HTTP = {429, 500, 502, 503, 504}


class StructuredArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        print(json.dumps({
            "status": "error",
            "error": {"code": "invalid_arguments", "message": message},
        }, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)


def normalize_doi(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    stripped = DOI_PREFIX.sub("", value.strip())
    return unquote(stripped).strip().rstrip(".,;").lower()


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(value)).casefold()
    return " ".join(re.findall(r"[\w]+", decomposed, flags=re.UNICODE))


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def canonical_sha256(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def atomic_write_json(path: Path, value: Any) -> None:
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


def http_json(url: str, timeout: float, deadline: float | None = None) -> dict[str, Any]:
    headers = {
        "Accept": "application/json",
        "User-Agent": "evidence-grounded-irw/1.0 (DOI metadata audit)",
    }
    last_error = "request not attempted"
    for attempt in range(2):
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            return {"http_status": None, "error_code": "budget_exhausted", "error": "global DOI audit deadline exhausted"}
        request_timeout = timeout if remaining is None else min(timeout, remaining)
        request = Request(url, headers=headers)
        try:
            with urlopen(request, timeout=request_timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
                return {"http_status": response.status, "payload": payload}
        except HTTPError as exc:
            last_error = f"HTTP {exc.code}: {exc.reason}"
            if exc.code not in TRANSIENT_HTTP or attempt == 1:
                return {"http_status": exc.code, "error": last_error}
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            try:
                delay = min(5.0, max(0.0, float(retry_after))) if retry_after else 1.0
            except ValueError:
                delay = 1.0
            if deadline is not None:
                delay = min(delay, max(0.0, deadline - time.monotonic()))
            if delay:
                time.sleep(delay)
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt == 0:
                delay = 1.0
                if deadline is not None:
                    delay = min(delay, max(0.0, deadline - time.monotonic()))
                if delay:
                    time.sleep(delay)
    return {"http_status": None, "error": last_error}


def first_text(value: Any) -> str | None:
    if isinstance(value, list) and value and isinstance(value[0], str):
        return value[0]
    if isinstance(value, str):
        return value
    return None


def metadata_from_crossref(message: dict[str, Any]) -> dict[str, Any]:
    authors: list[str] = []
    family_names: list[str] = []
    for author in message.get("author") or []:
        if not isinstance(author, dict):
            continue
        full_name = " ".join(
            part for part in (author.get("given"), author.get("family"))
            if isinstance(part, str) and part.strip()
        ).strip()
        if not full_name and isinstance(author.get("name"), str):
            full_name = author["name"]
        if full_name:
            authors.append(full_name)
        if isinstance(author.get("family"), str) and author["family"].strip():
            family_names.append(author["family"])
    years: list[int] = []
    for field in ("published-print", "published-online", "published", "issued", "created"):
        container = message.get(field)
        if not isinstance(container, dict):
            continue
        parts = container.get("date-parts")
        if isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]:
            year = parts[0][0]
            if isinstance(year, int) and year not in years:
                years.append(year)
    return {
        "doi": normalize_doi(message.get("DOI")) or None,
        "title": first_text(message.get("title")),
        "authors": authors,
        "author_family_names": family_names,
        "years": years,
        "venue": first_text(message.get("container-title")),
        "volume": message.get("volume") if isinstance(message.get("volume"), str) else None,
        "issue": message.get("issue") if isinstance(message.get("issue"), str) else None,
        "pages": message.get("page") if isinstance(message.get("page"), str) else None,
        "type": message.get("type") if isinstance(message.get("type"), str) else None,
    }


def compare_text(provided: Any, returned: Any, threshold: float) -> dict[str, Any]:
    left, right = normalize_text(provided), normalize_text(returned)
    if not left or not right:
        return {"match": None, "reason": "insufficient_fields_for_comparison"}
    similarity = SequenceMatcher(None, left, right).ratio()
    return {
        "match": similarity >= threshold,
        "similarity": round(similarity, 4),
        "comparison": "normalized_text_heuristic",
    }


def compare_metadata(source: dict[str, Any], returned: dict[str, Any]) -> dict[str, Any]:
    comparisons: dict[str, Any] = {}
    if source.get("title") and returned.get("title"):
        comparisons["title"] = compare_text(source.get("title"), returned.get("title"), 0.92)
    if source.get("year") is not None and returned.get("years"):
        try:
            expected_year = int(str(source.get("year"))[:4])
            comparisons["year"] = {
                "match": expected_year in returned["years"],
                "provided": expected_year,
                "returned_candidates": returned["years"],
            }
        except ValueError:
            comparisons["year"] = {"match": None, "reason": "provided year is not a four-digit year"}
    if source.get("venue") and returned.get("venue"):
        comparisons["venue"] = compare_text(source.get("venue"), returned.get("venue"), 0.80)
    provided_authors = source.get("authors")
    returned_authors = returned.get("authors") or []
    if isinstance(provided_authors, list) and provided_authors and returned_authors:
        # Publisher supplies family names separately; name matching remains heuristic.
        family_names = returned.get("author_family_names") or []
        family = normalize_text(family_names[0]) if family_names else ""
        provided_joined = normalize_text(" ".join(str(item) for item in provided_authors))
        comparisons["authors"] = {
            "match": bool(family and family in provided_joined) if family else None,
            "comparison": "first returned family-name heuristic; manual review required",
            "returned_first_author": returned_authors[0],
        }
    return comparisons


def verify_source(
    source: dict[str, Any], online: bool, timeout: float, mailto: str | None,
    deadline: float | None = None, skip_code: str | None = None,
) -> dict[str, Any]:
    source_id = source.get("source_id") if isinstance(source.get("source_id"), str) else "<missing-source-id>"
    doi = normalize_doi(source.get("doi"))
    record: dict[str, Any] = {
        "source_id": source_id,
        "provided_doi": source.get("doi"),
        "normalized_doi": doi or None,
        "registration_status": "not_checked",
        "metadata_status": "not_checked",
        "semantic_support_status": "not_checked_by_this_tool",
        "issues": [],
    }
    if skip_code:
        record["issues"].append({
            "severity": "warning", "code": skip_code,
            "message": "This source was not checked because the configured DOI audit limit was reached.",
        })
        return record
    if not doi:
        record["issues"].append({
            "severity": "warning", "code": "no_doi",
            "message": "No provided DOI; verify identity through the actual paper or another primary record.",
        })
        return record
    if not DOI_SYNTAX.fullmatch(doi):
        record["registration_status"] = "invalid"
        record["issues"].append({"severity": "error", "code": "invalid_doi_syntax", "message": "DOI syntax is invalid."})
        return record
    if not online:
        record["issues"].append({
            "severity": "warning", "code": "offline_not_checked",
            "message": "Network verification was not requested; no authenticity claim is made.",
        })
        return record

    if deadline is not None and time.monotonic() >= deadline:
        record["issues"].append({
            "severity": "warning", "code": "budget_exhausted",
            "message": "The global DOI audit deadline was exhausted before this source could be checked.",
        })
        return record

    handle_url = f"https://doi.org/api/handles/{quote(doi, safe='/')}"
    handle_response = http_json(handle_url, timeout, deadline)
    record["handle_http_status"] = handle_response.get("http_status")
    if handle_response.get("error_code") == "budget_exhausted":
        record["issues"].append({
            "severity": "warning", "code": "budget_exhausted",
            "message": "The global DOI audit deadline expired during the registration check.",
        })
        return record
    payload = handle_response.get("payload")
    response_code = payload.get("responseCode") if isinstance(payload, dict) else None
    returned_handle = normalize_doi(payload.get("handle")) if isinstance(payload, dict) else ""
    if response_code == 100:
        record["registration_status"] = "not_registered"
        record["issues"].append({
            "severity": "error", "code": "doi_not_registered",
            "message": "DOI Handle API reports responseCode=100; this is not proof that the research work is absent.",
        })
        return record
    if response_code != 1 or returned_handle != doi:
        record["registration_status"] = "check_failed"
        record["issues"].append({
            "severity": "error", "code": "registration_check_failed",
            "message": handle_response.get("error") or "Handle response is inconclusive or identifies another DOI.",
        })
        return record
    record["registration_status"] = "registered"

    query = f"?{urlencode({'mailto': mailto})}" if mailto else ""
    crossref_url = f"https://api.crossref.org/works/{quote(doi, safe='')}{query}"
    crossref_response = http_json(crossref_url, timeout, deadline)
    record["crossref_http_status"] = crossref_response.get("http_status")
    if crossref_response.get("error_code") == "budget_exhausted":
        record["issues"].append({
            "severity": "warning", "code": "budget_exhausted",
            "message": "The global DOI audit deadline expired during the metadata check.",
        })
        return record
    crossref_payload = crossref_response.get("payload")
    message = crossref_payload.get("message") if isinstance(crossref_payload, dict) else None
    if not isinstance(message, dict):
        record["metadata_status"] = "unavailable"
        record["issues"].append({
            "severity": "warning", "code": "crossref_metadata_unavailable",
            "message": crossref_response.get("error") or "No Crossref work object; the DOI may use another registration agency.",
        })
        return record
    returned = metadata_from_crossref(message)
    record["returned_metadata"] = returned
    if returned.get("doi") != doi:
        record["metadata_status"] = "mismatch"
        record["issues"].append({
            "severity": "error", "code": "crossref_doi_mismatch",
            "message": "Crossref returned a different or missing DOI.",
        })
        return record
    comparisons = compare_metadata(source, returned)
    record["metadata_comparisons"] = comparisons
    mismatches = [
        field for field, comparison in comparisons.items()
        if isinstance(comparison, dict) and comparison.get("match") is False
    ]
    if mismatches:
        record["metadata_status"] = "retrieved_with_mismatch"
        record["issues"].append({
            "severity": "error", "code": "metadata_mismatch",
            "message": "Review differences in: " + ", ".join(sorted(mismatches)),
        })
    else:
        record["metadata_status"] = "retrieved"
        compared = [field for field, value in comparisons.items() if value.get("match") is True]
        if not compared:
            record["issues"].append({
                "severity": "warning", "code": "metadata_needs_manual_comparison",
                "message": "Metadata was retrieved, but too few supplied fields allowed automatic comparison.",
            })
    return record


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = StructuredArgumentParser(description=__doc__)
    parser.add_argument("--ledger", required=True, type=Path, help="Input evidence ledger JSON")
    parser.add_argument("--output", required=True, type=Path, help="Citation metadata report JSON")
    parser.add_argument("--online", action="store_true", help="Explicitly authorize DOI/Crossref network requests")
    parser.add_argument("--timeout", type=float, default=12.0, help="Per-request timeout in seconds (1-30)")
    parser.add_argument("--max-seconds", type=float, default=120.0, help="Global online audit budget in seconds (1-300)")
    parser.add_argument("--max-sources", type=int, default=32, help="Maximum sources processed in one run (1-1000)")
    parser.add_argument("--mailto", help="Optional contact for the Crossref polite pool; never required")
    parser.add_argument("--strict", action="store_true", help="Return exit 1 for warnings too")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    if not 1 <= args.timeout <= 30:
        print(json.dumps({
            "status": "error",
            "error": {"code": "invalid_timeout", "message": "--timeout must be between 1 and 30 seconds"},
        }, ensure_ascii=False), file=sys.stderr)
        return 2
    if not 1 <= args.max_seconds <= 300 or not 1 <= args.max_sources <= 1000:
        print(json.dumps({
            "status": "error",
            "error": {"code": "invalid_budget", "message": "--max-seconds must be 1-300 and --max-sources 1-1000"},
        }, ensure_ascii=False), file=sys.stderr)
        return 2
    started = time.monotonic()
    can_write_report = args.output.resolve() != args.ledger.resolve()
    try:
        if not can_write_report:
            raise ValueError("--output must differ from --ledger")
        atomic_write_json(args.output, {
            "schema_version": "eg-irw-doi-audit/v1",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "status": "running",
            "scope": "A running or interrupted audit is not a current verification result.",
        })
        ledger = load_json(args.ledger)
        if not isinstance(ledger, dict) or not isinstance(ledger.get("sources"), list):
            raise ValueError("ledger must be an object with a sources array")
        if any(not isinstance(item, dict) for item in ledger["sources"]):
            raise ValueError("every sources entry must be an object")
        sources = ledger["sources"]
        deadline = started + args.max_seconds if args.online else None
        records = []
        for index, source in enumerate(sources):
            skip_code = "source_limit_exceeded" if index >= args.max_sources else None
            if skip_code is None and deadline is not None and time.monotonic() >= deadline:
                skip_code = "budget_exhausted"
            records.append(verify_source(
                source, args.online, args.timeout, args.mailto, deadline, skip_code,
            ))
        issue_counts = Counter(
            issue["severity"]
            for record in records
            for issue in record["issues"]
        )
        network_used = any("handle_http_status" in record for record in records)
        limited = any(
            issue["code"] in {"budget_exhausted", "source_limit_exceeded"}
            for record in records for issue in record["issues"]
        )
        # Records themselves are authoritative; no special offline filtering is needed.
        if issue_counts["error"]:
            status = "error"
        elif limited:
            status = "partial"
        elif not args.online:
            status = "not_checked"
        elif issue_counts["warning"]:
            status = "warning"
        else:
            status = "complete"
        report = {
            "schema_version": "eg-irw-doi-audit/v1",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "case_id": ledger.get("case_id"),
            "status": status,
            "network_used": network_used,
            "network_authorized": bool(args.online),
            "ledger_canonical_sha256": canonical_sha256(ledger),
            "budget": {
                "max_seconds": args.max_seconds,
                "max_sources": args.max_sources,
                "elapsed_seconds": round(time.monotonic() - started, 6),
                "limited": limited,
            },
            "scope": "DOI Handle registration and available Crossref metadata only; no claim-support or retraction verification.",
            "providers": {
                "registration": "https://doi.org/api/handles/",
                "metadata": "https://api.crossref.org/works/",
            },
            "summary": {
                "sources": len(records),
                "errors": issue_counts["error"],
                "warnings": issue_counts["warning"],
                "registration_statuses": dict(Counter(record["registration_status"] for record in records)),
                "metadata_statuses": dict(Counter(record["metadata_status"] for record in records)),
            },
            "records": records,
        }
        atomic_write_json(args.output, report)
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        error_report = {
            "schema_version": "eg-irw-doi-audit/v1",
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
        f"DOI_AUDIT {status.upper()}: {issue_counts['error']} error(s), "
        f"{issue_counts['warning']} warning(s); network_used={network_used}; report={args.output}"
    )
    if issue_counts["error"] or (args.strict and issue_counts["warning"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
