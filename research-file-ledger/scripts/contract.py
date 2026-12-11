#!/usr/bin/env python3
"""Project the canonical result onto a case-declared output contract.

Cases differ in field names.  The canonical result is authoritative; this
module only renames/maps it, never invents values.  A contract field that has
no evidence becomes ``null`` and is listed in ``gaps`` — that is deliberate.
"""

from __future__ import annotations

from lib_core import deep_get

ALIASES = {
    "directory_tree": "directory_tree",
    "tree": "directory_tree",
    "tree_text": "directory_tree",
    "file_tree": "directory_tree",
    "layout": "directory_tree",
    "migration_table": "migration_table",
    "migration": "migration_table",
    "moves": "migration_table",
    "move_table": "migration_table",
    "file_moves": "migration_table",
    "metadata": "metadata",
    "metadata_table": "metadata",
    "metadata_fields": "metadata",
    "field_table": "metadata",
    "duplicates": "duplicates",
    "duplicate_groups": "duplicates",
    "dupe_table": "duplicates",
    "versions": "versions",
    "version_chains": "versions",
    "version_table": "versions",
    "archive": "archive",
    "archive_manifest": "archive_manifest",
    "manifest": "archive_manifest",
    "archived_files": "archive_manifest",
    "log": "operation_log",
    "logs": "operation_log",
    "operation_log": "operation_log",
    "journal": "operation_log",
    "unprocessed": "unprocessed",
    "skipped": "unprocessed",
    "unprocessed_items": "unprocessed",
    "failures": "unprocessed",
    "result": "main_result",
    "main_result": "main_result",
    "deliverable": "main_result",
    "summary": "summary",
    "status": "status",
    "case_id": "case_id",
    "uncertainty": "uncertainty",
    "limitations": "uncertainty",
    "evidence": "evidence",
    "self_check": "self_check",
    "quality": "self_check",
    "inputs": "inputs",
    "input_summary": "inputs",
    "statistics": "summary",
    "conflicts": "conflicts",
    "name_collisions": "name_collisions",
}

SCHEMA_KEYS = {"type", "description", "required", "schema", "dtype", "format",
               "example", "default", "items"}
TYPE_NAMES = {"string", "array", "object", "integer", "number", "boolean", "null"}


def _spec_path(field, spec):
    if isinstance(spec, str):
        if spec.strip().lower() in TYPE_NAMES:
            return ALIASES.get(field, field), None
        return ALIASES.get(spec, spec), None
    if isinstance(spec, dict):
        if any(key in spec for key in ("from", "source", "path")):
            source = spec.get("from") or spec.get("source") or spec.get("path")
            return ALIASES.get(source, source), spec.get("items") or spec.get("item")
        if any(key in spec for key in SCHEMA_KEYS):
            return ALIASES.get(field), None
        # A nested object describing sub-fields: map each of them.
        if all(isinstance(value, (str, dict)) for value in spec.values()):
            return None, None
    return ALIASES.get(field, field), None


def project(canonical, contract):
    """Return (projection, gaps); gaps explain every ``null`` in the projection."""
    if not isinstance(contract, dict) or not contract:
        return {}, []
    projection = {}
    gaps = []
    for field, spec in contract.items():
        path, items = _spec_path(field, spec)
        value = None
        if path:
            value = deep_get(canonical, path)
        elif isinstance(spec, dict):
            nested = {}
            for sub_field, sub_spec in spec.items():
                sub_path, _sub_items = _spec_path(sub_field, sub_spec)
                sub_value = deep_get(canonical, sub_path) if sub_path else None
                nested[sub_field] = sub_value
            value = nested
        if items and isinstance(value, list):
            value = [item.get(items) if isinstance(item, dict) else None
                     for item in value]
        if value is None:
            gaps.append({"field": field, "reason": "canonical 结果中无对应字段或值为空"})
        projection[field] = value
    return projection, gaps
