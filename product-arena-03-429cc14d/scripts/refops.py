#!/usr/bin/env python3
"""Deterministic, explainable offline reference operations.

Only strong duplicate evidence merges entries. Citation numbering follows actual
first appearance. GB/T 7714 output is generated only from supplied fields and is
accompanied by per-field and per-punctuation checks. No external verification is
performed or implied.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter


def norm(value) -> str:
    value = unicodedata.normalize("NFKC", str(value or "")).lower()
    return re.sub(r"\s+", " ", re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", value)).strip()


def author_signature(entry: dict, full: bool = True) -> tuple:
    authors = entry.get("authors") or []
    selected = authors if full else authors[:1]
    return tuple((norm(p.get("family")), norm(p.get("given"))) for p in selected if isinstance(p, dict))


def same_or_missing(a, b) -> bool:
    return not a or not b or a == b


def strong_duplicate_basis(a: dict, b: dict) -> dict | None:
    if a.get("doi") and b.get("doi") and a["doi"].casefold() == b["doi"].casefold():
        return {"criterion": "doi_exact", "evidence": a["doi"].casefold()}
    title_a, title_b = a.get("title_normalized") or norm(a.get("title")), b.get("title_normalized") or norm(b.get("title"))
    first_a, first_b = author_signature(a, False), author_signature(b, False)
    full_a, full_b = author_signature(a), author_signature(b)
    year_a, year_b = str(a.get("year") or ""), str(b.get("year") or "")
    journal_a, journal_b = a.get("journal_normalized") or norm(a.get("journal")), b.get("journal_normalized") or norm(b.get("journal"))
    volume_a, volume_b = str(a.get("volume") or ""), str(b.get("volume") or "")
    issue_a, issue_b = str(a.get("issue") or ""), str(b.get("issue") or "")
    pages_a, pages_b = str(a.get("pages") or ""), str(b.get("pages") or "")
    metadata_strong = all((full_a, full_b, year_a, year_b, journal_a, journal_b, volume_a, volume_b, pages_a, pages_b))
    if metadata_strong and full_a == full_b and year_a == year_b and journal_a == journal_b and volume_a == volume_b and pages_a == pages_b and same_or_missing(issue_a, issue_b):
        # This is the only route that may join different-language titles without a DOI.
        return {"criterion": "authors_year_journal_volume_pages_exact",
                "evidence": f"{year_a}|{journal_a}|{volume_a}|{issue_a}|{pages_a}",
                "title_script_difference_allowed": True}
    if title_a and title_a == title_b:
        if first_a and first_b and first_a != first_b:
            return None
        if year_a and year_b and year_a != year_b:
            return None
        if journal_a and journal_b and journal_a != journal_b:
            return None
        support = bool((first_a and first_a == first_b) or (year_a and year_a == year_b) or (journal_a and journal_a == journal_b))
        if support or (not first_a and not first_b and not year_a and not year_b and not journal_a and not journal_b):
            return {"criterion": "title_exact_with_supporting_or_absent_metadata", "evidence": title_a}
    triple = full_a and full_a == full_b and year_a and year_a == year_b and journal_a and journal_a == journal_b
    if triple and (same_or_missing(title_a, title_b) or not title_a or not title_b):
        return {"criterion": "full_authors_year_journal_exact_title_compatible",
                "evidence": f"{year_a}|{journal_a}"}
    if triple and volume_a and volume_a == volume_b and issue_a == issue_b and pages_a and pages_a == pages_b:
        return {"criterion": "full_authors_year_journal_volume_issue_pages_exact",
                "evidence": f"{year_a}|{journal_a}|{volume_a}|{issue_a}|{pages_a}"}
    return None


def merge_metadata(kept: dict, duplicate: dict) -> list[dict]:
    changes = []
    fields = ("title", "authors", "year", "journal", "volume", "issue", "pages", "doi", "url", "publisher", "address", "abstract")
    variants = kept.setdefault("merged_variants", [])
    variants.append({"id": duplicate["id"], "source_locator": duplicate.get("source_locator", ""),
                     "fields": {field: duplicate.get(field) for field in fields if duplicate.get(field)}})
    for field in fields:
        if not kept.get(field) and duplicate.get(field):
            kept[field] = duplicate[field]
            changes.append({"operation": "field_completed_from_duplicate", "kept_id": kept["id"],
                            "duplicate_id": duplicate["id"], "field": field})
    if not kept.get("title_normalized"):
        kept["title_normalized"] = norm(kept.get("title"))
    if not kept.get("journal_normalized"):
        kept["journal_normalized"] = norm(kept.get("journal"))
    return changes


def deduplicate(entries: list[dict]) -> dict:
    kept_entries: list[dict] = []
    alias, records, rejected, records_log = {}, [], [], []
    for original in entries:
        entry = dict(original)
        matches = []
        for index, kept in enumerate(kept_entries):
            basis = strong_duplicate_basis(kept, entry)
            if basis:
                matches.append((index, basis))
        if not matches:
            kept_entries.append(entry)
            alias[entry["id"]] = entry["id"]
            records_log.append({"operation": "entry_retained", "entry_id": entry["id"], "reason": "no strong duplicate match"})
            continue
        index, basis = matches[0]
        kept = kept_entries[index]
        records.append({"kept_id": kept["id"], "merged_ids": [entry["id"]], "basis": basis,
                        "reason": "deterministic strong match; source variants retained",
                        "note": "offline metadata comparison, not external existence verification"})
        alias[entry["id"]] = kept["id"]
        for change in merge_metadata(kept, entry):
            records_log.append(change)
        records_log.append({"operation": "entries_merged", "kept_id": kept["id"],
                            "merged_id": entry["id"], "basis": basis})
    for i, a in enumerate(entries):
        for b in entries[i + 1:]:
            if alias.get(a["id"]) == alias.get(b["id"]):
                continue
            ayj_a = bool(author_signature(a) and a.get("year") and a.get("journal_normalized"))
            ayj_b = bool(author_signature(b) and b.get("year") and b.get("journal_normalized"))
            if ayj_a and ayj_b and author_signature(a) == author_signature(b) and a["year"] == b["year"] and a["journal_normalized"] == b["journal_normalized"]:
                rejected.append({"ids": [a["id"], b["id"]], "decision": "not_merged",
                                 "reason": "author+year+journal alone is insufficient when titles and strong locator metadata differ; fuzzy/cross-language similarity is never sufficient"})
    return {"entries": kept_entries, "alias": alias, "dedup_records": records,
            "rejected_candidates": rejected, "change_records": records_log,
            "counts": {"input": len(entries), "kept": len(kept_entries), "merged": len(records)}}


TOKEN = re.compile(r"\[@([^\]]+)\]|\[\s*\d+(?:\s*[,，、\-–]\s*\d+)*\s*\]")


def numeric_refs(token: str) -> list[int]:
    body = token.strip()[1:-1].strip()
    refs = []
    for part in re.split(r"\s*[,，、]\s*", body):
        range_match = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", part)
        if range_match:
            start, end = map(int, range_match.groups())
            refs.extend(range(start, end + 1) if end >= start else [start])
        elif part.strip().isdigit():
            refs.append(int(part))
    return refs


def compact_numbers(numbers: list[int]) -> str:
    # Do not invent ranges: commas preserve one-to-one auditability.
    return "[" + ",".join(str(n) for n in numbers) + "]"


def renumber_text(text: str, original_entries: list[dict], kept_entries: list[dict], alias: dict) -> dict:
    old_map = {i: alias.get(entry["id"], entry["id"]) for i, entry in enumerate(original_entries, 1)}
    valid = {entry["id"] for entry in kept_entries}
    number_map, ordered, unresolved, changes = {}, [], [], []

    def resolve_token(match) -> str:
        token = match.group(0)
        if match.group(1) is not None:
            raw_ids = [part.strip().lstrip("@") for part in re.split(r"[;,]", match.group(1)) if part.strip()]
            ids = [alias.get(entry_id, entry_id) for entry_id in raw_ids]
        else:
            old_numbers = numeric_refs(token)
            ids = []
            for old in old_numbers:
                if old not in old_map:
                    unresolved.append({"token": token, "old_number": old, "reason": "original bibliography has no such number"})
                else:
                    ids.append(old_map[old])
        new_numbers = []
        for entry_id in ids:
            if entry_id not in valid:
                unresolved.append({"token": token, "entry_id": entry_id, "reason": "stable citation key is absent from the kept library"})
                continue
            if entry_id not in number_map:
                number_map[entry_id] = len(number_map) + 1
                ordered.append(entry_id)
            new_numbers.append(number_map[entry_id])
        new_numbers = list(dict.fromkeys(new_numbers))
        replacement = compact_numbers(new_numbers) if new_numbers else token
        changes.append({"operation": "citation_token_processed", "before": token, "after": replacement,
                        "character_start": match.start(), "entry_ids": ids})
        return replacement

    corrected = TOKEN.sub(resolve_token, text)
    return {"text": corrected, "ordered_ids": ordered, "number_map": number_map,
            "unresolved": unresolved, "change_records": changes,
            "continuous": list(number_map.values()) == list(range(1, len(number_map) + 1))}


def contains_chinese(entry: dict) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", str(entry.get("title", "")) + str(entry.get("journal", ""))))


def format_authors(entry: dict) -> str:
    people = entry.get("authors") or []
    names = [str(p.get("full") or p.get("family") or "").strip() for p in people if isinstance(p, dict)]
    names = [name for name in names if name]
    chinese = contains_chinese(entry)
    separator = "，" if chinese else ", "
    suffix = "，等" if chinese else ", et al"
    return separator.join(names[:3]) + (suffix if len(names) > 3 else "")


def format_gbt(entry: dict) -> tuple[str, list[dict], list[dict], list[dict]]:
    entry_type = entry.get("entry_type") or "misc"
    type_labels = {"article": "J", "book": "M", "conference": "C", "thesis": "D", "report": "R",
                   "standard": "S", "patent": "P", "web": "EB/OL", "preprint": "EB/OL", "dataset": "DS"}
    label = type_labels.get(entry_type, "Z")
    authors, title, journal = format_authors(entry), str(entry.get("title") or ""), str(entry.get("journal") or "")
    year, volume, issue, pages = (str(entry.get(k) or "") for k in ("year", "volume", "issue", "pages"))
    publisher, address, url = (str(entry.get(k) or "") for k in ("publisher", "address", "url"))
    required_map = {
        "article": ("authors", "title", "journal", "year"),
        "book": ("authors", "title", "year", "address", "publisher"),
        "conference": ("authors", "title", "journal", "year"),
        "thesis": ("authors", "title", "year", "address", "publisher"),
        "report": ("authors", "title", "year", "address", "publisher"),
        "web": ("title", "year", "url"), "preprint": ("title", "year"),
    }
    required = required_map.get(entry_type, ("title", "year"))
    values = {"authors": authors, "title": title, "journal": journal, "year": year,
              "volume": volume, "issue": issue, "pages": pages, "doi": entry.get("doi") or "",
              "address": address, "publisher": publisher, "url": url}
    field_checks, missing = [], []
    for field in ("authors", "title", "journal", "year", "volume", "issue", "pages", "publisher", "address", "doi", "url", "entry_type"):
        is_required = field in required or field == "entry_type"
        present = bool(values.get(field)) if field != "entry_type" else True
        field_checks.append({"field": field, "required": is_required, "status": "pass" if present else ("missing" if is_required else "not_supplied"),
                             "value": entry_type if field == "entry_type" else values.get(field, "")})
        if is_required and not present:
            missing.append({"field": field, "reason": "required GB/T 7714 source field was not supplied; no value was invented"})
    prefix = (authors + ". " if authors else "") + title + f"[{label}]"
    text = prefix
    punctuation_checks = [{"check": "document_type_after_title", "status": "pass" if f"[{label}]" in text else "fail", "expected": f"title[{label}]"}]
    if entry_type == "conference":
        text += ("//" + journal if journal else "")
        if address or publisher:
            text += ". " + address + (": " + publisher if publisher else "")
        if year:
            text += ", " + year
        if pages:
            text += ": " + pages
        punctuation_checks.append({"check": "conference_separator", "status": "pass" if not journal or "//" + journal in text else "fail", "expected": "[C]//proceedings"})
    elif entry_type in {"book", "thesis", "report"}:
        if address or publisher:
            text += ". " + address + (": " + publisher if publisher else "")
        if year:
            text += ", " + year
        if pages:
            text += ": " + pages
        punctuation_checks.append({"check": "place_publisher_colon", "status": "pass" if not address or not publisher or f"{address}: {publisher}" in text else "fail", "expected": "place: publisher"})
    elif entry_type in {"web", "preprint"}:
        if year:
            text += ". (" + year + ")"
        punctuation_checks.append({"check": "online_year_parentheses", "status": "pass" if not year or f". ({year})" in text else "fail", "expected": ". (year)"})
    else:
        if journal:
            text += ". " + journal
        if year:
            text += ", " + year
        if volume:
            text += ", " + volume
        if issue:
            text += "(" + issue + ")"
        if pages:
            text += ": " + pages
    text += "."
    if entry.get("doi"):
        text += " DOI:" + str(entry["doi"]) + "."
    elif url:
        text += " " + url + ("." if not url.endswith(".") else "")
    punctuation_checks.extend([
        {"check": "year_preceded_by_comma", "status": "pass" if entry_type in {"web", "preprint"} or not year or f", {year}" in text else "fail", "expected": ", year"},
        {"check": "issue_in_parentheses", "status": "pass" if not issue or f"({issue})" in text else "fail", "expected": "(issue)"},
        {"check": "pages_preceded_by_colon", "status": "pass" if not pages or f": {pages}" in text else "fail", "expected": ": pages"},
        {"check": "terminal_period", "status": "pass" if text.endswith(".") else "fail", "expected": "."},
        {"check": "doi_explicit_when_present", "status": "pass" if not entry.get("doi") or f"DOI:{entry['doi']}" in text else "fail", "expected": "DOI:value"},
    ])
    return text, field_checks, punctuation_checks, missing


def format_bibliography(entries: list[dict], ordered_ids: list[str]) -> dict:
    by_id = {entry["id"]: entry for entry in entries}
    ids = ordered_ids or [entry["id"] for entry in entries]
    output, all_missing, changes = [], [], []
    for index, entry_id in enumerate(ids, 1):
        entry = by_id[entry_id]
        formatted, fields, punctuation, missing = format_gbt(entry)
        number = index if ordered_ids else None
        rendered = f"[{number}] {formatted}" if number is not None else formatted
        output.append({**entry, "number": number, "formatted": rendered, "style": "GB/T 7714—2015",
                       "field_checks": fields, "punctuation_checks": punctuation, "missing_information": missing})
        all_missing.extend({"entry_id": entry_id, **item} for item in missing)
        changes.append({"operation": "gbt7714_entry_formatted", "entry_id": entry_id, "number": number,
                        "missing_required_fields": [x["field"] for x in missing],
                        "punctuation_failures": [x["check"] for x in punctuation if x["status"] == "fail"]})
    return {"entries": output, "missing_information": all_missing, "change_records": changes,
            "style": "gbt7714_2015_numeric" if ordered_ids else "gbt7714_2015_unnumbered"}


def consistency(text: str, kept_entries: list[dict], ordered_ids: list[str], unresolved: list[dict]) -> dict:
    final_numbers = []
    for match in re.finditer(r"\[\s*\d+(?:\s*[,，、\-–]\s*\d+)*\s*\]", text):
        final_numbers.extend(numeric_refs(match.group(0)))
    bibliography_numbers = list(range(1, len(ordered_ids) + 1))
    cited_set, bibliography_set = set(final_numbers), set(bibliography_numbers)
    uncited = [entry["id"] for entry in kept_entries if entry["id"] not in ordered_ids]
    issues = []
    if kept_entries and not ordered_ids:
        issues.append({"code": "no_citations_with_nonempty_library", "library_entries": len(kept_entries)})
    issues.extend({"code": "citation_without_bibliography_entry", "number": n} for n in sorted(cited_set - bibliography_set))
    issues.extend({"code": "bibliography_entry_not_cited", "number": n} for n in sorted(bibliography_set - cited_set))
    issues.extend({"code": "unresolved_citation", **item} for item in unresolved)
    if final_numbers and cited_set != bibliography_set:
        issues.append({"code": "bidirectional_sets_differ", "cited": sorted(cited_set), "bibliography": bibliography_numbers})
    if bibliography_numbers != sorted(bibliography_numbers) or bibliography_numbers != list(range(1, len(bibliography_numbers) + 1)):
        issues.append({"code": "noncontinuous_bibliography"})
    duplicate_markers = [n for n, count in Counter(final_numbers).items() if count > 1]
    return {"verdict": "pass" if not issues else "fail", "scope": "offline bidirectional numbering and metadata consistency only; no external existence verification and no automatic claim-to-conclusion validation",
            "checks": [{"name": "citation_to_bibliography", "status": "pass" if not cited_set - bibliography_set else "fail"},
                       {"name": "bibliography_to_citation", "status": "pass" if not bibliography_set - cited_set else "fail"},
                       {"name": "continuous_numbering", "status": "pass" if bibliography_numbers == list(range(1, len(ordered_ids) + 1)) else "fail"},
                       {"name": "unresolved_tokens", "status": "pass" if not unresolved else "fail"}],
            "cited_numbers": final_numbers, "bibliography_numbers": bibliography_numbers,
            "uncited_library_entries": uncited, "repeated_citation_numbers_are_allowed": duplicate_markers,
            "issues": issues,
            "change_records": [{"operation": "bidirectional_consistency_checked", "issues": len(issues), "uncited_entries": len(uncited)}]}


def process(entries: list[dict], manuscript: str) -> dict:
    dedup = deduplicate(entries)
    renumber = renumber_text(manuscript, entries, dedup["entries"], dedup["alias"])
    bibliography = format_bibliography(dedup["entries"], renumber["ordered_ids"])
    report = consistency(renumber["text"], dedup["entries"], renumber["ordered_ids"], renumber["unresolved"])
    return {"dedup": dedup, "renumber": renumber, "bibliography": bibliography, "consistency": report,
            "verification_scope": "offline_internal_only; no network request; DOI/title/authors/metadata not externally verified"}
