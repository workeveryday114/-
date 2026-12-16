"""Compatibility projection for the organizer's 9-key QA contract.

The fixed cases use a compact contract such as::

    answers, citations, supporting_passages, evidence_gaps, conflicts,
    index, versions, duplicates, status

This module derives those sections from the richer canonical result without
dropping the audit trail.  It is intentionally a projection: it never invents a
file, quote, version or conflict.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from common import (
    content_terms,
    json_dumps,
    sha256_text,
    truncate,
)
from contract import ALIASES, _key, contract_fields

STATUS_MAP = {
    "complete": "success",
    "partial": "partial",
    "empty": "insufficient_input",
    "error": "failed",
}

CONTRACT_STATUS = {"success", "partial", "insufficient_input", "failed"}


def contract_status(canonical: dict, has_documents: bool = True) -> str:
    internal = canonical.get("status")
    if internal == "complete":
        return "success"
    if internal == "partial":
        return "partial"
    if internal == "error":
        return "failed"
    if internal == "empty":
        return "insufficient_input" if not has_documents else "partial"
    return "partial"


def _doc_map(library: dict) -> dict[str, dict]:
    return {doc["doc_id"]: doc for doc in library.get("documents", [])}


def _doc_years(doc: dict) -> list[str]:
    years = []
    value = (doc.get("metadata_flat") or {}).get("year")
    if value not in (None, ""):
        years.append(str(value))
    for match in re.findall(r"\b(19\d{2}|20\d{2})\b", doc.get("name", "")):
        if match not in years:
            years.append(match)
    for match in re.findall(r"\b(19\d{2}|20\d{2})\b", str(doc.get("version_label") or "")):
        if match not in years:
            years.append(match)
    return years


def _year(doc: dict) -> str:
    years = _doc_years(doc)
    return years[0] if years else ""


def _version_label(doc: dict) -> str:
    return str(doc.get("version_label") or doc.get("version") or "")


def _textualize(record: dict, docs: dict[str, dict], text_map: dict) -> dict:
    """Give non-text evidence a real source span when one exists.

    Version/filename/hash/metadata claims are real, but the compact contract's
    ``citations`` array is expected to hold locatable passages.  When the
    underlying document has text, use its first (or value-containing) block as
    the quote while retaining the original structured value in extra fields.
    """
    source_type = record.get("source_type")
    if source_type in ("document_text", "admin_note", "version_note"):
        return record
    doc = docs.get(record.get("doc_id") or "")
    if not doc and record.get("path"):
        doc = next((item for item in docs.values()
                    if item.get("path") == record.get("path")), None)
    if not doc:
        return record
    payload = text_map.get(doc.get("doc_id") or "") or {}
    blocks = payload.get("blocks") or []
    if not blocks:
        return record
    value = record.get("value")
    selected = None
    if value not in (None, ""):
        needle = str(value)
        for block in blocks:
            if needle and needle in (block.get("text") or ""):
                selected = block
                break
    if not selected:
        selected = next((block for block in blocks if block.get("text")), None)
    if not selected:
        return record
    output = dict(record)
    output["original_source_type"] = source_type
    output["original_quote"] = record.get("quote")
    output["derived_value"] = value
    output["quote"] = selected.get("text")
    output["quote_full"] = selected.get("text")
    output["locator"] = dict(selected.get("locator") or {})
    output["quote_sha256"] = sha256_text(output["quote"])
    return output


def citations(canonical: dict, library: dict) -> list[dict]:
    docs = _doc_map(library)
    output = []
    for record in canonical.get("evidence", []):
        record = _textualize(record, docs, library.get("document_text", {}))
        locator = record.get("locator") or {}
        doc = docs.get(record.get("doc_id") or "", {})
        quote = record.get("quote") or ""
        output.append({
            "label": record.get("evidence_id"),
            "doc_id": record.get("doc_id"),
            "locator": locator,
            "confidence": record.get("confidence"),
            "derived_value": record.get("derived_value"),
            "original_quote": record.get("original_quote"),
            "quote_role": "document_anchor" if record.get("original_source_type") else "source",
            "evidence_id": record.get("evidence_id"),
            "question_id": record.get("question_id"),
            "file": record.get("path"),
            "section": locator.get("section"),
            "page": locator.get("page"),
            "line_start": locator.get("line_start"),
            "line_end": locator.get("line_end"),
            "char_start": locator.get("char_start"),
            "char_end": locator.get("char_end"),
            "quote": quote,
            "quote_sha256": sha256_text(quote),
            "version_label": record.get("version") or _version_label(doc),
            "version_year": _year(doc),
            "doc_sha256": record.get("doc_sha256"),
            "source_type": record.get("source_type"),
            "ocr": bool(record.get("ocr")),
        })
    return output


def supporting_passages(canonical: dict, library: dict) -> list[dict]:
    docs = _doc_map(library)
    evidence = {record["evidence_id"]: record for record in citations(canonical, library)}
    output = []
    for answer in canonical.get("answers", []):
        question = answer.get("question", "")
        terms = content_terms(question)
        rank = 0
        for eid in answer.get("citations", []):
            record = evidence.get(eid)
            if not record:
                continue
            rank += 1
            doc = docs.get(record.get("doc_id") or "", {})
            quote = record.get("quote") or ""
            locator = record.get("locator") or {}
            output.append({
                "rank": rank,
                "question_id": answer.get("question_id"),
                "file": record.get("file"),
                "section": locator.get("section"),
                "page": locator.get("page"),
                "line_start": locator.get("line_start"),
                "line_end": locator.get("line_end"),
                "char_start": locator.get("char_start"),
                "char_end": locator.get("char_end"),
                "quote_role": record.get("quote_role"),
                "quote": quote,
                "quote_sha256": sha256_text(quote),
                "score": round(10.0 * float(record.get("confidence") or 0.0), 3),
                "matched_terms": [term for term in terms if term.casefold() in quote.casefold()][:12],
                "citation": eid,
                "version_label": record.get("version_label") or _version_label(doc),
                "version_year": _year(doc),
            })
    return output


def evidence_gaps(canonical: dict) -> list[dict]:
    output = []
    for answer in canonical.get("answers", []):
        uncertainty = answer.get("uncertainty") or {}
        level = uncertainty.get("level")
        if level == "conflicting":
            # A conflict is not an evidence gap; it is listed in conflicts and
            # needs_human_confirmation instead.
            continue
        if not answer.get("abstained") and level == "sufficient":
            continue
        missing = uncertainty.get("missing") or []
        terms = []
        for item in missing:
            if isinstance(item, dict):
                terms.extend(str(term) for term in item.get("terms", []) or [])
        if not terms:
            terms = [term for term in content_terms(answer.get("question", ""))
                     if term not in (answer.get("answer") or "")]
        output.append({
            "question_id": answer.get("question_id"),
            "question": answer.get("question"),
            "reason": level,
            "missing_terms": list(dict.fromkeys(terms))[:20],
            "missing": missing,
            "searched_files": (answer.get("coverage") or {}).get("files_searched"),
            "answer": answer.get("answer"),
        })
    return output


def _conflict_positions(conflict: dict) -> tuple[dict, dict]:
    positions = conflict.get("positions") or []
    if len(positions) >= 2:
        left, right = positions[0], positions[1]
        return left, right
    left = conflict.get("left") or {}
    right = conflict.get("right") or {}
    return left, right


def conflicts(canonical: dict) -> list[dict]:
    output = []
    for answer in canonical.get("answers", []):
        for conflict in answer.get("conflicts", []) or []:
            left, right = _conflict_positions(conflict)
            output.append({
                "question_id": answer.get("question_id"),
                "quantity": conflict.get("field") or conflict.get("kind") or "value",
                "unit": conflict.get("unit") or "",
                "kind": conflict.get("kind"),
                "left": {
                    "file": left.get("file") or left.get("path"),
                    "quote": left.get("quote"),
                    "value": left.get("values") if left.get("values") is not None
                    else left.get("value"),
                },
                "right": {
                    "file": right.get("file") or right.get("path"),
                    "quote": right.get("quote"),
                    "value": right.get("values") if right.get("values") is not None
                    else right.get("value"),
                },
                "resolution": "not_decided",
                "note": conflict.get("note"),
            })
    return output


def index_records(library: dict) -> list[dict]:
    docs = _doc_map(library)
    text_map = library.get("document_text", {})
    output = []
    for record in library.get("files", []):
        if record.get("role") in ("control", "excluded"):
            continue
        doc = docs.get(record.get("doc_id") or "", {})
        payload = text_map.get(record.get("doc_id") or "") or {}
        text = payload.get("text", "")
        locators = [block.get("locator") or {} for block in payload.get("blocks", [])]
        line_count = max((int(locator.get("line_end") or 0) for locator in locators), default=0)
        if not line_count and text:
            line_count = text.count("\n") + 1
        years = []
        year = _year(doc)
        if year:
            years.append(year)
        for match in re.findall(r"\b(19\d{2}|20\d{2})\b", record.get("name", "")):
            if match not in years:
                years.append(match)
        output.append({
            "file": record.get("path"),
            "ext": record.get("ext"),
            "bytes": record.get("size"),
            "sha256": record.get("sha256"),
            "hash_scope": "full" if record.get("sha256") else "none",
            "chars": record.get("chars") or len(text),
            "line_count": line_count,
            "title": doc.get("title") or record.get("name"),
            "years": years,
            "version_label": record.get("version_label") or "",
            "extractor": (record.get("ext") or "").lstrip(".") or "text",
            "encoding": record.get("encoding") or "utf-8",
            "readable": bool(record.get("readable")),
            "read_error": record.get("read_error"),
            "permissions": {
                "readable": bool(record.get("readable")),
                "mode": record.get("mode"),
                "scope": record.get("permission_scope"),
            },
            "duplicate": bool(record.get("duplicate_of")),
            "duplicate_of": record.get("duplicate_of"),
            "symlink": bool(record.get("symlink")),
            "text_status": record.get("text_status"),
            "role": record.get("role"),
        })
    return output


def version_groups(library: dict) -> list[dict]:
    docs = _doc_map(library)
    output = []
    for chain in library.get("version_chains", []):
        members = []
        for doc_id in chain.get("members", []):
            doc = docs.get(doc_id)
            if not doc:
                continue
            members.append({
                "file": doc.get("path"),
                "sha256": doc.get("sha256"),
                "chars": doc.get("chars"),
                "years": _doc_years(doc),
                "version_label": _version_label(doc),
                "title": doc.get("title"),
            })
        first_path = members[0]["file"] if members else ""
        parent = str(Path(first_path).parent.as_posix()) if first_path else ""
        stem = re.sub(r"\.[A-Za-z0-9]{1,8}$", "", Path(first_path).name).casefold()
        stem = re.sub(r"(?:19|20)\d{2}", " ", stem)
        stem = re.sub(r"(?i)v\d+|revision|revised|final|draft|copy|backup", " ", stem)
        token = next((part for part in re.split(r"[^a-z0-9]+", stem) if len(part) >= 3), "")
        group = f"{parent}/{token}" if parent and token else (chain.get("family") or chain.get("chain_id"))
        output.append({
            "group": group,
            "chain_id": chain.get("chain_id"),
            "members": members,
            "distinct_content": len({member.get("sha256") for member in members}) > 1,
            "current": chain.get("current_path"),
            "note": "Version grouping uses explicit notes, filenames and metadata; "
                    "differences are reported separately in version_chains.",
        })
    return output


def duplicate_files(library: dict) -> list[dict]:
    docs = {doc["path"]: doc for doc in library.get("documents", [])}
    output = []
    for group in (library.get("duplicates") or {}).get("groups", []):
        if group.get("kind") == "near_duplicate_unmerged":
            continue
        canonical = group.get("canonical_path")
        for member in group.get("members", []):
            if member == canonical:
                continue
            doc = docs.get(member) or {}
            output.append({
                "file": member,
                "duplicate_of": canonical,
                "sha256": doc.get("sha256") or group.get("sha256"),
                "retained_for_provenance": bool(group.get("retained_for_provenance")),
                "bytes": doc.get("size"),
                "scope": "full" if group.get("kind") == "exact_sha256" else "extracted_text",
                "kind": group.get("kind"),
                "group_id": group.get("group_id"),
            })
    return output


def skipped(library: dict) -> list[dict]:
    output = []
    for record in library.get("files", []):
        reason = None
        if not record.get("readable"):
            reason = record.get("read_error") or "permission_denied"
        elif record.get("text_status") in ("no_text_layer", "denied", "unsupported_binary"):
            reason = record.get("text_status")
        if reason:
            output.append({
                "file": record.get("path"),
                "reason": reason,
                "role": record.get("role"),
                "bytes": record.get("size"),
            })
    return output


def needs_human_confirmation(canonical: dict, library: dict) -> list[dict]:
    output = []
    for conflict in conflicts(canonical):
        output.append({
            "item": "source_conflict",
            "question_id": conflict.get("question_id"),
            "locator": f"{conflict['left'].get('file')} | {conflict['right'].get('file')}",
            "reason": f"{conflict.get('kind')} for {conflict.get('quantity')}; "
                      "both passages are quoted, no arbitration",
        })
    for gap in evidence_gaps(canonical):
        output.append({
            "item": "evidence_gap",
            "question_id": gap.get("question_id"),
            "locator": None,
            "reason": f"no above-threshold evidence; missing terms: "
                      f"{', '.join(gap.get('missing_terms', []))}",
        })
    for record in skipped(library):
        output.append({
            "item": "unreadable_or_no_text",
            "question_id": None,
            "locator": record.get("file"),
            "reason": record.get("reason"),
        })
    return output


def confidence(canonical: dict, has_documents: bool) -> str:
    answers = canonical.get("answers", [])
    if not has_documents:
        return "no_material"
    if not answers:
        return "no_question"
    if all(not answer.get("abstained") and answer.get("claims") for answer in answers):
        return "moderate_lexical_support"
    if all(answer.get("abstained") for answer in answers):
        return "no_evidence"
    return "low_lexical_support"


def limitations(canonical: dict, library: dict) -> list[str]:
    output = [
        "Answers are extractive and cannot state facts absent from the supplied files.",
        "Lexical retrieval may miss paraphrases, synonyms and cross-language matches.",
        "PDF citations may use page=null; line numbers refer to extracted text, not printed pages.",
        "Version groups use explicit notes/filenames/metadata; differences are not a full semantic proof.",
    ]
    duplicate_count = len(duplicate_files(library))
    if duplicate_count:
        output.append(f"{duplicate_count} duplicate file(s) identified by SHA-256 and not indexed twice.")
    no_text = [record for record in library.get("files", [])
               if record.get("text_status") == "no_text_layer"]
    if no_text:
        output.append(f"{len(no_text)} file(s) have no text layer; no content was invented for them.")
    if any(answer.get("conflicts") for answer in canonical.get("answers", [])):
        output.append("Some passages report conflicting values or conditions; both sides are quoted "
                      "and no arbitration was performed.")
    if evidence_gaps(canonical):
        output.append("Some questions had no above-threshold evidence; see evidence_gaps.")
    return output


def run_evidence(case, library: dict, canonical: dict) -> dict:
    files = library.get("files", [])
    return {
        "question_source": [f"case.json:questions[{index}]" for index in range(len(case.questions))],
        "retrieval": {
            "method": "BM25 lexical; ASCII words + CJK unigram/bigram",
            "top_k": 16,
            "min_score": 0.15,
            "case_sensitive": False,
        },
        "files_hashed": sum(1 for record in files if record.get("sha256")),
        "file_hashes": {record["path"]: record["sha256"] for record in files
                        if record.get("sha256")},
        "source_mutation": "none",
        "input_files_modified": False,
        "generator": "source-linked-research-kb-qa v4.28.1",
    }


def stats(canonical: dict, library: dict) -> dict:
    return {
        "files_seen": len(library.get("files", [])),
        "files_indexed": len(library.get("documents", [])),
        "duplicates": len(duplicate_files(library)),
        "files_skipped": len(skipped(library)),
        "chunks": sum(len(payload.get("blocks", [])) for payload in
                      (library.get("document_text") or {}).values()),
        "questions": len(canonical.get("answers", [])),
        "answered": sum(1 for answer in canonical.get("answers", [])
                        if not answer.get("abstained")),
        "citations": len(canonical.get("evidence", [])),
        "passages": len(supporting_passages(canonical, library)),
        "gaps": len(evidence_gaps(canonical)),
        "conflicts": len(conflicts(canonical)),
        "version_groups": len(library.get("version_chains", [])),
        "errors": len(canonical.get("failures", [])),
    }


def build(case, library: dict, canonical: dict) -> dict:
    citations_list = citations(canonical, library)
    passages = supporting_passages(canonical, library)
    gaps = evidence_gaps(canonical)
    conflict_list = conflicts(canonical)
    index = index_records(library)
    versions = version_groups(library)
    duplicates = duplicate_files(library)
    has_documents = bool(library.get("documents"))
    status = contract_status(canonical, has_documents)
    answer = canonical.get("answers", [{}])[0].get("answer") if canonical.get("answers") else ""
    result = {
        "answer": answer,
        "answers": canonical.get("answers", []),
        "citations": citations_list,
        "supporting_passages": passages,
        "evidence_gaps": gaps,
        "conflicts": conflict_list,
        "index": index,
        "versions": versions,
        "duplicates": duplicates,
        "status": status,
    }
    contract = getattr(case, "contract", {}) or {}
    contract_keys = contract_fields(contract)[0]
    mapping = []
    unknown = []
    for key in contract_keys:
        target = ALIASES.get(_key(key), key)
        if target == key:
            mode = "exact"
        elif target == "contract_status":
            mode = "status_projection"
        else:
            mode = "alias"
        mapping.append({"key": key, "mapped_to": target, "mode": mode})
        if _key(key) not in ALIASES and key not in canonical:
            unknown.append(key)
    contract_extras = {
        "contract_source": "case.json:output_contract",
        "contract_keys": contract_keys,
        "mapping": mapping,
        "unknown_fields": unknown,
        "empty_or_unproduced_fields": [],
        "accepted_extra_contract_keys": ["case_id", "internal_status",
                                         "quality_review", "uncertainty"],
        "generator_version": "4.28.1",
    }
    contract_notes = [
        f"{item['key']} mapped to {item['mapped_to']} ({item['mode']})."
        for item in mapping
    ]
    return {
        **result,
        "answer": answer,
        "confidence": confidence(canonical, has_documents),
        "skipped": skipped(library),
        "needs_human_confirmation": needs_human_confirmation(canonical, library),
        "result": result,
        "evidence": run_evidence(case, library, canonical),
        "uncertainty": limitations(canonical, library),
        "errors": canonical.get("failures", []),
        "stats": stats(canonical, library),
        "summary": (f"{len(canonical.get('answers', []))} question(s), "
                    f"{len(citations_list)} citation(s), {len(library.get('documents', []))} "
                    f"file(s) indexed, status={status}"),
        "run_log": [
            "entry: source-linked-research-kb-qa v4.28.1",
            f"case: {case.case_id}",
            f"indexed files: {len(library.get('documents', []))}",
            f"questions: {len(case.questions)}",
            f"status: {status}",
            "write: result.json",
        ],
        "contract_notes": contract_notes,
        "contract_extras": contract_extras,
    }
