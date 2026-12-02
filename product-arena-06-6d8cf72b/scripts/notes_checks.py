#!/usr/bin/env python3
"""Section bijection and verbatim evidence validation for structured notes.

Quotes preserve case, punctuation and hyphenation. Only whitespace may be
normalised; a supplied source_id is a constraint, not a hint that can be
silently replaced by a match elsewhere.
"""
from __future__ import annotations

import copy
import re

CARD_FIELDS = ("research_question", "data", "method", "conditions", "main_findings", "limitations")


def ws(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _records(blocks: list[dict], tables: list[dict]) -> list[dict]:
    out = []
    for b in blocks:
        out.append({"source_id": b.get("id"), "page": b.get("page"), "bbox": b.get("bbox"),
                    "kind": b.get("type") or "body", "section": b.get("section", ""),
                    "text": b.get("text", "")})
    for t in tables:
        text = "\n".join(str(t.get(k, "")) for k in ("caption", "markdown", "html"))
        text += "\n" + "\n".join(str(c.get("text", "")) for c in t.get("cells", []))
        out.append({"source_id": t.get("id"), "page": t.get("page"), "bbox": t.get("bbox"),
                    "kind": "table", "section": "", "text": text})
    return out


def verify_evidence(evidence, blocks: list[dict], tables: list[dict]) -> list[dict]:
    out = []
    records = _records(blocks, tables)
    for raw in evidence if isinstance(evidence, list) else []:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        quote = str(item.get("quote") or "")
        requested_id = str(item.get("source_id") or "").strip()
        candidates = [r for r in records if not requested_id or str(r["source_id"]) == requested_id]
        exact = next((r for r in candidates if quote and quote in r["text"]), None)
        fuzzy_ws = next((r for r in candidates if ws(quote) and ws(quote) in ws(r["text"])), None)
        hit = exact or fuzzy_ws
        if hit:
            item.update({k: v for k, v in hit.items() if k != "text"})
            item["verified"] = True
            item["match_type"] = "exact" if exact else "whitespace_normalized"
            item.pop("note", None)
        else:
            item["verified"] = False
            item["match_type"] = "none"
            if not quote.strip():
                item["note"] = "empty quote"
            elif len(ws(quote)) < 8:
                item["note"] = "quote is shorter than 8 characters; use a distinctive verbatim span"
            elif requested_id and not candidates:
                item["note"] = "source_id does not exist in parsed sources"
            elif requested_id:
                item["note"] = "quote is not verbatim text inside the supplied source_id"
            else:
                item["note"] = "quote not found with exact characters (only whitespace normalization is allowed)"
        if hit and len(ws(quote)) < 8:
            item["verified"] = False
            item["note"] = "quote is too short to be a reliable evidence anchor"
        out.append(item)
    return out


def align_sections(notes, sections: list[dict]) -> tuple[list[dict], list[dict]]:
    supplied = [dict(x) for x in notes if isinstance(x, dict)] if isinstance(notes, list) else []
    by_id: dict[str, list[dict]] = {}
    by_path: dict[str, list[dict]] = {}
    issues: list[dict] = []
    for i, note in enumerate(supplied):
        sid, path = str(note.get("section_id") or ""), ws(note.get("section"))
        if sid:
            by_id.setdefault(sid, []).append(note)
        if path:
            by_path.setdefault(path, []).append(note)
        if not sid and not path:
            issues.append({"code": "section_anchor_missing", "note_index": i})
    aligned = []
    used: set[int] = set()
    for order, sec in enumerate(sections, 1):
        sid, path = str(sec.get("id") or ""), ws(sec.get("path") or sec.get("title"))
        candidates = by_id.get(sid) or by_path.get(path) or []
        if len(candidates) > 1 or len(by_id.get(sid, [])) > 1 or len(by_path.get(path, [])) > 1:
            issues.append({"code": "duplicate_section_note", "section_id": sid, "section": path})
        if not candidates:
            issues.append({"code": "missing_section_note", "section_id": sid, "section": path})
            aligned.append({"id": f"s{order}", "section_id": sid, "section": path, "order": order,
                            "purpose": "", "method": "", "result": "", "conclusion": "", "evidence": [],
                            "completion": "missing"})
            continue
        note = candidates[0]
        used.add(id(note))
        original_sid, original_path = str(note.get("section_id") or ""), ws(note.get("section"))
        if original_sid and original_sid != sid:
            issues.append({"code": "section_id_mismatch", "section_id": sid, "supplied_section_id": original_sid})
        if original_path and original_path != path:
            issues.append({"code": "section_path_mismatch", "section_id": sid, "supplied_section": original_path})
        note.update({"id": note.get("id") or f"s{order}", "section_id": sid, "section": path, "order": order,
                     "completion": "agent_supplied"})
        aligned.append(note)
    valid_ids = {str(s.get("id") or "") for s in sections}
    valid_paths = {ws(s.get("path") or s.get("title")) for s in sections}
    for note in supplied:
        if id(note) in used:
            continue
        sid, path = str(note.get("section_id") or ""), ws(note.get("section"))
        if (sid and sid not in valid_ids) or (path and path not in valid_paths):
            issues.append({"code": "unexpected_section_note", "section_id": sid, "section": path})
    return aligned, issues


def _not_reported(value) -> bool:
    return isinstance(value, dict) and value.get("status") == "not_reported"


def validate_and_verify(section_notes, knowledge_points, paper_card, answers,
                        sections: list[dict], blocks: list[dict], tables: list[dict]):
    """Return verified deep copies, derived backlinks, issues and not-reported fields."""
    aligned, issues = align_sections(section_notes, sections)
    for note in aligned:
        note["evidence"] = verify_evidence(note.get("evidence"), blocks, tables)
        if note.get("completion") != "missing":
            if not any(ws(note.get(k)) for k in ("purpose", "method", "result", "conclusion")):
                issues.append({"code": "empty_section_note", "section_id": note.get("section_id")})
            if not note["evidence"]:
                issues.append({"code": "section_evidence_missing", "section_id": note.get("section_id")})
        issues += [{"code": "section_quote_invalid", "section_id": note.get("section_id"),
                    "quote": e.get("quote", ""), "note": e.get("note", "")}
                   for e in note["evidence"] if not e.get("verified")]
        issues += [{"code": "section_evidence_wrong_section", "section_id": note.get("section_id"),
                    "evidence_section": e.get("section", "")}
                   for e in note["evidence"] if e.get("verified") and e.get("section") and e.get("section") != note.get("section")]

    card = copy.deepcopy(paper_card) if isinstance(paper_card, dict) else {}
    card_evidence = card.get("evidence") if isinstance(card.get("evidence"), dict) else {}
    card["evidence"] = card_evidence
    not_reported = []
    for field in CARD_FIELDS:
        value = card.get(field)
        if value is None or value == "" or value == [] or value == {}:
            issues.append({"code": "paper_card_field_missing", "field": field})
            continue
        card_evidence[field] = verify_evidence(card_evidence.get(field), blocks, tables)
        if _not_reported(value):
            not_reported.append(field)
            if not ws(value.get("scope")):
                issues.append({"code": "not_reported_scope_missing", "field": field})
        elif not card_evidence[field]:
            issues.append({"code": "paper_card_evidence_missing", "field": field})
        issues += [{"code": "paper_card_quote_invalid", "field": field,
                    "quote": e.get("quote", ""), "note": e.get("note", "")}
                   for e in card_evidence[field] if not e.get("verified")]

    kps = copy.deepcopy(knowledge_points) if isinstance(knowledge_points, list) else []
    seen, seen_ids = set(), set()
    for i, kp in enumerate(kps, 1):
        if not isinstance(kp, dict):
            issues.append({"code": "knowledge_point_invalid", "index": i})
            continue
        kp["id"] = str(kp.get("id") or f"kp{i}")
        if kp["id"] in seen_ids:
            issues.append({"code": "duplicate_knowledge_point_id", "id": kp["id"]})
        seen_ids.add(kp["id"])
        if kp.get("type") not in ("concept", "variable", "method", "conclusion", "term"):
            issues.append({"code": "knowledge_point_type_invalid", "id": kp["id"]})
        kp["evidence"] = verify_evidence(kp.get("evidence"), blocks, tables)
        if not ws(kp.get("term")) or not ws(kp.get("statement")):
            issues.append({"code": "knowledge_point_required_text_missing", "id": kp["id"]})
        if not kp["evidence"]:
            issues.append({"code": "knowledge_point_evidence_missing", "id": kp["id"]})
        key = (ws(kp.get("term")).casefold(), ws(kp.get("statement")).casefold())
        if key in seen:
            issues.append({"code": "duplicate_knowledge_point", "id": kp["id"]})
        seen.add(key)
        issues += [{"code": "knowledge_point_quote_invalid", "id": kp["id"],
                    "quote": e.get("quote", ""), "note": e.get("note", "")}
                   for e in kp["evidence"] if not e.get("verified")]
    if not kps:
        issues.append({"code": "knowledge_points_missing"})

    verified_answers = []
    for i, raw in enumerate(answers if isinstance(answers, list) else [], 1):
        if not isinstance(raw, dict):
            continue
        a = dict(raw)
        a["evidence"] = verify_evidence(a.get("evidence"), blocks, tables)
        if not ws(a.get("answer")):
            issues.append({"code": "answer_missing", "index": i})
        if not a["evidence"]:
            issues.append({"code": "answer_evidence_missing", "index": i})
        issues += [{"code": "answer_quote_invalid", "index": i, "note": e.get("note", "")}
                   for e in a["evidence"] if not e.get("verified")]
        verified_answers.append(a)

    backlinks = []
    def collect(evidence, ref, kind):
        for e in evidence or []:
            backlinks.append({"note_ref": ref, "note_kind": kind, "source_id": e.get("source_id"),
                              "quote": e.get("quote", ""), "page": e.get("page"), "bbox": e.get("bbox"),
                              "kind": e.get("kind") or "unresolved", "section": e.get("section", ""),
                              "verified": bool(e.get("verified")), "match_type": e.get("match_type"),
                              "note": e.get("note", "")})
    for note in aligned:
        collect(note.get("evidence"), note.get("id"), "section_note")
    for field in CARD_FIELDS:
        collect(card["evidence"].get(field), f"paper_card.{field}", "paper_card")
    for kp in kps:
        if isinstance(kp, dict):
            collect(kp.get("evidence"), kp.get("id"), "knowledge_point")
    for i, a in enumerate(verified_answers, 1):
        collect(a.get("evidence"), f"answer_{i}", "answer")
    return aligned, kps, card, verified_answers, backlinks, issues, not_reported
