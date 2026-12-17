"""Library inventory, metadata, duplicate/version/permission modelling.

This module is the "cataloguing" half of the Skill.  It reads the real files,
never a label, and produces a six-dimension manifest:

* file types
* metadata fields (each with a source)
* directory hierarchy
* duplicate files (content hash, not filename)
* version differences (hash + explicit notes + content similarity)
* permissions and provenance

All operations are read-only with respect to ``/input``.  Repairs are recorded
as an explicit, reviewable plan plus a generated index; nothing is silently
moved, renamed or overwritten.
"""

from __future__ import annotations

import csv
import difflib
import io
import json
import os
import re
import stat
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from casefile import Case
from common import (
    as_list,
    clamp,
    collapse_ws,
    extension_of,
    extract_numbers,
    extract_year,
    file_mode,
    first_nonempty,
    is_relative_to,
    json_dumps,
    minhash_signature, shingles, jaccard,
    mime_of,
    normalize_for_hash,
    normalize_text,
    parse_date,
    permission_scope,
    relpath,
    sha256_file,
    sha256_text,
    signature_similarity,
    size_human,
    stable_id,
    truncate,
    unique,
    version_token,
    write_json,
)

FIELD_ALIASES = {
    "title": ("title", "document_title", "name", "heading", "doc_title",
              "document_name", "标题", "题目"),
    "authors": ("authors", "author", "creator", "creators", "written_by", "prepared_by",
                "author_names", "writers", "contributors", "作者", "撰写人"),
    "year": ("year", "publication_year", "pub_year", "issued", "date_published",
             "published_year", "年份", "发表年份"),
    "doi": ("doi", "DOI", "digital_object_identifier"),
    "venue": ("venue", "journal", "conference", "publisher", "source_title"),
    "project": ("project", "project_id", "project_name", "project_code", "grant",
                "grant_id", "funding", "study", "项目", "课题", "基金"),
    "instrument": ("instrument", "device", "equipment", "instrument_model", "model",
                   "仪器", "设备", "型号"),
    "data_type": ("data_type", "datatype", "data_kind", "type", "format",
                  "file_type", "数据类型"),
    "version": ("version", "revision", "edition", "release", "doc_version",
                "revision_label", "版本", "修订"),
    "date": ("date", "created", "modified", "publication_date", "last_modified"),
    "status": ("status", "state", "stage", "状态"),
    "rights": ("rights", "license", "licence", "copyright", "access", "权限", "许可"),
    "language": ("language", "lang"),
    "description": ("description", "abstract", "summary", "notes", "scope"),
    "tags": ("tags", "keywords", "subjects", "topics"),
    "sample_size": ("sample_size", "sample size", "samplesize", "n", "participants",
                    "subjects", "cases", "样本量", "样本数", "受试者"),
    "method": ("method", "methods", "procedure", "approach", "design",
               "study_design", "方法", "流程", "设计"),
    "source": ("source", "provenance", "origin", "provider", "collected_by",
               "来源", "出处"),
    "family": ("family", "doc_family", "work_id", "work", "document_family"),
}
FIELD_LOOKUP = {alias.casefold(): field for field, aliases in FIELD_ALIASES.items() for alias in aliases}
STANDARD_FIELDS = list(FIELD_ALIASES)

SOURCE_WEIGHT = {
    "case_manifest": 0.97,
    "declared": 0.94,
    "sidecar": 0.90,
    "file_metadata": 0.82,
    "content_pattern": 0.66,
    "version_note": 0.60,
    "filename_hint": 0.30,
}

SUSPICIOUS = re.compile(
    r"(?:^|[-_. ])(?:answer|answers|gold|rubric|score|scores|expected|solution|"
    r"checker|verifier|judge|reference_answer|groundtruth|ground_truth)(?:[-_. ]|$)",
    re.I,
)


def _norm_name(value: str) -> str:
    name = Path(str(value or "")).name
    name = re.sub(r"\.[A-Za-z0-9]{1,8}$", "", name)
    return re.sub(r"[\s_\-]+", "", name.casefold())


def _norm_path(value: str) -> str:
    text = str(value or "").replace("\\", "/")
    text = re.sub(r"^\./", "", text)
    text = re.sub(r"^/input/", "", text)
    text = re.sub(r"^input/", "", text)
    return text.strip("/").casefold()


def _sanitize_error(value: Any) -> str:
    text = str(value or "")
    text = re.sub(r"[A-Za-z]:\\[^'\"\s]+", "<path>", text)
    text = re.sub(r"(?<![\w/])/(?:[^'\"\s]+/)+([^'\"\s/]+)", r"\1", text)
    return text


def _as_text_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in re.split(r"[;,]", value) if part.strip()]
    if isinstance(value, list):
        output = []
        for item in value:
            if isinstance(item, dict):
                item = first_nonempty(item.get("name"), item.get("family"), item.get("text"),
                                      item.get("value"), "")
            if isinstance(item, str) and item.strip():
                output.append(item.strip())
        return output
    return [str(value)]


class LibraryBuilder:
    def __init__(self, case: Case, extractions: dict[str, dict]):
        self.case = case
        self.extractions = extractions
        self.generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        self.failures: list[dict] = []
        self.operations: list[dict] = []
        self.repairs: list[dict] = []
        self.recovery: list[dict] = []
        self.inventory: list[dict] = []
        self.documents: list[dict] = []
        self.directories: list[dict] = []
        self.by_abs: dict[str, dict] = {}
        self.by_doc: dict[str, dict] = {}

    # ------------------------------------------------------------------
    # Public entry

    def build(self) -> dict:
        self._inventory()
        self._directories()
        self._documents()
        self._metadata()
        self._aliases()
        self._duplicates()
        self._versions()
        self._permissions()
        self._repair_plan()
        return self._result()

    # ------------------------------------------------------------------
    # Inventory

    def _safe_hash(self, path: str, size: int) -> tuple[str | None, str | None]:
        if size > 200 * 1024 * 1024:
            return None, "hash_skipped_file_over_200mb"
        try:
            return sha256_file(path), None
        except PermissionError:
            return None, "permission_denied"
        except OSError as exc:
            return None, f"hash_error:{_sanitize_error(exc)}"

    def _readable(self, path: str) -> tuple[bool, str | None]:
        try:
            with open(path, "rb") as handle:
                handle.read(1)
            return True, None
        except PermissionError:
            return False, "permission_denied"
        except OSError as exc:
            return False, f"read_error:{_sanitize_error(exc)}"

    def _public_symlink_target(self, target: str | None) -> str | None:
        if not target:
            return None
        if is_relative_to(target, self.case.root):
            return relpath(target, self.case.root)
        return "<outside_case>"

    def _inventory(self) -> None:
        for index, item in enumerate(self.case.files, start=1):
            path = item["abs_path"]
            try:
                stat_result = os.lstat(path)
            except OSError as exc:
                self.failures.append({
                    "kind": "stat_error",
                    "path": item.get("rel_path", path),
                    "detail": _sanitize_error(exc),
                })
                continue
            size = int(stat_result.st_size)
            is_link = stat.S_ISLNK(stat_result.st_mode)
            if item.get("policy_denied"):
                readable, read_error = False, "policy_denied"
            elif is_link:
                readable, read_error = False, "symlink_not_followed"
            else:
                readable, read_error = self._readable(path)
            digest, hash_error = self._safe_hash(path, size) if readable else (None, read_error)
            mode = stat_result.st_mode
            record = {
                "file_id": f"F{index:03d}",
                "path": item.get("rel_path"),
                "library_path": relpath(path, self.case.library_root),
                "abs_path": path,
                "name": item.get("name"),
                "ext": extension_of(item.get("name", "")),
                "mime": mime_of(path),
                "size": size,
                "size_human": size_human(size),
                "mtime": stat_result.st_mtime,
                "modified": datetime.fromtimestamp(stat_result.st_mtime, timezone.utc)
                .replace(microsecond=0).isoformat(),
                "mode": file_mode(mode),
                "permission_scope": permission_scope(mode),
                "readable": readable,
                "read_error": read_error,
                "sha256": digest,
                "hash_error": hash_error,
                "role": item.get("role", "document"),
                "declared": bool(item.get("declared")),
                "declared_pointer": item.get("declared_pointer"),
                "declared_id": item.get("declared_id"),
                "declared_title": item.get("declared_title"),
                "declared_version": item.get("declared_version"),
                "source": "declared" if item.get("declared") else "filesystem_scan",
                "symlink": bool(item.get("symlink") or is_link),
                "symlink_target": self._public_symlink_target(item.get("symlink_target")),
                "included_in_index": item.get("role") in ("document", "admin") and readable,
                "exclusion_reason": item.get("exclusion_reason"),
                "doc_id": None,
                "duplicate_of": None,
                "duplicate_kind": None,
                "version": None,
                "version_label": None,
                "chain_id": None,
                "is_current": None,
                "extraction_status": "denied" if is_link else None,
                "text_status": "denied" if is_link else None,
                "text_available": False if is_link else None,
                "chars": 0,
                "pages": 0,
                "ocr": False,
                "error": None,
            }
            extraction = self.extractions.get(path)
            if extraction:
                record["extraction_status"] = extraction.get("status")
                record["text_status"] = extraction.get("status")
                record["chars"] = extraction.get("chars", 0)
                record["pages"] = extraction.get("pages") or 0
                record["ocr"] = bool(extraction.get("ocr"))
                record["error"] = _sanitize_error(extraction.get("error"))
                record["text_available"] = bool(
                    extraction.get("full_text", "").strip()
                    and extraction.get("status") in ("ok", "ocr", "binary_strings")
                )
                if not record["text_available"]:
                    record["included_in_index"] = False
                if extraction.get("status") in ("error", "denied", "no_text_layer",
                                                "unsupported_binary", "empty"):
                    if extraction.get("status") == "denied":
                        record["readable"] = False
                        record["read_error"] = _sanitize_error(extraction.get("error"))
                        record["included_in_index"] = False
                    if extraction.get("status") == "error":
                        self.failures.append({
                            "kind": "extraction_error",
                            "path": record["path"],
                            "detail": extraction.get("error"),
                        })
            self.inventory.append(record)
            self.by_abs[path] = record

        # Declared-but-missing material: try a conservative basename/path
        # recovery, never a content guess.
        for missing in self.case.declared_missing:
            recovered = self._recover_missing(missing)
            if not recovered:
                self.failures.append({
                    "kind": "missing_declared_material",
                    "path": missing.get("path"),
                    "detail": "declared path does not exist and no unique authorized match was found",
                })
            self.recovery.append({
                "declared_path": missing.get("path"),
                "pointer": missing.get("pointer"),
                "recovered": bool(recovered),
                "recovered_path": recovered.get("path") if recovered else None,
                "method": missing.get("method", "none"),
                "sha256": recovered.get("sha256") if recovered else None,
                "note": "path recovery only; no content was invented",
            })

    def _recover_missing(self, missing: dict) -> dict | None:
        declared = str(missing.get("path") or "").replace("\\", "/")
        basename = Path(declared).name.casefold()
        if self.case.policy_denied(declared):
            return None
        eligible = [r for r in self.inventory if r["role"] in ("document", "admin")
                    and r.get("readable") and not r.get("symlink")]
        expected = str(missing.get("expected_hash") or "").casefold()
        target = self.case.aliases.get(self.case._alias_key(declared))
        if expected:
            candidates = [r for r in eligible if r.get("sha256") == expected]
            method = "declared_sha256"
        elif target:
            candidates = [r for r in eligible if ("/" + _norm_path(r["path"])).endswith("/" + _norm_path(target))]
            method = "explicit_alias"
        else:
            candidates = [r for r in eligible if r["name"].casefold() == basename]
            method = "unique_basename"
        if len(candidates) == 1:
            record = candidates[0]
            missing["method"] = method
            self.operations.append({"action": "restore_index_reference", "source": declared,
                                    "target": record["path"], "method": method, "sha256": record.get("sha256")})
            record["source"] = "recovered"
            return record
        if len(candidates) > 1:
            self.failures.append({
                "kind": "ambiguous_recovery",
                "path": declared,
                "detail": f"{len(candidates)} matches; no unique recovery",
                "candidates": [record["path"] for record in candidates],
            })
        return None

    # ------------------------------------------------------------------
    # Directories

    def _directories(self) -> None:
        root = self.case.library_root
        if not root.exists():
            self.failures.append({"kind": "library_root_missing", "path": str(root)})
            return
        entries: dict[str, dict] = {}

        def visit(directory: Path) -> None:
            try:
                stat_result = directory.stat()
                readable = bool(stat_result.st_mode & 0o400)
                error = None
            except OSError as exc:
                stat_result = None
                readable = False
                error = str(exc)
            relative = relpath(directory, self.case.root)
            entries[str(directory)] = {
                "path": relative,
                "library_path": relpath(directory, root),
                "depth": 0 if directory == root else len(Path(relpath(directory, root)).parts),
                "readable": readable,
                "error": error,
                "file_count": 0,
                "total_bytes": 0,
                "empty": True,
                "children": [],
            }
            try:
                children = sorted(directory.iterdir(), key=lambda item: item.name.casefold())
            except (PermissionError, OSError) as exc:
                entries[str(directory)]["error"] = _sanitize_error(exc)
                self.failures.append({"kind": "directory_unreadable",
                                      "path": relative, "detail": str(exc)})
                return
            for child in children:
                if child.is_dir() and not child.is_symlink() and child.name not in {
                    ".git", "__pycache__", "node_modules", ".venv", "venv",
                }:
                    visit(child)
                    entries[str(directory)]["children"].append(relpath(child, self.case.root))
            if directory != root:
                entries[str(directory)]["empty"] = not any(
                    record["role"] != "control" and Path(record["abs_path"]).parent == directory
                    for record in self.inventory
                )

        visit(root)
        for record in self.inventory:
            parent = Path(record["abs_path"]).parent
            while str(parent) in entries or parent == root or str(parent).startswith(str(root)):
                entry = entries.get(str(parent))
                if not entry:
                    break
                entry["file_count"] += 1
                entry["total_bytes"] += record["size"]
                parent = parent.parent
        self.directories = sorted(entries.values(), key=lambda row: row["path"].casefold())

    # ------------------------------------------------------------------
    # Documents

    def _documents(self) -> None:
        included = [record for record in self.inventory
                    if record["role"] in ("document", "admin") and record["readable"]]
        used_ids: set[str] = set()
        for record in included:
            extraction = self.extractions.get(record["abs_path"], {})
            declared_id = record.get("declared_id")
            doc_id = str(declared_id).strip() if declared_id else ""
            if not doc_id or doc_id in used_ids:
                doc_id = f"D{len(self.documents) + 1:03d}"
            while doc_id in used_ids:
                doc_id += "x"
            used_ids.add(doc_id)
            record["doc_id"] = doc_id
            blocks = []
            for block in extraction.get("blocks", []):
                block = dict(block)
                block["doc_id"] = doc_id
                block["path"] = record["path"]
                block["block_id"] = f"{doc_id}-{block.get('block_id', 'B0000')}"
                blocks.append(block)
            title = first_nonempty(
                record.get("declared_title"),
                extraction.get("metadata", {}).get("title"),
                self._first_heading(blocks),
                Path(record["name"]).stem,
            )
            doc = {
                "doc_id": doc_id,
                "file_id": record["file_id"],
                "path": record["path"],
                "library_path": record["library_path"],
                "abs_path": record["abs_path"],
                "name": record["name"],
                "title": collapse_ws(str(title)) if title else Path(record["name"]).stem,
                "ext": record["ext"],
                "mime": record["mime"],
                "size": record["size"],
                "sha256": record["sha256"],
                "modified": record["modified"],
                "mtime": record["mtime"],
                "role": record["role"],
                "source": record["source"],
                "declared": record["declared"],
                "status": extraction.get("status", "empty"),
                "text_status": extraction.get("status", "empty"),
                "text_available": bool(extraction.get("full_text", "").strip()),
                "error": _sanitize_error(extraction.get("error")),
                "pages": extraction.get("pages"),
                "chars": extraction.get("chars", 0),
                "ocr": bool(extraction.get("ocr")),
                "ocr_engine": extraction.get("ocr_engine"),
                "truncated": bool(extraction.get("truncated")),
                "text": extraction.get("full_text", ""),
                "blocks": blocks,
                "metadata": {},
                "metadata_flat": {},
                "metadata_missing": [],
                "aliases": [],
                "version": None,
                "version_label": None,
                "chain_id": None,
                "is_current": None,
                "supersedes": [],
                "superseded_by": [],
                "is_duplicate": False,
                "duplicate_of": None,
                "duplicate_kind": None,
                "duplicate_paths": [],
                "permission": {
                    "readable": record["readable"],
                    "mode": record["mode"],
                    "scope": record["permission_scope"],
                    "restricted": False,
                    "reason": None,
                },
                "warnings": extraction.get("warnings", []),
            }
            self.documents.append(doc)
            self.by_doc[doc_id] = doc
        self.documents.sort(key=lambda row: row["path"].casefold())

    @staticmethod
    def _first_heading(blocks: list[dict]) -> str:
        for block in blocks:
            if block.get("kind") == "heading" and block.get("text"):
                return block["text"]
        for block in blocks:
            text = collapse_ws(block.get("text", ""))
            if 3 <= len(text) <= 160:
                return text
        return ""

    # ------------------------------------------------------------------
    # Metadata

    def _record_for_doc(self, doc: dict) -> dict | None:
        candidates = []
        doc_path = _norm_path(doc["path"])
        doc_name = _norm_name(doc["name"])
        doc_title = _norm_name(doc["title"])
        for record in self.case.metadata_records:
            values = []
            for key in ("path", "file", "filename", "file_path", "name", "source",
                        "document_id", "doc_id", "document_name", "document_title"):
                if isinstance(record.get(key), str):
                    values.append(record[key])
            for value in values:
                normalized = _norm_path(value)
                if normalized and (normalized == doc_path or doc_path.endswith("/" + normalized)
                                   or normalized.endswith("/" + doc_path)):
                    candidates.append((2, record))
                    break
                if _norm_name(value) in (doc_name, doc_title):
                    candidates.append((1, record))
                    break
            if record.get("id") == doc["doc_id"] or record.get("doc_id") == doc["doc_id"]:
                candidates.append((3, record))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]

    def _metadata(self) -> None:
        sidecar_records = self._sidecar_records()
        for doc in self.documents:
            fields: dict[str, list[dict]] = defaultdict(list)
            record = self._record_for_doc(doc)
            if record:
                for key, value in record.items():
                    field = FIELD_LOOKUP.get(str(key).casefold())
                    if field and value not in (None, "", [], {}):
                        fields[field].append({
                            "value": value,
                            "source": record["_source"]+"/"+str(key).replace("~","~0").replace("/","~1"),
                            "method": "case_manifest",
                            "confidence": SOURCE_WEIGHT["case_manifest"],
                        })
            extraction = self.extractions.get(doc["abs_path"], {})
            for key, value in (extraction.get("metadata") or {}).items():
                field = FIELD_LOOKUP.get(str(key).casefold())
                if field and value not in (None, "", [], {}):
                    fields[field].append({
                        "value": value,
                        "source": doc["path"],
                        "method": "file_metadata",
                        "confidence": SOURCE_WEIGHT["file_metadata"],
                    })
            for record in sidecar_records:
                if self._sidecar_matches(record, doc):
                    for key, value in record.items():
                        field = FIELD_LOOKUP.get(str(key).casefold())
                        if field and value not in (None, "", [], {}):
                            fields[field].append({
                                "value": value,
                                "source": record.get("_source_path", "sidecar"),
                                "method": "sidecar",
                                "row":record.get("_source_row"),
                                "column":key,
                                "confidence": SOURCE_WEIGHT["sidecar"],
                            })
            self._content_patterns(doc, fields)
            token = version_token(doc["name"])
            if token:
                fields["version"].append({
                    "value": token["label"],
                    "source": doc["path"],
                    "method": "filename_hint",
                    "confidence": SOURCE_WEIGHT["filename_hint"],
                    "token": token,
                })
            if doc.get("declared_version"):
                fields["version"].append({
                    "value": doc["declared_version"],
                    "source": "case.json",
                    "method": "case_manifest",
                    "confidence": SOURCE_WEIGHT["case_manifest"],
                })
            # A heading is better evidence than a filename hint.
            if not fields.get("title") and doc.get("title"):
                fields["title"].append({
                    "value": doc["title"],
                    "source": doc["path"],
                    "method": "content_heading",
                    "confidence": 0.72,
                })
            # Last resort: filename stem, explicitly low confidence.
            if not fields.get("title"):
                fields["title"].append({
                    "value": Path(doc["name"]).stem,
                    "source": doc["path"],
                    "method": "filename_hint",
                    "confidence": SOURCE_WEIGHT["filename_hint"],
                })
            resolved, conflicts = self._resolve_fields(fields)
            doc["metadata"] = resolved
            doc["metadata_flat"] = {field: entry["value"] for field, entry in resolved.items()}
            doc["metadata_conflicts"] = conflicts
            doc["metadata_missing"] = [
                field for field in ("title", "authors", "year", "version", "source", "rights")
                if field not in resolved
            ]
            if conflicts:
                self.failures.append({
                    "kind": "metadata_conflict",
                    "path": doc["path"],
                    "detail": f"{len(conflicts)} field conflict(s)",
                    "fields": [conflict["field"] for conflict in conflicts],
                })
            # Version from metadata, if present.
            version_value = first_nonempty(
                doc["metadata_flat"].get("version"), doc.get("declared_version"),
            )
            if version_value:
                doc["version"] = str(version_value)
                doc["version_label"] = str(version_value)

    def _resolve_fields(self, fields: dict[str, list[dict]]) -> tuple[dict, list[dict]]:
        resolved: dict[str, dict] = {}
        conflicts: list[dict] = []
        for field, candidates in fields.items():
            normalised = []
            for candidate in candidates:
                value = candidate["value"]
                if field == "authors":
                    value = _as_text_list(value)
                elif field in ("tags", "keywords"):
                    value = _as_text_list(value)
                elif field == "year":
                    value = extract_year(value)
                elif field in ("description", "title", "name"):
                    value = collapse_ws(str(value))
                elif field == "version":
                    value = collapse_ws(str(value))
                if value in (None, "", []):
                    continue
                candidate = dict(candidate)
                candidate["value"] = value
                candidate["confidence"] = round(clamp(candidate.get("confidence", 0.5)), 3)
                normalised.append(candidate)
            if not normalised:
                continue
            normalised.sort(key=lambda item: (item.get("confidence", 0), len(str(item.get("value"))))
                            , reverse=True)
            primary = normalised[0]
            resolved[field] = {
                "value": primary["value"],
                "confidence": primary["confidence"],
                "source": primary.get("source"),
                "method": primary.get("method"),
                **{k:primary[k] for k in ("row","column") if primary.get(k) is not None},
            }
            distinct = []
            for candidate in normalised[1:]:
                key = json_dumps(candidate["value"], indent=0)
                if key not in distinct and candidate["value"] != primary["value"]:
                    distinct.append(key)
            if distinct:
                conflicts.append({
                    "field": field,
                    "primary": {"value": primary["value"], "source": primary.get("source"),
                                "method": primary.get("method")},
                    "alternatives": [
                        {"value": candidate["value"], "source": candidate.get("source"),
                         "method": candidate.get("method"), "confidence": candidate.get("confidence"),
                         **{k:candidate[k] for k in ("row","column") if candidate.get(k) is not None}}
                        for candidate in normalised[1:]
                        if candidate["value"] != primary["value"]
                    ][:5],
                })
        return resolved, conflicts

    def _content_patterns(self, doc: dict, fields: dict[str, list[dict]]) -> None:
        text = doc.get("text", "")
        if not text:
            return
        doi_match = re.search(r"\b10\.\d{4,9}/[^\s<>\"'“”]+", text)
        if doi_match and not fields.get("doi"):
            fields["doi"].append({
                "value": doi_match.group(0).rstrip(".,;"),
                "source": doc["path"],
                "method": "content_pattern",
                "confidence": SOURCE_WEIGHT["content_pattern"],
                "locator": {"char_start": doi_match.start(), "char_end": doi_match.end()},
            })
        if not fields.get("authors"):
            match = re.search(r"(?im)^\s*(?:authors?|by|作者)\s*[:：]\s*(.+)$", text)
            if match:
                fields["authors"].append({
                    "value": _as_text_list(match.group(1)),
                    "source": doc["path"],
                    "method": "content_pattern",
                    "confidence": SOURCE_WEIGHT["content_pattern"],
                    "locator": {"char_start": match.start(1), "char_end": match.end(1)},
                })
        if not fields.get("year"):
            match = re.search(r"(?im)^\s*(?:year|年份|发表年份)\s*[:：]\s*((?:19|20)\d{2})\b", text)
            if match:
                fields["year"].append({
                    "value": int(match.group(1)),
                    "source": doc["path"],
                    "method": "content_pattern",
                    "confidence": SOURCE_WEIGHT["content_pattern"],
                    "locator": {"char_start": match.start(1), "char_end": match.end(1)},
                })
        if not fields.get("sample_size"):
            match = re.search(
                r"(?i)\b(?:sample size|n\s*=|participants?|subjects?|样本量|样本数|受试者)\D{0,24}"
                r"(\d{1,6})\b", text)
            if not match:
                # "60 participants" / "30 人" (number before the noun) is
                # extremely common and must not be missed.
                match = re.search(
                    r"(?i)\b(\d{1,6})\s*(?:participants?|subjects?|samples?|"
                    r"人|名|例)\b", text)
            if match:
                value = int(match.group(1))
                fields["sample_size"].append({
                    "value": value,
                    "source": doc["path"],
                    "method": "content_pattern",
                    "confidence": SOURCE_WEIGHT["content_pattern"],
                    "locator": {"char_start": match.start(1), "char_end": match.end(1)},
                })

    # -- sidecar -------------------------------------------------------

    def _sidecar_records(self) -> list[dict]:
        records: list[dict] = []
        for record in self.inventory:
            if record["role"] != "admin" or not record["readable"]:
                continue
            suffix = record["ext"]
            if suffix not in (".csv", ".tsv", ".json", ".jsonl"):
                continue
            if record["size"] > 5 * 1024 * 1024:
                continue
            try:
                text = Path(record["abs_path"]).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            try:
                if suffix in (".csv", ".tsv"):
                    parsed = list(csv.DictReader(io.StringIO(text),
                                                 delimiter="\t" if suffix == ".tsv" else ","))
                    for index, row in enumerate(parsed, start=2):
                        row = {str(key).strip(): value for key, value in row.items() if key}
                        row["_source_path"] = record["path"]
                        row["_source_row"] = index
                        records.append(row)
                elif suffix == ".jsonl":
                    for index, line in enumerate(text.splitlines(), start=1):
                        if not line.strip():
                            continue
                        value = json.loads(line)
                        if isinstance(value, dict):
                            value["_source_path"] = record["path"]
                            value["_source_row"] = index
                            records.append(value)
                else:
                    value = json.loads(text)
                    if isinstance(value, list):
                        for index, item in enumerate(value, start=1):
                            if isinstance(item, dict):
                                item["_source_path"] = record["path"]
                                item["_source_row"] = index
                                records.append(item)
                    elif isinstance(value, dict):
                        candidate_lists = [item for item in value.values()
                                           if isinstance(item, list) and item and isinstance(item[0], dict)]
                        if candidate_lists:
                            for index, item in enumerate(candidate_lists[0], start=1):
                                item["_source_path"] = record["path"]
                                item["_source_row"] = index
                                records.append(item)
                        else:
                            value["_source_path"] = record["path"]
                            records.append(value)
            except (ValueError, csv.Error):
                continue
        return records

    @staticmethod
    def _sidecar_matches(record: dict, doc: dict) -> bool:
        values = [str(record.get(key) or "") for key in
                  ("path", "file", "filename", "file_path", "name", "document", "source",
                   "document_id", "doc_id", "document_name", "document_title")]
        values = [value for value in values if value]
        if not values:
            return False
        doc_path = _norm_path(doc["path"])
        doc_name = _norm_name(doc["name"])
        doc_title = _norm_name(doc["title"])
        for value in values:
            normalized = _norm_path(value)
            if normalized and (normalized == doc_path or doc_path.endswith("/" + normalized)
                               or normalized.endswith("/" + doc_path)):
                return True
            if _norm_name(value) in (doc_name, doc_title):
                return True
        return False

    # ------------------------------------------------------------------
    # Aliases

    def _aliases(self) -> None:
        if not self.case.aliases:
            return
        lookups: dict[str, list[dict]] = defaultdict(list)
        for doc in self.documents:
            keys = {
                _norm_name(doc["name"]), _norm_name(doc["title"]),
                _norm_path(doc["path"]), _norm_path(doc["library_path"]),
                str(doc["doc_id"]).casefold(),
            }
            for key in keys:
                if key:
                    lookups[key].append(doc)
        resolved = 0
        for alias, target in self.case.aliases.items():
            candidates = []
            for key in (alias, _norm_name(target), _norm_path(target), str(target).casefold()):
                candidates.extend(lookups.get(key, []))
            candidates = unique(candidates)
            if len(candidates) == 1:
                doc = candidates[0]
                if alias not in doc["aliases"]:
                    doc["aliases"].append(alias)
                resolved += 1
                self.operations.append({
                    "action": "resolve_alias",
                    "source": alias,
                    "target": doc["path"],
                    "result": "resolved",
                    "evidence": "case alias map",
                })
            else:
                self.failures.append({
                    "kind": "alias_unresolved" if not candidates else "alias_ambiguous",
                    "alias": alias,
                    "target": target,
                    "detail": "no unique document match",
                })

    # ------------------------------------------------------------------
    # Duplicates

    def _duplicates(self) -> None:
        groups: list[dict] = []
        docs = [doc for doc in self.documents if doc.get("sha256")]
        # Exact file-hash groups.
        by_hash: dict[str, list[dict]] = defaultdict(list)
        for doc in docs:
            by_hash[doc["sha256"]].append(doc)
        exact_groups = [items for items in by_hash.values() if len(items) > 1]
        # Text-equality groups (same content, different file wrapper).
        by_text: dict[str, list[dict]] = defaultdict(list)
        for doc in docs:
            # Mathematical operators, signs, decimal points and case carry meaning.
            normalized = re.sub(r"\s+", " ", doc.get("text", "")).strip()
            if len(normalized) >= 100:
                by_text[sha256_text(normalized)].append(doc)
        text_groups = [items for items in by_text.values() if len(items) > 1]
        # Near-duplicate pairs, conservative.
        near_pairs = []
        signatures={}
        exact_mode=sum(len(d.get("text","")) for d in docs)<=250000
        cached={}
        def grams(doc):
            key=doc["sha256"]
            if key not in cached:
                value=shingles(doc.get("text",""))
                if not exact_mode and len(value)>25000:
                    return value
                if not exact_mode and len(cached)>=6:
                    cached.pop(next(iter(cached)))
                cached[key]=value
            return cached[key]
        def signature(doc):
            if doc["sha256"] not in signatures:
                signatures[doc["sha256"]]=minhash_signature(doc.get("text",""))
            return signatures[doc["sha256"]]
        for index, left in enumerate(docs):
            if len(normalize_for_hash(left.get("text", ""))) < 200:
                continue
            for right in docs[index + 1:]:
                if left["sha256"] == right["sha256"]:
                    continue
                if self._same_chain(left, right):
                    continue
                # Near-duplicate suggestions are only useful for same-format
                # prose documents.  CSV/JSON tables and cross-format pairs
                # produce false positives from shared numbers/headers.
                if left.get("role") != right.get("role"):
                    continue
                if left.get("ext") != right.get("ext"):
                    continue
                if left.get("ext") in (".csv", ".tsv", ".json", ".jsonl", ".xlsx", ".xls"):
                    continue
                if self._strip_version(left["path"]) == self._strip_version(right["path"]):
                    continue
                if not exact_mode and signature_similarity(signature(left),signature(right))<0.65:
                    continue
                x,y=grams(left),grams(right)
                if min(len(x),len(y))<0.90*max(len(x),len(y)):
                    continue
                similarity=jaccard(x,y)
                if similarity >= 0.90:
                    near_pairs.append((left, right, similarity))

        group_index = 0
        assigned: dict[str, str] = {}
        exact_member_sets = {frozenset(member["doc_id"] for member in members)
                             for members in exact_groups}
        for kind, items in (("exact_sha256", exact_groups), ("identical_text", text_groups)):
            for members in items:
                if kind == "identical_text" and frozenset(
                        member["doc_id"] for member in members) in exact_member_sets:
                    continue
                # Chains are built later. Use the already resolved provenance.
                scopes = {(str((m.get("metadata_flat") or {}).get("project") or "").strip().casefold(),
                           str(m.get("version") or "").casefold(), m.get("role")) for m in members}
                retain = len(scopes) > 1
                group_index += 1
                canonical = self._choose_canonical(members)
                group_id = f"G{group_index:03d}"
                member_paths = [member["path"] for member in members]
                for member in members:
                    if retain:
                        continue
                    member["is_duplicate"] = member["doc_id"] != canonical["doc_id"]
                    member["duplicate_of"] = canonical["doc_id"] if member["is_duplicate"] else None
                    member["duplicate_kind"] = kind if member["is_duplicate"] else None
                    member["duplicate_paths"] = [path for path in member_paths if path != member["path"]]
                    if member["is_duplicate"]:
                        assigned[member["doc_id"]] = canonical["doc_id"]
                        record = self.by_abs.get(member["abs_path"])
                        if record:
                            record["duplicate_of"] = canonical["doc_id"]
                            record["duplicate_kind"] = kind
                groups.append({
                    "group_id": group_id,
                    "kind": kind,
                    "canonical_doc_id": canonical["doc_id"],
                    "canonical_path": canonical["path"],
                    "members": member_paths,
                    "sha256": members[0].get("sha256") if kind == "exact_sha256" else None,
                    "retained_for_provenance": retain,
                    "evidence": "identical SHA-256" if kind == "exact_sha256" else
                    "identical normalised text (different container hash)",
                    "action": "keep distinct project or version records searchable" if retain else
                              "keep one canonical copy; others marked duplicate, not deleted",
                })
        for index, (left, right, similarity) in enumerate(near_pairs, start=1):
            group_id = f"GN{index:03d}"
            groups.append({
                "group_id": group_id,
                "kind": "near_duplicate_unmerged",
                "canonical_doc_id": left["doc_id"],
                "canonical_path": left["path"],
                "members": [left["path"], right["path"]],
                "similarity": round(similarity, 4),
                "evidence": "Exact Jaccard similarity of token shingles; not merged automatically",
                "action": "reported for human review; not silently merged",
            })
        self.duplicate_groups = groups
        self.duplicate_assignment = assigned

    @staticmethod
    def _version_key(doc: dict) -> str:
        return f"{doc.get('chain_id') or ''}:{doc.get('version') or ''}"

    @staticmethod
    def _same_chain(left: dict, right: dict) -> bool:
        return bool(left.get("chain_id") and left.get("chain_id") == right.get("chain_id"))

    @staticmethod
    def _choose_canonical(members: list[dict]) -> dict:
        def key(doc: dict) -> tuple:
            metadata_count = sum(1 for value in (doc.get("metadata") or {}).values()
                                 if value.get("value") not in (None, "", []))
            return (
                -int(bool(doc.get("is_current"))),
                -int(doc.get("role") == "document"),
                -metadata_count,
                len(Path(doc["path"]).parts),
                doc["path"],
            )
        return sorted(members, key=key)[0]

    # ------------------------------------------------------------------
    # Versions

    def _versions(self) -> None:
        notes = self._version_note_text()
        explicit = self._explicit_version_relations(notes)
        families: dict[str, list[dict]] = defaultdict(list)
        for doc in self.documents:
            # Administrative sidecars (metadata.csv, version_note.md) describe
            # documents but are not members of a document version chain.
            # Duplicate copies are also excluded; they are recorded separately.
            if doc.get("role") != "document" or doc.get("duplicate_of"):
                continue
            family = self._family_key(doc)
            families[family].append(doc)
        # Explicit version notes are authoritative even when the filenames use
        # different stems (draft1.md -> final_version.md).  Union their families.
        if explicit:
            parent = {family: family for family in families}

            def find(item: str) -> str:
                while parent.get(item, item) != item:
                    parent[item] = parent.get(parent[item], parent[item])
                    item = parent[item]
                return item

            def union(left: str, right: str) -> None:
                left_root, right_root = find(left), find(right)
                if left_root != right_root:
                    parent[right_root] = left_root

            for relation in explicit:
                left_doc = self.by_doc.get(relation["new_id"])
                right_doc = self.by_doc.get(relation["old_id"])
                if not left_doc or not right_doc or left_doc is right_doc:
                    continue
                left_family = self._family_key(left_doc)
                right_family = self._family_key(right_doc)
                if left_family in parent and right_family in parent:
                    union(left_family, right_family)
            regrouped: dict[str, list[dict]] = defaultdict(list)
            for family, members in families.items():
                regrouped[find(family)].extend(members)
            families = regrouped
        chains = []
        chain_index = 0
        for family, members in sorted(families.items(), key=lambda item: item[0]):
            if len(members) < 2:
                continue
            if not self._plausible_chain(members, explicit):
                continue
            chain_index += 1
            chain_id = f"V{chain_index:03d}"
            ordered = sorted(members, key=lambda doc: self._version_sort_key(doc, notes))
            ordered,decisive=self._note_order(ordered,explicit)
            if not ordered:
                self.operations.append(dict(action="version_cycle",family=family,
                                            status="unresolved",paths=sorted(d["path"] for d in members)))
                continue
            for index, doc in enumerate(ordered):
                doc["chain_id"] = chain_id
                doc["version_order"] = index
                year_match = re.search(r"\b(19\d{2}|20\d{2})\b", doc["name"])
                year_label = f"year:{year_match.group(1)}" if year_match else None
                doc["version"] = first_nonempty(
                    doc.get("version"), doc.get("metadata_flat", {}).get("version"),
                    version_token(doc["name"])["label"] if version_token(doc["name"]) else None,
                    year_label,
                    f"v{index + 1}",
                )
                doc["version_label"] = str(doc["version"])
            current = ordered[-1] if decisive else self._choose_current(ordered, notes)
            for doc in ordered:
                doc["is_current"] = doc["doc_id"] == current["doc_id"]
                record = self.by_abs.get(doc["abs_path"])
                if record:
                    record["version"] = doc["version"]
                    record["version_label"] = doc["version_label"]
                    record["chain_id"] = chain_id
                    record["is_current"] = doc["is_current"]
            relations = []
            differences = []
            for index in range(1, len(ordered)):
                older = ordered[index - 1]
                newer = ordered[index]
                if older["version"] == newer["version"] and not self._pair_mentioned(older, newer, explicit):
                    if older.get("sha256") != newer.get("sha256"):
                        self.operations.append(dict(action="same_version_variants", status="review",
                             paths=[older["path"], newer["path"]], version=older["version"]))
                    continue
                supersedes, evidence = self._supersedes_evidence(newer, older, explicit, notes)
                newer["supersedes"].append(older["doc_id"])
                older["superseded_by"].append(newer["doc_id"])
                relations.append({
                    "from": newer["doc_id"],
                    "to": older["doc_id"],
                    "type": "supersedes",
                    "evidence": evidence,
                    "from_path": newer["path"],
                    "to_path": older["path"],
                })
                differences.append(self._difference(older, newer, evidence))
            chains.append({
                "chain_id": chain_id,
                "family": family,
                "current": current["doc_id"],
                "current_path": current["path"],
                "members": [doc["doc_id"] for doc in ordered],
                "member_paths": [doc["path"] for doc in ordered],
                "relations": relations,
                "differences": differences,
                "confidence": round(min(1.0, 0.55 + 0.15 * len(ordered)), 3),
                "notes": "order derived from explicit notes, version tokens, metadata date, then mtime",
            })
        self.version_chains = chains
        # Duplicate assignment requires content equality, already checked by _duplicates.

    def _family_key(self, doc: dict) -> str:
        project = str((doc.get("metadata_flat") or {}).get("project") or "").strip().casefold()
        key = self._unscoped_family_key(doc)
        return f"project:{len(project)}:{project}:{key}" if project else key

    def _unscoped_family_key(self, doc: dict) -> str:
        for source in (doc.get("metadata_flat") or {},):
            for key in ("family", "doc_family", "work_id"):
                value = source.get(key)
                if isinstance(value, str) and value.strip():
                    return f"explicit:{_norm_name(value)}"
        title = (doc.get("metadata_flat") or {}).get("title") or doc.get("title")
        # The first sentence may be inferred as a heading and change each revision.
        title_method = ((doc.get("metadata") or {}).get("title") or {}).get("method")
        stem = self._strip_version(doc.get("name", ""))
        if (title_method == "content_heading" and version_token(doc["name"])
                and len(stem) >= 3 and not (doc.get("metadata_flat") or {}).get("doi")):
            return f"revision:{Path(doc['path']).parent.as_posix()}/{stem}"
        stripped_title = self._strip_version(title)
        if len(stripped_title) >= 4:
            return f"title:{stripped_title}"
        stem = self._strip_version(doc.get("name", ""))
        if len(stem) >= 4:
            parent = Path(doc.get("path", "")).parent.as_posix()
            first = re.split(r"[^a-z0-9\u4e00-\u9fff]+", stem)
            first = next((part for part in first if len(part) >= 3), stem[:12])
            return f"file:{parent}/{first}"
        doi = (doc.get("metadata_flat") or {}).get("doi")
        if doi:
            return f"doi:{str(doi).casefold()}"
        return f"doc:{doc['doc_id']}"

    @staticmethod
    def _strip_version(value: Any) -> str:
        name = Path(str(value or "")).name
        name = re.sub(r"\.[A-Za-z0-9]{1,8}$", "", name).casefold()
        text = re.sub(r"[\s_\-]+", " ", name)
        text = re.sub(r"[()\[\]{}]", " ", text)
        text = re.sub(r"(?:19|20)\d{2}", " ", text)
        # Longest alternatives first: "revision" must not be eaten by "rev".
        text = re.sub(r"(?i)(?:^|[-_.\s])(?:revision|revised|version|rev|v|draft|final|"
                      r"copy|backup|old|new)\s*\d{0,3}(?:\.\d{1,3})*", " ", text)
        text = re.sub(r"第[一二三四五六七八九十百零〇\d]{1,3}版", " ", text)
        text = re.sub(r"(?i)current|latest|现行|最新", " ", text)
        text = re.sub(r"^\d+", " ", text)
        text = re.sub(r"\s+", "", text)
        return text.strip("-_") or _norm_name(str(value or ""))

    def _plausible_chain(self, members: list[dict], explicit: dict) -> bool:
        if len(members) < 2:
            return False
        # Explicit mention wins.
        for doc in members:
            for other in members:
                if doc is other:
                    continue
                if self._pair_mentioned(doc, other, explicit):
                    return True
        # Same non-empty title/DOI plus content similarity.
        titles = {self._strip_version((doc.get("metadata_flat") or {}).get("title") or doc["title"])
                  for doc in members}
        same_title = len(titles) == 1 and len(next(iter(titles))) >= 4
        tokens = [version_token(doc["name"]) for doc in members]
        # Shared opening lines and common templates do not establish chronology.
        if not any(tokens) and not any(d.get("version") for d in members):
            years = {str((d.get("metadata_flat") or {}).get("year") or "") for d in members}
            years.update(y for d in members for y in re.findall(r"(?:19|20)\d{2}",d["name"]))
            if len(years - {""}) < 2:
                return False
        same_base = len({self._strip_version(doc["name"]) for doc in members}) == 1
        if same_title or same_base or any(tokens):
            texts = [normalize_for_hash(doc.get("text", "")) for doc in members]
            if len(texts) >= 2:
                similarity = signature_similarity(minhash_signature(texts[0]),
                                                  minhash_signature(texts[1]))
                if similarity >= 0.35 or same_title or same_base:
                    return True
        return False

    def _version_sort_key(self, doc: dict, notes: str) -> tuple:
        metadata_version = str((doc.get("metadata_flat") or {}).get("version") or "")
        if re.fullmatch(r"\d{1,3}(?:\.\d{1,3})*", metadata_version):
            metadata_version = "v" + metadata_version
        token = version_token(metadata_version) or version_token(doc["name"])
        date = parse_date((doc.get("metadata_flat") or {}).get("date")
                          or (doc.get("metadata_flat") or {}).get("created"))
        token = token or {}
        rank = token.get("rank", 30)
        return (rank, token.get("suffix", ()), date or "0000-00-00", doc.get("mtime") or 0, doc["path"])

    @staticmethod
    def _choose_current(ordered: list[dict], notes: str) -> dict:
        for doc in reversed(ordered):
            metadata = doc.get("metadata_flat") or {}
            flags = " ".join(str(metadata.get(key, "")) for key in
                             ("status", "state", "current", "latest", "version"))
            if (not re.search(r"(?i)\b(?:not|non|no longer)[ -]+(?:current|latest|active)\b|非(?:现行|最新|当前)", flags)
                    and re.search(r"(?i)\b(?:current|latest|active)\b|现行|最新|当前", flags)):
                return doc
        for doc in reversed(ordered):
            if version_token(doc["name"]) and version_token(doc["name"])["label"] == "final":
                return doc
        return ordered[-1]

    def _version_note_text(self) -> str:
        parts = [note.get("text", "") for note in self.case.version_notes]
        # Administrative notes may also be PDFs/DOCX files that were extracted
        # after the case was loaded.
        for doc in self.documents:
            if doc.get("role") != "admin" or not doc.get("text"):
                continue
            if re.search(r"(?i)version|revision|history|changelog|change[-_]?log|"
                         r"notes?|readme|版本|修订|说明|历史", doc.get("name", "")):
                parts.append(doc["text"])
        return "\n".join(parts)

    def _explicit_version_relations(self, notes: str) -> list[dict]:
        # Resolve names only within authorized documents. Reject an ambiguous basename.
        names = defaultdict(set)
        for doc in self.documents:
            if doc.get("role") != "document" or doc.get("duplicate_of"):
                continue
            for name in (doc["path"],doc.get("library_path"),doc["name"]):
                if name:
                    names[name.casefold()].add(doc["doc_id"])
        file = r"([\w./-]+\.[a-z0-9]{1,6})"
        patterns = [
            (file+r"\s+(?:supersedes|replaces|superseded|replaced)\s+"+file, False),
            (file+r"\s*(?:取代了?|替代了?|替换了?)\s*"+file, False),
            (file+r"\s+(?:(?:is|was|has been)\s+)?(?:superseded|replaced)\s+by\s+"+file, True),
            (file+r"\s*(?:已被|被|由)\s*"+file+r"\s*(?:所)?(?:取代|替代|替换)", True),
            (file+r"\s*(?:->|→|=>)\s*"+file, True),
        ]
        relations=[]
        for pattern,reverse in patterns:
            for match in re.finditer(pattern,notes,re.I):
                a,b=match.groups()
                if reverse:
                    a,b=b,a
                newer,older=names[a.casefold()],names[b.casefold()]
                if len(newer)!=1 or len(older)!=1 or newer==older:
                    continue
                relations.append(dict(from_name=a,to_name=b,new_id=next(iter(newer)),
                                      old_id=next(iter(older)),evidence=truncate(match[0],180)))
        return relations

    @staticmethod
    def _note_order(ordered, relations):
        # Sort from superseded to superseding. A cycle cannot establish currency.
        pending={d["doc_id"]:set() for d in ordered}
        for edge in relations:
            new,old=edge["new_id"],edge["old_id"]
            if new in pending and old in pending:
                pending[new].add(old)
        if not any(pending.values()):
            return ordered,False
        output=[]
        unique=True
        while pending:
            ready=[key for key,prior in pending.items() if not prior]
            if not ready:
                return [],False
            unique=unique and len(ready)==1
            first=ready[0]
            output.append(first)
            del pending[first]
            for prior in pending.values():
                prior.discard(first)
        by_id={d["doc_id"]:d for d in ordered}
        return [by_id[key] for key in output],unique

    def _pair_mentioned(self, left: dict, right: dict, explicit: list[dict]) -> bool:
        return any({edge["new_id"],edge["old_id"]}=={left["doc_id"],right["doc_id"]}
                   for edge in explicit)

    def _supersedes_evidence(self, newer: dict, older: dict, explicit: list[dict],
                             notes: str) -> tuple[bool, str]:
        for relation in explicit:
            if relation["new_id"]==newer["doc_id"] and relation["old_id"]==older["doc_id"]:
                return True, f"version note: {relation['evidence']}"
        newer_token = version_token(newer["name"])
        older_token = version_token(older["name"])
        if newer_token and older_token:
            return True, (f"filename version tokens: {older_token['label']} -> "
                          f"{newer_token['label']}; content similarity checked")
        return True, "same document family; ordered by version token/date/mtime"

    @staticmethod
    def _difference(older: dict, newer: dict, evidence: str) -> dict:
        old_text = older.get("text", "")
        new_text = newer.get("text", "")
        old_sentences = [part.strip() for part in re.split(r"(?<=[。！？.!?])\s+", old_text) if part.strip()]
        new_sentences = [part.strip() for part in re.split(r"(?<=[。！？.!?])\s+", new_text) if part.strip()]
        matcher = difflib.SequenceMatcher(a=old_sentences, b=new_sentences, autojunk=False)
        added, removed = [], []
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag in ("replace", "insert"):
                added.extend(new_sentences[j1:j2])
            if tag in ("replace", "delete"):
                removed.extend(old_sentences[i1:i2])
        def useful(sentence: str) -> bool:
            text = collapse_ws(sentence)
            if len(text) < 25 or len(text) > 320:
                return False
            if re.match(r"(?i)^(authors?|year|project|instrument|data type|version|status|"
                        r"doi|title|#)\s*[:：]", text):
                return False
            if re.search(r"(?i)\b(authors?|year|project|instrument|version|status|doi)\s*:",
                         text[:220]) and text.count(":") >= 2:
                return False
            if text.count("|") >= 3 or text[:200].count("\n") >= 2:
                return False
            return True

        added = [item for item in added if useful(item)]
        removed = [item for item in removed if useful(item)]
        old_numbers = {item["value"] for item in extract_numbers(old_text)}
        new_numbers = {item["value"] for item in extract_numbers(new_text)}
        changed_numbers = sorted(new_numbers - old_numbers)
        removed_numbers = sorted(old_numbers - new_numbers)
        return {
            "from": older["doc_id"],
            "to": newer["doc_id"],
            "evidence": evidence,
            "chars_before": len(old_text),
            "chars_after": len(new_text),
            "chars_delta": len(new_text) - len(old_text),
            "added_sentences": [truncate(text, 220) for text in added[:5]],
            "removed_sentences": [truncate(text, 220) for text in removed[:5]],
            "added_count": len(added),
            "removed_count": len(removed),
            "new_numbers": changed_numbers[:20],
            "removed_numbers": removed_numbers[:20],
            "summary": (f"{len(added)} sentence(s) added, {len(removed)} removed; "
                        f"{len(changed_numbers)} new number(s), {len(removed_numbers)} removed"),
        }

    # ------------------------------------------------------------------
    # Permissions

    def _permissions(self) -> None:
        self.permission_entries = []
        for record in self.inventory:
            restricted = self.case.policy_denied(record["path"])
            reason = "case access restriction" if restricted else None
            entry = {
                "path": record["path"],
                "doc_id": record["doc_id"],
                "mode": record["mode"],
                "scope": record["permission_scope"],
                "readable": record["readable"],
                "restricted": restricted,
                "reason": reason,
                "source": record["source"],
                "symlink": record["symlink"],
            }
            self.permission_entries.append(entry)
            if record.get("doc_id") and record["doc_id"] in self.by_doc:
                doc = self.by_doc[record["doc_id"]]
                doc["permission"]["restricted"] = restricted
                doc["permission"]["reason"] = reason
                if not record["readable"]:
                    doc["permission"]["readable"] = False
        if not hasattr(self, "permission_entries"):
            self.permission_entries = []

    # ------------------------------------------------------------------
    # Repairs / operations

    def _repair_plan(self) -> None:
        seen = set()
        for group in getattr(self, "duplicate_groups", []):
            if group["kind"].startswith("near") or group.get("retained_for_provenance"):
                continue
            for member in group["members"]:
                if member == group["canonical_path"]:
                    continue
                key = ("duplicate", group["group_id"], member)
                if key in seen:
                    continue
                seen.add(key)
                self.repairs.append({
                    "action": "mark_duplicate",
                    "source": member,
                    "target": group["canonical_path"],
                    "reason": group["kind"],
                    "applied": False,
                    "note": "read-only case: duplicate is indexed once, not deleted",
                })
        for chain in getattr(self, "version_chains", []):
            self.repairs.append({
                "action": "link_version_chain",
                "source": chain["chain_id"],
                "target": chain["current_path"],
                "reason": f"{len(chain['members'])} versions; current={chain['current']}",
                "applied": False,
                "note": "chain is recorded; older versions are not cited as current",
            })
        for record in self.inventory:
            if not record["readable"]:
                self.repairs.append({
                    "action": "flag_unreadable",
                    "source": record["path"],
                    "target": None,
                    "reason": record.get("read_error") or "permission denied",
                    "applied": False,
                    "note": "reported in unprocessed list; not silently skipped",
                })
        for doc in self.documents:
            for field in doc.get("metadata_missing", []):
                self.repairs.append({
                    "action": "metadata_missing",
                    "source": doc["path"],
                    "target": field,
                    "reason": "no source-backed value found",
                    "applied": False,
                    "note": "left empty; not guessed from filename",
                })
        self.operations.extend({
            "action": repair["action"],
            "source": repair["source"],
            "target": repair["target"],
            "result": "planned" if not repair["applied"] else "applied",
            "evidence": repair["reason"],
        } for repair in self.repairs)

    # ------------------------------------------------------------------
    # Result

    def _six_dimensions(self) -> dict:
        file_types: dict[str, int] = defaultdict(int)
        for record in self.inventory:
            if record["role"] in ("document", "admin"):
                file_types[record["ext"]] += 1
        filled = {}
        for field in STANDARD_FIELDS:
            count = sum(1 for doc in self.documents
                        if (doc.get("metadata") or {}).get(field, {}).get("value") not in (None, "", []))
            filled[field] = {
                "filled": count,
                "total": len(self.documents),
                "fill_rate": round(count / len(self.documents), 3) if self.documents else 0.0,
            }
        max_depth = max((entry["depth"] for entry in self.directories), default=0)
        return {
            "file_types": {
                "counts": dict(sorted(file_types.items())),
                "distinct": len(file_types),
                "covered": len(file_types) > 0,
            },
            "metadata_fields": {
                "fields": filled,
                "standard_fields": STANDARD_FIELDS,
                "covered": any(item["filled"] for item in filled.values()),
            },
            "directory_hierarchy": {
                "directories": len(self.directories),
                "max_depth": max_depth,
                "empty_dirs": [entry["path"] for entry in self.directories if entry["empty"]],
                "covered": len(self.directories) > 0,
            },
            "duplicates": {
                "groups": len(getattr(self, "duplicate_groups", [])),
                "exact_groups": sum(1 for group in getattr(self, "duplicate_groups", [])
                                    if group["kind"] == "exact_sha256"),
                "covered": hasattr(self, "duplicate_groups"),
            },
            "version_differences": {
                "chains": len(getattr(self, "version_chains", [])),
                "covered": hasattr(self, "version_chains"),
            },
            "permissions_sources": {
                "entries": len(getattr(self, "permission_entries", [])),
                "unreadable": sum(1 for record in self.inventory if not record["readable"]),
                "no_text": sum(1 for record in self.inventory
                               if record.get("role") in ("document", "admin")
                               and record.get("readable") and not record.get("text_available")),
                "restricted": sum(1 for entry in getattr(self, "permission_entries", [])
                                  if entry.get("restricted")),
                "covered": hasattr(self, "permission_entries"),
            },
        }

    def _public_version_notes(self) -> list[dict]:
        output = []
        seen = set()
        for note in self.case.version_notes:
            key = (note.get("path"), note.get("text", "")[:120])
            if key in seen:
                continue
            seen.add(key)
            output.append({"source": note.get("source"), "path": note.get("path"),
                           "text": note.get("text", "")})
        for doc in self.documents:
            if doc.get("role") != "admin" or not doc.get("text"):
                continue
            if not re.search(r"(?i)version|revision|history|changelog|change[-_]?log|"
                             r"notes?|readme|版本|修订|说明|历史", doc.get("name", "")):
                continue
            key = (doc["path"], doc["text"][:120])
            if key in seen:
                continue
            seen.add(key)
            output.append({"source": doc["path"], "path": doc["path"],
                           "text": doc["text"]})
        return output

    def _public_documents(self) -> list[dict]:
        output = []
        for doc in self.documents:
            public = {key: value for key, value in doc.items() if key not in ("text", "blocks", "mtime")}
            output.append(public)
        return output

    def _result(self) -> dict:
        six = self._six_dimensions()
        all_files = len(self.inventory)
        readable = sum(1 for record in self.inventory if record["readable"])
        total_bytes = sum(record["size"] for record in self.inventory)
        return {
            "root": relpath(self.case.library_root, self.case.root),
            "relative_root": relpath(self.case.library_root, self.case.root),
            "stats": {
                "files": all_files,
                "documents": len(self.documents),
                "readable": readable,
                "unreadable": all_files - readable,
                "no_text": sum(1 for record in self.inventory
                               if record.get("role") in ("document", "admin")
                               and record.get("readable") and not record.get("text_available")),
                "total_bytes": total_bytes,
                "total_size": size_human(total_bytes),
                "max_depth": six["directory_hierarchy"]["max_depth"],
                "duplicate_groups": six["duplicates"]["groups"],
                "version_chains": len(getattr(self, "version_chains", [])),
            },
            "directories": self.directories,
            "files": self.inventory,
            "documents": self._public_documents(),
            "document_text": {
                doc["doc_id"]: {
                    "text": doc.get("text", ""),
                    "blocks": doc.get("blocks", []),
                } for doc in self.documents
            },
            "metadata_fields": six["metadata_fields"],
            "duplicates": {
                "groups": getattr(self, "duplicate_groups", []),
                "assignment": getattr(self, "duplicate_assignment", {}),
            },
            "version_chains": getattr(self, "version_chains", []),
            "permissions": getattr(self, "permission_entries", []),
            "version_notes": self._public_version_notes(),
            "aliases": self.case.aliases,
            "repairs": self.repairs,
            "recovery": self.recovery,
            "operations": self.operations,
            "failures": self.failures,
            "six_dimensions": six,
        }


def build_library(case: Case, extractions: dict[str, dict]) -> dict:
    builder = LibraryBuilder(case, extractions)
    return builder.build()
