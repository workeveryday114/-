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
    "file_manifest": "migration_table",
    "file_list": "migration_table",
    "files": "migration_table",
    "inventory": "migration_table",
    "ingested_files": "migration_table",
    "moved_files": "migration_table",
    "directory_structure": "directory_tree",
    "tree_structure": "directory_tree",
    "folders": "directory_tree",
    "content": "content",
    "content_index": "content",
    "content_stats": "content",
    "fulltext": "content",
    "full_text": "content",
    "text_index": "content",
    "auto_queries": "auto_queries",
    "auto_search": "auto_queries",
    "admin_notes": "admin_notes",
    "current_version": "current_version",
    "current": "current_version",
    "active_version": "current_version",
    "current_file": "current_version",
    "metadata_records": "metadata",
    "metadata_entries": "metadata",
    "field_values": "metadata",
    "duplicate_files": "duplicates",
    "duplicates_table": "duplicates",
    "dedup_groups": "duplicates",
    "duplicate_groups_table": "duplicates",
    "version_history": "versions",
    "version_differences": "versions",
    "versions_table": "versions",
    "archive_package": "archive",
    "archived": "archive_manifest",
    "archive_entries": "archive_manifest",
    "operations": "operation_log",
    "operation_records": "operation_log",
    "change_log": "operation_log",
    "skipped_items": "unprocessed",
    "skipped_files": "unprocessed",
    "unprocessed_items": "unprocessed",
    "unprocessed_files": "unprocessed",
    "problems": "unprocessed",
    "issues": "unprocessed",
    "run_status": "status",
    "overall_status": "status",
    "execution_status": "status",
    "caseId": "case_id",
    "id": "case_id",
    "task_id": "case_id",
    "result_summary": "summary",
    "stats": "summary",
    "self_check": "self_check",
    "checks": "self_check",
    "quality_review": "self_check",
    "audit_result": "self_check",
    "uncertainty_notes": "uncertainty",
    "limitations": "uncertainty",
    "evidence_table": "evidence",
    "sources": "evidence",
    "案例编号": "case_id", "案例id": "case_id", "编号": "case_id",
    "状态": "status", "运行状态": "status",
    "目录树": "directory_tree", "目录结构": "directory_tree",
    "文件清单": "migration_table", "迁移表": "migration_table",
    "文件列表": "migration_table", "入库清单": "migration_table",
    "元数据": "metadata", "元数据表": "metadata", "字段清单": "metadata",
    "重复文件": "duplicates", "重复组": "duplicates", "重复项": "duplicates",
    "版本": "versions", "版本链": "versions", "版本关系": "versions",
    "归档": "archive", "归档清单": "archive_manifest", "归档包": "archive",
    "未处理": "unprocessed", "未处理清单": "unprocessed", "跳过": "unprocessed",
    "操作日志": "operation_log", "日志": "operation_log",
    "证据": "evidence", "不确定性": "uncertainty", "自检": "self_check",
    "摘要": "summary", "结果": "main_result",
    "内容": "content", "正文": "content", "全文": "content", "索引": "content",
}

SCHEMA_KEYS = {"type", "description", "required", "schema", "dtype", "format",
               "example", "default", "items"}
TYPE_NAMES = {"string", "array", "object", "integer", "number", "boolean", "null",
              "字符串", "数组", "对象", "整数", "数字", "布尔"}


def _spec_path(field, spec):
    alias = ALIASES.get(_normalise(field))
    if isinstance(spec, str):
        if spec.strip().lower() in TYPE_NAMES:
            return alias or field, None
        return ALIASES.get(spec, spec), None
    if isinstance(spec, dict):
        if any(key in spec for key in ("from", "source", "path")):
            source = spec.get("from") or spec.get("source") or spec.get("path")
            return ALIASES.get(source, source), spec.get("items") or spec.get("item")
        if any(key in spec for key in SCHEMA_KEYS):
            return alias or ALIASES.get(field), None
        # A nested object describing sub-fields: map each of them.
        if all(isinstance(value, (str, dict)) for value in spec.values()):
            return None, None
    return alias or ALIASES.get(field, field), None


def extract_contract(case):
    """Find the contract wherever a case puts it; return a plain dict."""
    if not isinstance(case, dict):
        return {}
    candidates = [case.get("output_contract"), case.get("contract"),
                  case.get("expected_output"), case.get("output_schema")]
    for parent in ("output", "submission", "expected", "result"):
        block = case.get(parent)
        if isinstance(block, dict):
            for key in ("contract", "output_contract", "fields", "schema"):
                if isinstance(block.get(key), (dict, list)):
                    candidates.append(block[key])
    for candidate in candidates:
        if isinstance(candidate, list) and candidate and all(isinstance(item, str) for item in candidate):
            return {str(item): None for item in candidate}
        if isinstance(candidate, dict) and candidate:
            if len(candidate) == 1:
                only_key, only_value = next(iter(candidate.items()))
                if only_key in ("contract", "fields", "outputs", "required") \
                        and isinstance(only_value, dict):
                    return only_value
            return candidate
    return {}


def _normalise(name):
    return str(name).strip().lower().replace(" ", "_").replace("-", "_")


def _task_value(answer, spec):
    """Prefer an explicit plan task result over an automatically derived field."""
    if not isinstance(answer, dict) or not answer.get("ok"):
        return None
    matches = answer.get("matches") or []
    if matches and isinstance(matches[0], dict) and "verdict" in matches[0]:
        kind = spec.get("type") if isinstance(spec, dict) else spec
        if kind in (None, "object", "dict"):
            return matches[0]
        if kind in ("string", "str"):
            return matches[0].get("conclusion")
        if kind in ("array", "list"):
            return [matches[0]]
    kind = spec.get("type") if isinstance(spec, dict) else spec
    if kind in (None, "array", "list") or (isinstance(spec, dict) and "array" in str(kind)):
        return matches
    return None


def project(canonical, contract):
    """Return (projection, gaps); gaps explain every ``null`` in the projection."""
    if not isinstance(contract, dict) or not contract:
        return {}, []
    projection = {}
    gaps = []
    for field, spec in contract.items():
        field = str(field)
        path, items = _spec_path(field, spec)
        agent_entry = None
        for entry in ((canonical.get("agent_decisions") or {}).get("entries") or []):
            if entry.get("verified") and entry.get("id") == field:
                agent_entry = entry
        if agent_entry is not None and agent_entry.get("value") is not None:
            projection[field] = agent_entry["value"]
            continue
        task_answer = (canonical.get("task_results") or {}).get(field) \
            if isinstance(canonical.get("task_results"), dict) else None
        task_value = _task_value(task_answer, spec)
        if task_value is not None:
            projection[field] = task_value
            continue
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
        if value is None and field not in canonical:
            answer = canonical.get("task_results", {}).get(field)
            if answer and answer["ok"] and answer["matches"] and "verdict" in answer["matches"][0]:
                item = answer["matches"][0]
                kind = spec.get("type") if isinstance(spec, dict) else spec
                if kind in (None, "object", "dict"):
                    value = item
                elif kind in ("string", "str"):
                    value = item["conclusion"]
                elif kind in ("array", "list"):
                    value = [item]
            elif answer and answer["ok"] and (spec in (None, "array", "list") or
                    isinstance(spec, dict) and spec.get("type") == "array"):
                value = answer["matches"]
        if value is None:
            gaps.append({"field": field, "reason": "canonical 结果中无对应字段或值为空"})
        projection[field] = value
    return projection, gaps
