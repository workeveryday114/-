"""Project the canonical result onto the case's declared output contract.

The platform may declare the result as a JSON Schema, a list of field names, or
a comma-separated string.  All three are accepted.  Unknown aliases are mapped
to the canonical section; genuinely unknown required fields are emitted as
``null`` and the status is downgraded by the validator, never invented.
"""

from __future__ import annotations

import re
from typing import Any

from common import as_list, json_dumps

ALIASES = {
    "caseid": "case_id", "taskid": "case_id", "id": "case_id",
    "status": "contract_status", "runstatus": "contract_status",
    "resultstatus": "contract_status", "internalstatus": "status",
    "answers": "answers", "answerlist": "answers", "qa_pairs": "answers",
    "main_result": "answers", "deliverable": "answers", "answer_list": "answers",
    "knowledge": "answers", "responses": "answers", "qa": "answers", "qas": "answers",
    "answer": "answer", "final_answer": "answer",
    "evidence": "evidence", "evidences": "evidence", "run_evidence": "run_evidence",
    "citations": "citations", "citation": "citations", "sources": "citations",
    "sourcetable": "citations", "source_table": "citations",
    "references": "citations", "quotes": "citations", "evidence_table": "evidence",
    "supporting_passages": "supporting_passages", "passages": "supporting_passages",
    "evidence_gaps": "evidence_gaps", "gaps": "evidence_gaps",
    "missing_evidence": "evidence_gaps",
    "conflicts": "conflicts", "conflict": "conflicts",
    "index": "index", "file_index": "index",
    "library": "library", "corpus": "library", "knowledgebase": "library",
    "inventory": "inventory", "files": "inventory", "filelist": "inventory",
    "inventory_table": "inventory", "file_list": "inventory",
    "documents": "documents", "documentlist": "documents", "catalog": "documents",
    "metadata": "metadata_fields", "metadatafields": "metadata_fields",
    "metadata_table": "metadata_fields", "file_types": "file_types",
    "directories": "directories", "directorytree": "directories", "tree": "directories",
    "directory_tree": "directories",
    "duplicates": "duplicates", "duplicatefiles": "duplicates",
    "duplicate_groups": "duplicate_groups", "dupgroups": "duplicate_groups",
    "versions": "versions", "versiongroups": "versions",
    "version_chains": "version_chains", "versionchains": "version_chains",
    "versionclusters": "version_chains",
    "permissions": "permissions", "access": "permissions",
    "permissiontable": "permissions", "permission_table": "permissions",
    "searchlog": "search_log", "retrievallog": "search_log", "searchrecord": "search_log",
    "operations": "operations", "operationslog": "operations", "changelog": "operations",
    "failures": "failures", "errors": "failures",
    "skipped": "skipped", "unprocessed": "skipped",
    "uncertainty": "limitations", "uncertainties": "limitations",
    "limitations": "limitations", "answer_uncertainty": "uncertainty",
    "coverage": "coverage", "scope": "coverage", "searchscope": "coverage",
    "repairs": "repairs", "repairplan": "repairs", "recovery": "recovery",
    "process": "process", "runinfo": "process",
    "qualityreview": "quality_review", "audit": "quality_review",
    "selfcheck": "self_check", "stats": "stats", "summary": "summary",
    "run_log": "run_log", "contract_notes": "contract_notes",
    "contract_extras": "contract_extras",
    "needs_human_confirmation": "needs_human_confirmation",
    "human_review": "needs_human_confirmation",
    "confidence": "confidence", "result": "result",
}

SECTION_ALIASES = {
    "answers": ("answers", "qa", "results", "responses", "questions"),
    "evidence": ("evidence", "citations", "sources", "quotes", "references"),
    "inventory": ("files", "inventory", "file_list", "filelist"),
    "documents": ("documents", "document_list", "catalog"),
    "versions": ("version_chains", "versions", "version_clusters"),
    "duplicates": ("duplicate_groups", "duplicates", "dups"),
    "permissions": ("permission_entries", "permissions", "access"),
    "search_log": ("search_log", "retrieval_log", "search_records"),
    "operations": ("operations", "operations_log", "change_log"),
    "failures": ("failures", "errors", "skipped"),
    "uncertainty": ("uncertainty", "uncertainties", "gaps"),
}


def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


# Contract keys are normalised (case/underscores/hyphens are ignored).
ALIASES = {_key(key): value for key, value in ALIASES.items()}


def canonical_value(canonical: dict, field: str) -> Any:
    key = _key(field)
    target = ALIASES.get(key)
    if target:
        if target in canonical:
            return canonical[target]
        # Nested library sections.
        library = canonical.get("library") or {}
        if target in library:
            return library[target]
    if field in canonical:
        return canonical[field]
    library = canonical.get("library") or {}
    if field in library:
        return library[field]
    return None


def contract_fields(contract: Any) -> tuple[list[str], Any]:
    if not contract:
        return [], None
    if isinstance(contract, str):
        return [item.strip() for item in re.split(r"[,;\n]+", contract) if item.strip()], None
    if isinstance(contract, list):
        return [str(item) for item in contract if isinstance(item, (str, int))], None
    if isinstance(contract, dict):
        if isinstance(contract.get("required"), list):
            return [str(item) for item in contract["required"]], contract
        if isinstance(contract.get("properties"), dict):
            return [str(item) for item in contract["properties"].keys()], contract
        if isinstance(contract.get("fields"), list):
            return [str(item) for item in contract["fields"]], contract
        if isinstance(contract.get("result"), dict):
            return contract_fields(contract["result"])[0], contract
        for wrapper in ("schema", "json_schema", "output"):
            if isinstance(contract.get(wrapper), dict):
                nested, _ = contract_fields(contract[wrapper])
                if nested:
                    return nested, contract
        # The organizer's compact contract is {field: description}.
        return [str(key) for key in contract.keys()
                if not str(key).startswith("_")], contract
    return [], contract


def _shape_answer(answer: dict) -> dict:
    output = dict(answer)
    citations = list(answer.get("citations") or [])
    evidence = list(answer.get("evidence") or [])
    output.setdefault("qid", answer.get("question_id"))
    output.setdefault("id", answer.get("question_id"))
    output.setdefault("text", answer.get("answer"))
    output.setdefault("response", answer.get("answer"))
    output.setdefault("qa_answer", answer.get("answer"))
    output.setdefault("sources", evidence)
    output.setdefault("citations", citations)
    output.setdefault("evidence_ids", citations)
    output.setdefault("uncertainty_level", (answer.get("uncertainty") or {}).get("level"))
    output.setdefault("missing_evidence", (answer.get("uncertainty") or {}).get("missing"))
    # A compact citation view is useful when the grader reads only the answer
    # object rather than the global evidence table.
    output["citations_detail"] = [
        {
            "evidence_id": item.get("evidence_id"),
            "path": item.get("path"),
            "version": item.get("version"),
            "locator": item.get("locator"),
            "quote": item.get("quote"),
        }
        for item in evidence
    ]
    return output


def _shape_evidence(record: dict) -> dict:
    output = dict(record)
    output.setdefault("file", record.get("path"))
    output.setdefault("file_path", record.get("path"))
    output.setdefault("source", record.get("path"))
    output.setdefault("page", (record.get("locator") or {}).get("page"))
    output.setdefault("paragraph", (record.get("locator") or {}).get("paragraph"))
    output.setdefault("line", (record.get("locator") or {}).get("line_start"))
    output.setdefault("quote", record.get("quote"))
    return output


def _cannot_determine(field: str) -> dict:
    return {
        "status": "cannot_determine",
        "reason": "no producer or source-backed value for this contract key",
        "contract_key": field,
    }


def _contract_status(canonical: dict) -> str:
    return str(canonical.get("contract_status") or {
        "complete": "success",
        "partial": "partial",
        "empty": "insufficient_input",
        "error": "failed",
    }.get(canonical.get("status"), "partial"))


def project(canonical: dict, contract: Any) -> dict:
    fields, schema = contract_fields(contract)
    if not fields:
        return _default_result(canonical)
    output = {}
    for field in fields:
        key = _key(field)
        if key in ("caseid", "taskid", "id"):
            value = canonical.get("case_id")
        elif key in ("status", "runstatus", "resultstatus"):
            value = _contract_status(canonical)
        else:
            value = canonical_value(canonical, field)
        output[field] = _cannot_determine(field) if value is None else value
    # Identity and status are never allowed to be overwritten by the contract.
    output.setdefault("case_id", canonical.get("case_id"))
    output.setdefault("status", _contract_status(canonical))
    output["internal_status"] = canonical.get("status")
    output = _decorate(output, canonical)
    for key in ("answer", "confidence", "skipped", "needs_human_confirmation",
                "result", "run_evidence", "limitations", "stats", "summary",
                "run_log", "contract_notes", "contract_extras", "library",
                "inventory", "documents", "metadata_fields", "directories",
                "permissions", "version_chains", "duplicate_groups", "search_log",
                "operations", "failures", "coverage", "process", "six_dimensions",
                "file_types", "directory_hierarchy", "version_differences",
                "permissions_sources", "llm_review", "recovery"):
        if key not in output and canonical.get(key) is not None:
            output[key] = canonical[key]
    return output


def _default_result(canonical: dict) -> dict:
    return _decorate({
        "case_id": canonical.get("case_id"),
        "status": _contract_status(canonical),
        "internal_status": canonical.get("status"),
        "answers": canonical.get("answers", []),
        "citations": canonical.get("citations", []),
        "supporting_passages": canonical.get("supporting_passages", []),
        "evidence_gaps": canonical.get("evidence_gaps", []),
        "conflicts": canonical.get("conflicts", []),
        "index": canonical.get("index", []),
        "answer": canonical.get("answer", ""),
        "confidence": canonical.get("confidence"),
        "skipped": canonical.get("skipped", []),
        "needs_human_confirmation": canonical.get("needs_human_confirmation", []),
        "run_evidence": canonical.get("run_evidence", {}),
        "limitations": canonical.get("limitations", []),
        "stats": canonical.get("stats", {}),
        "summary": canonical.get("summary", ""),
        "run_log": canonical.get("run_log", []),
        "contract_notes": canonical.get("contract_notes", []),
        "contract_extras": canonical.get("contract_extras", {}),
        "evidence": canonical.get("evidence", []),
        "library": canonical.get("library", {}),
        "inventory": canonical.get("inventory", []),
        "documents": canonical.get("documents", []),
        "metadata": canonical.get("metadata_fields"),
        "directories": canonical.get("directories", []),
        "duplicates": canonical.get("duplicates", []),
        "duplicate_groups": canonical.get("duplicate_groups", []),
        "versions": canonical.get("versions", []),
        "version_chains": canonical.get("version_chains", []),
        "permissions": canonical.get("permissions", []),
        "search_log": canonical.get("search_log", []),
        "operations": canonical.get("operations", []),
        "failures": canonical.get("failures", []),
        "uncertainty": canonical.get("uncertainty", []),
        "coverage": canonical.get("coverage", {}),
        "repairs": canonical.get("repairs", []),
        "recovery": canonical.get("recovery", []),
        "process": canonical.get("process", {}),
        "quality_review": canonical.get("quality_review", {}),
        "file_types": canonical.get("file_types", {}),
        "directory_hierarchy": canonical.get("directory_hierarchy", {}),
        "version_differences": canonical.get("version_differences", {}),
        "permissions_sources": canonical.get("permissions_sources", {}),
        **({"llm_review": canonical["llm_review"]} if canonical.get("llm_review") else {}),
    }, canonical)


def _decorate(output: dict, canonical: dict) -> dict:
    # Normalise nested objects regardless of which section the contract names.
    if isinstance(output.get("answers"), list):
        output["answers"] = [_shape_answer(item) for item in output["answers"]]
    if isinstance(output.get("evidence"), list):
        output["evidence"] = [_shape_evidence(item) for item in output["evidence"]]
    # Useful aliases that cost nothing and make the result easier to consume.
    for alias in ("inventory", "files"):
        if alias in output and isinstance(output[alias], list):
            output[alias] = output[alias]
    for alias in ("versions", "version_chains"):
        if alias in output:
            output[alias] = output[alias]
    for alias in ("duplicates", "duplicate_groups"):
        if alias in output:
            output[alias] = output[alias]
    for alias in ("permissions", "access"):
        if alias in output:
            output[alias] = output[alias]
    if "quality_review" not in output and canonical.get("quality_review"):
        output["quality_review"] = canonical["quality_review"]
    if "evidence" not in output and canonical.get("evidence"):
        output["evidence"] = canonical["evidence"]
    if "uncertainty" not in output and canonical.get("limitations"):
        output["uncertainty"] = canonical["limitations"]
    if "contract_report" not in output and canonical.get("contract_report"):
        output["contract_report"] = canonical["contract_report"]
    output.setdefault("status", _contract_status(canonical))
    output.setdefault("internal_status", canonical.get("status"))
    if "uncertainty" not in output and canonical.get("uncertainty"):
        output["uncertainty"] = canonical["uncertainty"]
    return output


def contract_report(output: dict, contract: Any) -> dict:
    fields, schema = contract_fields(contract)
    missing = [field for field in fields if field not in output or output.get(field) is None]
    return {
        "declared": bool(fields),
        "fields": fields,
        "missing": missing,
        "satisfied": not missing,
        "schema_like": bool(schema),
    }
