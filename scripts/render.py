"""Assemble the canonical result and write human/machine-readable artifacts."""

from __future__ import annotations

import csv
import io
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from common import (
    as_list,
    json_dumps,
    sha256_text,
    size_human,
    truncate,
    write_json,
    write_text,
)
import compat
from contract import contract_report, project
from validate import apply_status

SKILL_VERSION = "4.28.1"
SKILL_NAME = "source-linked-research-kb-qa"


def _public_record(record: dict) -> dict:
    output = dict(record)
    output.pop("abs_path", None)
    output.pop("mtime", None)
    return output


def _public_document(doc: dict) -> dict:
    output = dict(doc)
    output.pop("abs_path", None)
    output.pop("mtime", None)
    output.pop("text", None)
    output.pop("blocks", None)
    return output


def _library_public(library: dict) -> dict:
    output = {key: value for key, value in library.items() if key != "document_text"}
    output["files"] = [_public_record(item) for item in output.get("files", [])]
    output["documents"] = [_public_document(item) for item in output.get("documents", [])]
    return output


def _search_log(answers: list[dict]) -> list[dict]:
    output = []
    for answer in answers:
        for entry in answer.get("search_log", []) or []:
            item = dict(entry)
            item["question_id"] = answer.get("question_id")
            output.append(item)
    return output


def _uncertainty(answers: list[dict]) -> list[dict]:
    output = []
    for answer in answers:
        uncertainty = dict(answer.get("uncertainty") or {})
        uncertainty["question_id"] = answer.get("question_id")
        uncertainty["abstained"] = bool(answer.get("abstained"))
        uncertainty["citations"] = answer.get("citations", [])
        output.append(uncertainty)
    return output


def _coverage(case, library: dict, answers: list[dict]) -> dict:
    six = library.get("six_dimensions") or {}
    levels = Counter((answer.get("uncertainty") or {}).get("level") for answer in answers)
    return {
        "questions": len(case.questions),
        "answered": sum(1 for answer in answers if not answer.get("abstained")),
        "abstained": sum(1 for answer in answers if answer.get("abstained")),
        "uncertainty_counts": dict(levels),
        "files_in_scope": len([record for record in library.get("files", [])
                               if record.get("role") in ("document", "admin")]),
        "files_searched": len(library.get("documents", [])),
        "unreadable": [record["path"] for record in library.get("files", [])
                       if not record.get("readable")],
        "restricted": [entry["path"] for entry in library.get("permissions", [])
                       if entry.get("restricted")],
        "duplicate_groups": len((library.get("duplicates") or {}).get("groups", [])),
        "version_chains": len(library.get("version_chains", [])),
        "file_types": six.get("file_types", {}),
        "max_depth": six.get("directory_hierarchy", {}).get("max_depth"),
        "six_dimensions": {key: bool(value.get("covered"))
                           for key, value in six.items() if isinstance(value, dict)},
    }


def _process(case, library: dict) -> dict:
    # Deliberately no timestamp, elapsed time, cwd or platform string: the
    # delivered result must be byte-identical for identical input.
    return {
        "model_requests": 0,
        "network_requests": 0,
        "files_inventoried": len(library.get("files", [])),
        "documents_indexed": len(library.get("documents", [])),
        "questions": len(case.questions),
        "python": sys.version.split()[0],
        "skill": {"name": SKILL_NAME, "version": SKILL_VERSION},
        "deterministic": True,
        "notes": "The deterministic pipeline makes no model or network calls. "
                 "An optional Harness LLM pass can improve prose through prepare/finalize.",
    }


def build_canonical(case, library: dict, answers_result: dict, audit: dict,
                    started_at: str, seconds: float) -> dict:
    answers = answers_result.get("answers", [])
    evidence = answers_result.get("evidence", [])
    library_public = _library_public(library)
    canonical = {
        "schema_version": "source-linked-kb-qa/v1",
        "skill": {"name": SKILL_NAME, "version": SKILL_VERSION},
        "case_id": case.case_id,
        "status": "complete" if library_public.get("documents") and case.questions else "empty",
        "answers": answers,
        "evidence": evidence,
        "library": library_public,
        "inventory": library_public.get("files", []),
        "documents": library_public.get("documents", []),
        "metadata_fields": library_public.get("metadata_fields", {}),
        "directories": library_public.get("directories", []),
        "duplicates": (library_public.get("duplicates") or {}).get("groups", []),
        "versions": library_public.get("version_chains", []),
        "permissions": library_public.get("permissions", []),
        "search_log": _search_log(answers),
        "operations": library_public.get("operations", []),
        "failures": library_public.get("failures", []),
        "uncertainty": _uncertainty(answers),
        "coverage": _coverage(case, library_public, answers),
        "repairs": library_public.get("repairs", []),
        "recovery": library_public.get("recovery", []),
        "version_notes": library_public.get("version_notes", []),
        "six_dimensions": library_public.get("six_dimensions", {}),
        "file_types": (library_public.get("six_dimensions") or {}).get("file_types", {}),
        "directory_hierarchy": (library_public.get("six_dimensions") or {}).get("directory_hierarchy", {}),
        "version_differences": (library_public.get("six_dimensions") or {}).get("version_differences", {}),
        "permissions_sources": (library_public.get("six_dimensions") or {}).get("permissions_sources", {}),
        "process": _process(case, library_public),
        "quality_review": audit,
    }
    # Compatibility sections for the organizer's compact QA contract
    # (answers/citations/supporting_passages/evidence_gaps/conflicts/index/
    # versions/duplicates/status).  The richer sections stay available.
    compat_sections = compat.build(case, library, canonical)
    canonical["version_chains"] = canonical.get("versions", [])
    canonical["duplicate_groups"] = canonical.get("duplicates", [])
    canonical["versions"] = compat_sections["versions"]
    canonical["duplicates"] = compat_sections["duplicates"]
    canonical["citations"] = compat_sections["citations"]
    canonical["supporting_passages"] = compat_sections["supporting_passages"]
    canonical["evidence_gaps"] = compat_sections["evidence_gaps"]
    canonical["conflicts"] = compat_sections["conflicts"]
    canonical["index"] = compat_sections["index"]
    canonical["answer"] = compat_sections["answer"]
    canonical["confidence"] = compat_sections["confidence"]
    canonical["skipped"] = compat_sections["skipped"]
    canonical["needs_human_confirmation"] = compat_sections["needs_human_confirmation"]
    canonical["result"] = compat_sections["result"]
    canonical["run_evidence"] = compat_sections["evidence"]
    canonical["limitations"] = compat_sections["uncertainty"]
    canonical["errors"] = canonical.get("failures", [])
    canonical["stats"] = compat_sections["stats"]
    canonical["summary"] = compat_sections["summary"]
    canonical["run_log"] = compat_sections["run_log"]
    canonical["contract_status"] = compat_sections["status"]
    canonical["contract_notes"] = compat_sections["contract_notes"]
    canonical["contract_extras"] = compat_sections["contract_extras"]
    # Per-answer compatibility fields used by the compact contract readers.
    passages_by_question = defaultdict(list)
    for passage in canonical.get("supporting_passages", []):
        passages_by_question[passage.get("question_id")].append(passage)
    for answer in canonical.get("answers", []):
        qid = answer.get("question_id")
        answer.setdefault("supporting_passages", passages_by_question.get(qid, []))
        answer.setdefault("confidence", canonical.get("confidence"))
        missing = (answer.get("uncertainty") or {}).get("missing") or []
        terms = []
        for item in missing:
            if isinstance(item, dict):
                terms.extend(str(term) for term in item.get("terms", []) or [])
        answer.setdefault("missing_terms", list(dict.fromkeys(terms))[:20])
    canonical = apply_status(canonical, audit)
    canonical["contract_status"] = compat.contract_status(
        canonical, bool((canonical.get("library") or {}).get("documents")))
    canonical["contract_report"] = contract_report(project(canonical, case.contract), case.contract)
    return canonical


def _escape_cell(value: Any) -> str:
    text = str(value if value is not None else "").replace("|", "\\|").replace("\n", " ")
    return truncate(text, 220)


def qa_report(canonical: dict) -> str:
    lines = [
        f"# Source-linked QA report — `{canonical.get('case_id')}`",
        "",
        f"- Status: **{canonical.get('status')}**",
        f"- Answers: {len(canonical.get('answers', []))}",
        f"- Evidence rows: {len(canonical.get('evidence', []))}",
        f"- Files: {canonical.get('library', {}).get('stats', {}).get('files')}",
        f"- Duplicate groups: {len(canonical.get('duplicates', []))}",
        f"- Version chains: {len(canonical.get('versions', []))}",
        "",
        "Every quote below is an exact span in the named file.  The evidence table is",
        "the authoritative locator; the answer text only carries `[E#]` markers.",
        "",
    ]
    evidence_by_id = {item["evidence_id"]: item for item in canonical.get("evidence", [])}
    for answer in canonical.get("answers", []):
        lines.append(f"## {answer.get('question_id')} · {answer.get('question')}")
        lines.append("")
        lines.append(answer.get("answer") or "")
        lines.append("")
        uncertainty = answer.get("uncertainty") or {}
        lines.append(f"**Uncertainty:** `{uncertainty.get('level')}` "
                     f"(score {uncertainty.get('score')})")
        if uncertainty.get("reasons"):
            lines.append(f"**Reasons:** {'; '.join(str(item) for item in uncertainty['reasons'])}")
        if uncertainty.get("missing"):
            lines.append("**Missing:**")
            for item in uncertainty["missing"]:
                lines.append(f"- {json.dumps(item, ensure_ascii=False)}")
        if answer.get("conflicts"):
            lines.append("**Conflicts:**")
            for conflict in answer["conflicts"]:
                lines.append(f"- {conflict.get('kind')}: {conflict.get('note', '')}")
        lines.append("")
        if answer.get("citations"):
            lines.append("**Evidence table**")
            lines.append("")
            lines.append("| ID | File | Version | Locator | Quote |")
            lines.append("|---|---|---|---|---|")
            for eid in answer["citations"]:
                record = evidence_by_id.get(eid, {})
                locator = record.get("locator") or {}
                location = ", ".join(
                    f"{key}={locator[key]}" for key in
                    ("page", "paragraph", "line_start", "sheet", "row", "slide", "section")
                    if locator.get(key) not in (None, "")
                )
                lines.append(f"| {eid} | `{record.get('path')}` | "
                             f"{record.get('version') or '—'} | {_escape_cell(location)} | "
                             f"{_escape_cell(record.get('quote'))} |")
            lines.append("")
    if canonical.get("failures"):
        lines.append("## Failures / unprocessed material")
        lines.append("")
        for failure in canonical["failures"]:
            lines.append(f"- `{failure.get('kind')}` {failure.get('path') or failure.get('detail', '')}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_outputs(case, canonical: dict, work: Path, out: Path,
                  full_library: dict | None = None) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    library = canonical.get("library", {})
    # The result.json is the contract projection; the canonical result is kept
    # in work for audit and debugging.
    projected = project(canonical, case.contract)
    projected["contract_report"] = canonical.get("contract_report")
    write_json(work / "canonical-result.json", canonical)
    write_json(out / "result.json", projected)
    write_json(out / "manifest.json", library)
    write_json(out / "catalog.json", canonical.get("documents", []))
    write_json(out / "evidence.json", canonical.get("evidence", []))
    write_json(out / "search-log.json", canonical.get("search_log", []))
    write_json(out / "recovery.json", canonical.get("recovery", []))
    write_json(out / "operations-log.json", canonical.get("operations", []))
    write_json(out / "duplicates.json", canonical.get("duplicates", []))
    write_json(out / "duplicate-groups.json", canonical.get("duplicate_groups", []))
    write_json(out / "versions.json", canonical.get("versions", []))
    write_json(out / "version-chains.json", canonical.get("version_chains", []))
    write_json(out / "citations.json", canonical.get("citations", []))
    write_json(out / "supporting-passages.json", canonical.get("supporting_passages", []))
    write_json(out / "evidence-gaps.json", canonical.get("evidence_gaps", []))
    write_json(out / "conflicts.json", canonical.get("conflicts", []))
    write_json(out / "permissions.json", canonical.get("permissions", []))
    write_json(out / "failures.json", canonical.get("failures", []))
    write_json(out / "uncertainty.json", canonical.get("uncertainty", []))
    write_json(out / "six-dimensions.json", canonical.get("six_dimensions", {}))
    write_json(out / "repair-plan.json", canonical.get("repairs", []))
    write_json(out / "audit.json", canonical.get("quality_review", {}))
    write_json(out / "process.json", canonical.get("process", {}))
    write_text(out / "qa-report.md", qa_report(canonical))
    write_text(out / "README.txt", _output_readme(canonical))
    _write_csv(out / "inventory.csv", canonical.get("inventory", []))
    _write_index(out / "index.jsonl", full_library or library)
    return {
        "result": str(out / "result.json"),
        "canonical": str(work / "canonical-result.json"),
        "report": str(out / "qa-report.md"),
        "files": sorted(path.name for path in out.iterdir()),
    }


def _write_csv(path: Path, records: list[dict]) -> None:
    if not records:
        path.write_text("", encoding="utf-8")
        return
    fields = ["file_id", "doc_id", "path", "library_path", "ext", "mime", "size",
              "size_human", "sha256", "readable", "permission_scope", "role",
              "source", "version", "chain_id", "is_current", "duplicate_of",
              "duplicate_kind", "extraction_status", "chars", "pages", "ocr"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for record in records:
            writer.writerow(record)


def _write_index(path: Path, library: dict) -> None:
    text_map = library.get("document_text", {})
    with path.open("w", encoding="utf-8") as handle:
        for doc in library.get("documents", []):
            payload = text_map.get(doc.get("doc_id")) or {}
            for block in payload.get("blocks", []) or []:
                record = {
                    "doc_id": doc.get("doc_id"),
                    "path": doc.get("path"),
                    "version": doc.get("version"),
                    "chain_id": doc.get("chain_id"),
                    "is_current": doc.get("is_current"),
                    "aliases": doc.get("aliases", []),
                    "recovered_from": [r["declared_path"] for r in library.get("recovery", [])
                                       if r.get("recovered_path") == doc.get("path")],
                    "block_id": block.get("block_id"),
                    "kind": block.get("kind"),
                    "section": block.get("section"),
                    "locator": block.get("locator"),
                    "text": block.get("text"),
                    "text_hash": block.get("text_hash"),
                    "ocr": block.get("ocr"),
                }
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _output_readme(canonical: dict) -> str:
    return f"""# Output guide — {canonical.get('case_id')}

`result.json` is the contract-projected deliverable.  `manifest.json` is the
full library inventory; `catalog.json` is the per-document metadata with
provenance; `evidence.json` is the citation table; `qa-report.md` is the
human-readable answer with exact quotes; `audit.json` is the self-check.

Files
-----
- result.json            contract-shaped final result (case_id, status, answers, evidence, ...)
- manifest.json          library manifest: files, hashes, permissions, duplicates, versions
- catalog.json           document metadata + source for each field
- evidence.json          E# -> file / version / locator / exact quote
- citations.json         contract-ready citation records (label/file/line/quote_sha256)
- supporting-passages.json ranked passages per question
- evidence-gaps.json     questions without above-threshold evidence
- conflicts.json         cross-source numeric/condition conflicts
- search-log.json        every subquery, hit count and miss reason
- operations-log.json    read-only operations and repair plan
- duplicates.json        content-hash duplicate groups
- versions.json          version chains and differences
- permissions.json       access scope and restricted files
- inventory.csv          flat inventory for spreadsheet review
- index.jsonl           paragraph-level index with locators
- six-dimensions.json    file types / metadata / directories / duplicates / versions / permissions
- qa-report.md           human-readable answer with [E#] citations
- audit.json             blocking checks, warnings, self-check
- process.json           runtime, model/network calls (deterministic run: 0/0)

Status: {canonical.get('status')} — {canonical.get('status_reason', '')}
"""
