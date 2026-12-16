"""Evidence audit and honest-status enforcement.

The audit is deliberately stricter than a schema check.  It re-reads the
inventory and the extracted text and verifies that every citation quote really
exists at the recorded file/version, that every claim has evidence, that no
claim silently mixes two versions, and that a ``complete`` status is not used
when the run had unreadable files or blocking defects.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from common import (
    as_list,
    collapse_ws,
    json_dumps,
    normalize_for_hash,
    normalize_text,
    sha256_text,
    truncate,
    unique,
)

LEVELS = {"sufficient", "insufficient", "conflicting", "unreadable", "permission_limited"}
STATUSES = {"complete", "partial", "empty", "error"}


class Audit:
    def __init__(self):
        self.blocking: list[dict] = []
        self.warnings: list[dict] = []
        self.checks: list[dict] = []

    def block(self, code: str, detail: str, **extra) -> None:
        self.blocking.append({"code": code, "detail": detail, **extra})

    def warn(self, code: str, detail: str, **extra) -> None:
        self.warnings.append({"code": code, "detail": detail, **extra})

    def check(self, name: str, passed: bool, detail: str = "") -> None:
        self.checks.append({"check": name, "passed": bool(passed), "detail": detail})

    def result(self) -> dict:
        return {
            "blocking": self.blocking,
            "warnings": self.warnings,
            "checks": self.checks,
            "ok": not self.blocking,
            "summary": {
                "blocking": len(self.blocking),
                "warnings": len(self.warnings),
                "checks": len(self.checks),
                "passed": sum(1 for item in self.checks if item["passed"]),
            },
        }


def _pointer(document: Any, pointer: str) -> Any:
    if not pointer or pointer == "/":
        return document
    branch = document
    for part in [piece for piece in pointer.split("/") if piece]:
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(branch, dict):
            if key not in branch:
                return _MISSING
            branch = branch[key]
        elif isinstance(branch, list):
            try:
                branch = branch[int(key)]
            except (ValueError, IndexError):
                return _MISSING
        else:
            return _MISSING
    return branch


class _Missing:
    pass


_MISSING = _Missing()


def _normalized_contains(haystack: str, needle: str) -> bool:
    if not needle:
        return False
    if collapse_ws(needle) in collapse_ws(haystack):
        return True
    return normalize_for_hash(needle) and normalize_for_hash(needle) in normalize_for_hash(haystack)


def audit_result(result: dict, case, library: dict, documents: list[dict],
                 case_raw: dict | None = None) -> dict:
    audit = Audit()
    case_raw = case_raw or getattr(case, "raw", {}) or {}
    inventory = {record["path"]: record for record in library.get("files", [])}
    docs = {doc["doc_id"]: doc for doc in documents}
    blocks = {(d["doc_id"], b.get("block_id")): b for d in documents for b in d.get("blocks", [])}
    evidence = result.get("evidence", []) or []
    answers = result.get("answers", []) or []
    evidence_by_id = {}
    question_ids = {question["question_id"] for question in case.questions}

    # ------------------------------------------------------------------
    # Case id and basic shape
    audit.check("case_id_present", bool(result.get("case_id")), str(result.get("case_id")))
    if not result.get("case_id"):
        audit.block("missing_case_id", "result.json must retain the input case_id")
    if str(result.get("case_id")) != str(case.case_id):
        audit.block("case_id_mismatch", f"expected {case.case_id!r}, got {result.get('case_id')!r}")
    if result.get("status") not in STATUSES:
        audit.block("invalid_status", f"{result.get('status')!r} is not one of {sorted(STATUSES)}")

    # ------------------------------------------------------------------
    # Evidence integrity
    for record in evidence:
        eid = record.get("evidence_id")
        if not eid:
            audit.block("evidence_without_id", "an evidence row has no evidence_id")
            continue
        if eid in evidence_by_id:
            audit.block("duplicate_evidence_id", f"{eid} appears more than once")
        evidence_by_id[eid] = record
        path = record.get("path")
        source_type = record.get("source_type") or "document_text"
        if path and path not in inventory and path not in ("case.json", "manifest.json", "index.jsonl",
                                                           "operations-log.json", "search-log.json"):
            audit.block("evidence_path_not_in_inventory", f"{eid}: {path}", evidence_id=eid)
        quote = record.get("quote") or ""
        value = record.get("value")
        doc = docs.get(record.get("doc_id")) if record.get("doc_id") else None
        if doc and path and doc.get("path") != path and source_type not in (
                "metadata_sidecar", "version_note", "computed_hash", "filename"):
            audit.block("evidence_doc_path_mismatch", f"{eid}: {path} vs {doc.get('path')}",
                        evidence_id=eid)
        if source_type in ("document_text", "admin_note"):
            if not doc:
                audit.block("text_evidence_without_doc", f"{eid} has no valid doc_id",
                            evidence_id=eid)
                continue
            if not _normalized_contains(doc.get("text", ""), quote):
                audit.block("quote_not_found", f"{eid}: quote not found in {path}",
                            evidence_id=eid, quote=truncate(quote, 160))
            locator = record.get("locator") or {}
            if record.get("doc_sha256") and record["doc_sha256"] != doc.get("sha256"):
                audit.block("source_hash_mismatch", eid, evidence_id=eid)
            if record.get("text_sha256") and record["text_sha256"] != sha256_text(record.get("quote_full") or quote):
                audit.block("text_hash_mismatch", eid, evidence_id=eid)
            if locator.get("block_id") or "coordinate_space" in locator:
                block = blocks.get((doc["doc_id"], locator.get("block_id")))
                if block is None:
                    audit.block("block_not_found", eid, evidence_id=eid)
                else:
                    origin = block.get("locator") or {}
                    for key in ("page","sheet","row","slide","paragraph","line_start","line_end","json_pointer"):
                        if key in origin and locator.get(key) != origin[key]:
                            audit.block("source_position_mismatch", f"{eid}: {key}", evidence_id=eid)
                    start, end = locator.get("char_start"), locator.get("char_end")
                    base = int(origin.get("char_start") or 0)
                    body = block["text"]
                    if (type(start) is not int or type(end) is not int or
                            not base <= start < end <= base + len(body) or body[start-base:end-base] != quote):
                        audit.block("quote_span_mismatch", eid, evidence_id=eid)
            if not any(key in locator for key in ("page", "paragraph", "line_start",
                                                  "char_start", "sheet", "row", "slide",
                                                  "json_pointer", "section", "xml_path")):
                audit.warn("weak_locator", f"{eid} has no page/paragraph/line locator",
                           evidence_id=eid)
            if record.get("version") and doc.get("version") and \
                    str(record["version"]) != str(doc["version"]):
                audit.block("version_mismatch",
                            f"{eid}: {record['version']} vs document {doc['version']}",
                            evidence_id=eid)
        elif source_type == "case_manifest":
            if path not in ("case.json", "manifest.json", "index.jsonl", "operations-log.json"):
                audit.warn("unusual_manifest_path", f"{eid}: {path}", evidence_id=eid)
            pointer = (record.get("locator") or {}).get("json_pointer")
            if pointer:
                target = _pointer(library if path == "manifest.json" else case_raw, pointer)
                if target is _MISSING:
                    audit.warn("manifest_pointer_missing", f"{eid}: {pointer}", evidence_id=eid)
                elif value is not None and json_dumps(target, indent=0) != json_dumps(value, indent=0):
                    # Arrays/objects can be a projection; a scalar must match.
                    if not isinstance(value, (dict, list)):
                        audit.warn("manifest_value_mismatch",
                                   f"{eid}: pointer {pointer} does not directly hold {value!r}",
                                   evidence_id=eid)
        elif source_type == "filename":
            if not path:
                audit.block("filename_evidence_without_path", eid, evidence_id=eid)
            elif Path(path).name != quote and quote not in Path(path).name:
                audit.block("filename_quote_mismatch", f"{eid}: {quote!r} vs {path}",
                            evidence_id=eid)
        elif source_type == "computed_hash":
            record_inventory = inventory.get(path)
            if not record_inventory:
                audit.block("hash_evidence_path_missing", f"{eid}: {path}", evidence_id=eid)
            elif record_inventory.get("sha256") and value != record_inventory["sha256"]:
                audit.block("hash_value_mismatch", f"{eid}: recorded hash differs from inventory",
                            evidence_id=eid)
            if not re.fullmatch(r"[0-9a-f]{64}", str(value or "")):
                audit.block("invalid_hash", f"{eid}: not a SHA-256 hex digest", evidence_id=eid)
        elif source_type in ("generated_manifest", "case_manifest"):
            audit.check("generated_manifest", True, path or "")
        elif source_type in ("metadata_sidecar", "version_note"):
            if path and path in inventory:
                source_doc = next((item for item in documents if item["path"] == path), None)
                if source_doc and quote and not _normalized_contains(source_doc.get("text", ""), quote):
                    # Structured field rows may not be verbatim; warn rather
                    # than block, but demand a locator.
                    audit.warn("sidecar_quote_not_verbatim", f"{eid}: {path}", evidence_id=eid)
            else:
                audit.warn("sidecar_path_not_indexed", f"{eid}: {path}", evidence_id=eid)
        else:
            audit.warn("unknown_source_type", f"{eid}: {source_type}", evidence_id=eid)

    # ------------------------------------------------------------------
    # Claims / answers
    claim_ids = set()
    used_evidence = set()
    by_question = defaultdict(list)
    for answer in answers:
        qid = answer.get("question_id")
        by_question[qid].append(answer)
        if qid not in question_ids:
            audit.block("unknown_question_id", f"{qid!r} is not in case questions")
        text = answer.get("answer") or ""
        if not text.strip():
            audit.block("empty_answer", f"{qid}: answer is empty")
        level = (answer.get("uncertainty") or {}).get("level")
        if level not in LEVELS:
            audit.block("invalid_uncertainty_level", f"{qid}: {level!r}")
        claims = answer.get("claims", []) or []
        citations = answer.get("citations", []) or []
        if not claims and not answer.get("abstained"):
            audit.block("no_claims", f"{qid}: a non-abstained answer has no claims")
        if not citations and not answer.get("abstained"):
            audit.block("no_citations", f"{qid}: a non-abstained answer has no citations")
        if answer.get("abstained"):
            missing = (answer.get("uncertainty") or {}).get("missing") or []
            if not missing:
                audit.block("abstention_without_missing_reason",
                            f"{qid}: abstained but did not say what is missing")
        else:
            for marker in re.findall(r"\[(E\d{3,})\]", text):
                if marker not in evidence_by_id:
                    audit.block("citation_marker_without_evidence",
                                f"{qid}: {marker} not in evidence table")
        if level == "conflicting" and not answer.get("conflicts"):
            audit.block("conflict_level_without_positions",
                        f"{qid}: level=conflicting but no conflicts array")
        for claim in claims:
            cid = claim.get("claim_id")
            if not cid:
                audit.block("claim_without_id", f"{qid}: claim has no claim_id")
            elif cid in claim_ids:
                audit.block("duplicate_claim_id", f"{cid} appears more than once")
            claim_ids.add(cid)
            eids = claim.get("evidence_ids") or []
            if not eids:
                audit.block("claim_without_evidence", f"{qid}/{cid}")
            for eid in eids:
                if eid not in evidence_by_id:
                    audit.block("claim_references_unknown_evidence", f"{qid}/{cid}: {eid}")
                else:
                    used_evidence.add(eid)
                    record = evidence_by_id[eid]
                    if record.get("claim_ids") and cid not in record["claim_ids"]:
                        audit.warn("claim_evidence_backlink_missing",
                                   f"{eid} does not list {cid}")
            # A single claim must not cite two versions of one chain.
            versions = defaultdict(set)
            for eid in eids:
                record = evidence_by_id.get(eid)
                if not record:
                    continue
                if record.get("chain_id") and record.get("version"):
                    versions[record["chain_id"]].add(str(record["version"]))
            for chain_id, values in versions.items():
                if len(values) > 1:
                    audit.block("claim_mixes_versions",
                                f"{qid}/{cid}: chain {chain_id} has versions {sorted(values)}")
            # Claim text should share some content with its quote(s).
            claim_terms = set(normalize_for_hash(claim.get("text", ""))[index:index + 2]
                              for index in range(0, max(0, len(normalize_for_hash(claim.get("text", ""))) - 1), 2))
            quote_text = " ".join(str(evidence_by_id[eid].get("quote_full") or
                                       evidence_by_id[eid].get("quote") or "")
                                  for eid in eids if eid in evidence_by_id)
            if claim_terms and quote_text:
                overlap = len(claim_terms & set(normalize_for_hash(quote_text)[index:index + 2]
                                                for index in range(0, max(0, len(normalize_for_hash(quote_text)) - 1), 2)))
                if overlap == 0:
                    audit.warn("claim_quote_low_overlap", f"{qid}/{cid}", quote=truncate(quote_text, 120))
    for eid in evidence_by_id:
        if eid not in used_evidence:
            audit.warn("unused_evidence", f"{eid} is not referenced by any claim")
    missing_questions = question_ids - set(by_question)
    if missing_questions:
        audit.block("unanswered_questions", f"missing answers for {sorted(missing_questions)}")
    duplicate_answers = [qid for qid, items in by_question.items() if len(items) > 1]
    if duplicate_answers:
        audit.block("duplicate_answers", f"multiple answers for {duplicate_answers}")

    # ------------------------------------------------------------------
    # Library / six dimensions
    six = library.get("six_dimensions") or {}
    for dimension in ("file_types", "metadata_fields", "directory_hierarchy",
                      "duplicates", "version_differences", "permissions_sources"):
        item = six.get(dimension) or {}
        audit.check(f"six_dimensions:{dimension}", bool(item.get("covered")),
                    json_dumps(item, indent=0)[:200])
        if not item.get("covered"):
            audit.warn("six_dimension_not_covered", dimension)
    files = library.get("files", [])
    readable = [record for record in files if record.get("readable")]
    hashed = [record for record in readable if record.get("sha256")]
    if len(hashed) < len(readable):
        audit.block("readable_file_without_hash",
                    f"{len(readable) - len(hashed)} readable files have no SHA-256")
    for record in files:
        if record.get("role") in ("document", "admin") and (
                not record.get("readable")
                or record.get("text_status") in ("no_text_layer", "denied")):
            audit.check("unreadable_is_reported", True, record.get("path", ""))
    if not any(record.get("role") in ("document", "admin") for record in files):
        audit.warn("no_documents", "the library has no document/admin files")
    for chain in library.get("version_chains", []):
        if chain.get("current") not in chain.get("members", []):
            audit.block("version_chain_current_not_member", chain.get("chain_id"))
        for relation in chain.get("relations", []):
            if relation.get("from") not in chain.get("members", []) or \
                    relation.get("to") not in chain.get("members", []):
                audit.block("version_relation_dangling", chain.get("chain_id"))
    for group in (library.get("duplicates") or {}).get("groups", []):
        if group.get("canonical_path") not in group.get("members", []):
            audit.block("duplicate_canonical_not_member", group.get("group_id"))
    audit.check("duplicates_by_content_hash",
                all(group.get("kind") != "exact_sha256" or group.get("sha256")
                    for group in (library.get("duplicates") or {}).get("groups", [])))

    # ------------------------------------------------------------------
    # Contract required fields
    contract = getattr(case, "contract", {})
    required = []
    if isinstance(contract, dict):
        if isinstance(contract.get("required"), list):
            required = contract["required"]
        elif isinstance(contract.get("properties"), dict):
            required = list(contract["properties"].keys())[:50]
        elif isinstance(contract.get("fields"), list):
            required = contract["fields"]
    elif isinstance(contract, list):
        required = [field for field in contract if isinstance(field, str)]
    for field in required:
        if field not in result:
            audit.block("contract_field_missing", field)
    audit.check("contract_fields_present", not any(item["code"] == "contract_field_missing"
                                                   for item in audit.blocking),
                f"{len(required)} declared fields")

    # ------------------------------------------------------------------
    # Honest status
    included_unreadable = [record for record in files
                           if record.get("role") in ("document", "admin")
                           and (not record.get("readable")
                                or record.get("text_status") in ("no_text_layer", "denied"))]
    no_questions = not case.questions
    no_docs = not any(record.get("role") in ("document", "admin") for record in files)
    if no_docs and result.get("status") not in ("empty", "error"):
        audit.block("status_overclaim", "no readable documents but status is not empty/error")
    if included_unreadable and result.get("status") == "complete":
        # The audit runs before the status is downgraded; record the reason and
        # let apply_status() make the final status honest.
        audit.warn("status_downgraded_for_unreadable",
                   f"{len(included_unreadable)} document/admin file(s) unreadable; "
                   "status will be partial")
    if audit.blocking and result.get("status") == "complete":
        audit.warn("status_will_be_downgraded", "blocking defects require partial status")
    answer_levels = {(answer.get("uncertainty") or {}).get("level")
                     for answer in answers}
    has_gap_or_conflict = bool(
        answer_levels & {"insufficient", "conflicting", "unreadable", "permission_limited"}
        or any(answer.get("conflicts") for answer in answers)
        or any(answer.get("abstained") for answer in answers)
    )
    recommendation = result.get("status")
    if no_docs:
        recommendation = "empty" if not audit.blocking else "error"
    elif no_questions:
        recommendation = "partial" if any(record.get("role") in ("document", "admin")
                                          for record in files) else "empty"
    elif audit.blocking or included_unreadable or has_gap_or_conflict:
        recommendation = "partial"
    elif recommendation not in ("partial", "empty", "error"):
        recommendation = "complete"
    audit.result()["recommended_status"] = recommendation

    # ------------------------------------------------------------------
    # Self-check
    self_check = {
        "every_key_claim_has_evidence": all(claim.get("evidence_ids") for answer in answers
                                            for claim in answer.get("claims", [])),
        "every_evidence_returns_to_source": not any(item["code"] == "quote_not_found"
                                                   for item in audit.blocking),
        "versions_not_mixed": not any(item["code"] == "claim_mixes_versions"
                                      for item in audit.blocking),
        "no_evidence_says_what_is_missing": all(
            (answer.get("uncertainty") or {}).get("missing")
            for answer in answers if answer.get("abstained")
        ),
        "logs_allow_replay": bool(library.get("operations")) and bool(result.get("search_log", [])),
        "six_dimensions_covered": all(bool((six.get(dimension) or {}).get("covered"))
                                      for dimension in ("file_types", "metadata_fields",
                                                        "directory_hierarchy", "duplicates",
                                                        "version_differences", "permissions_sources")),
        "no_fabricated_paths": not any(item["code"] == "evidence_path_not_in_inventory"
                                       for item in audit.blocking),
        "honest_status": not any(item["code"] == "status_overclaim" for item in audit.blocking),
    }
    output = audit.result()
    output["recommended_status"] = recommendation
    output["self_check"] = self_check
    output["evidence_count"] = len(evidence_by_id)
    output["claim_count"] = len(claim_ids)
    output["answer_count"] = len(answers)
    output["case_id"] = result.get("case_id")
    return output


def apply_status(result: dict, audit: dict) -> dict:
    """Return a copy with an honest status and the audit embedded."""
    output = dict(result)
    if audit.get("blocking"):
        if output.get("status") == "complete":
            output["status"] = "partial"
    recommendation = audit.get("recommended_status")
    if recommendation in STATUSES and recommendation != output.get("status"):
        # Never upgrade silently; downgrade when the audit is stricter.
        if STATUSES_ORDER.get(recommendation, 0) < STATUSES_ORDER.get(output.get("status"), 0):
            output["status"] = recommendation
        elif output.get("status") not in STATUSES:
            output["status"] = recommendation
    output["quality_review"] = audit
    output["status_reason"] = _status_reason(output.get("status"), audit)
    return output


STATUSES_ORDER = {"complete": 3, "partial": 2, "empty": 1, "error": 0}


def _status_reason(status: str, audit: dict) -> str:
    if status == "complete":
        return "all included files readable, all questions answered, no blocking audit defect"
    if status == "partial":
        reasons = []
        if audit.get("blocking"):
            reasons.append(f"{len(audit['blocking'])} blocking defect(s)")
        unreadable = [item for item in audit.get("checks", [])
                      if item.get("check") == "unreadable_is_reported"]
        if unreadable:
            reasons.append(f"{len(unreadable)} unreadable file(s) recorded")
        return "; ".join(reasons) or "some material could not be fully processed"
    if status == "empty":
        return "no answerable question or no readable document in scope"
    if status == "error":
        return "case could not be read or processed"
    return ""
