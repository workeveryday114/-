#!/usr/bin/env python3
"""Research file ledger — one-command ingest, versioning and archive pipeline.

Usage
-----
    python3 -B scripts/run_case.py                       # reads /input/case.json
    python3 -B scripts/run_case.py --case examples/case.json \
        --input-dir examples/demo-case/inbox --out /tmp/demo-out --work /tmp/demo-work
    python3 -B scripts/run_case.py --dry-run             # scan + plan, write nothing
    python3 -B scripts/run_case.py --verify-delivery     # re-check a finished delivery
    python3 -B scripts/run_case.py --resume              # reuse hash cache, skip verified copies

The pipeline is offline and stdlib-only.  It never overwrites a file in the
library and never reports ``complete`` while a failure is on the books.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import archive as archive_module
import audit as audit_module
import task_plan
import library_index
import sqlite3
import tempfile
import aliases as aliases_module
import contract as contract_module
import decisions as decisions_module
import fulltext
import ingest as ingest_module
import inventory as inventory_module
import journal as journal_module
import metadata as metadata_module
import notices as notices_module
import versions as versions_module
from lib_core import (
    csv_write,
    ensure_dir,
    json_read,
    json_write,
    sha256_file,
    sha256_text,
    text_write,
    utc_now,
    utc_stamp,
)
from policy import load_policy, policy_fingerprint

DEFAULT_CASE = "/input/case.json"
DEFAULT_OUT = "/app/output"
DEFAULT_WORK = "/app/work"
INPUT_KEYS = ("input_root", "source_root", "input_dir", "files_root",
              "dataset_root", "data_root", "root", "inbox", "dir", "path",
              "base", "materials_root")
MAX_ROWS_IN_RESULT = 10000


# ---------------------------------------------------------------------------
# Case loading


def load_case(path):
    path = os.path.abspath(path) if path else None
    if path and os.path.isfile(path):
        data = json_read(path, default={})
        if not isinstance(data, dict):
            data = {"_case_error": "case.json 不是 JSON 对象"}
        data["_case_path"] = path
        return data
    return {"_case_error": "未找到 case.json：%s" % path, "_case_path": path}


def resolve_input_root(case, case_dir, cli_value):
    if cli_value:
        return os.path.abspath(cli_value), "--input-dir"
    direct = case.get("input")
    if isinstance(direct, str) and direct.strip():
        candidate = direct if os.path.isabs(direct) else os.path.join(case_dir or "", direct)
        return os.path.abspath(candidate), "case.input"
    for key in INPUT_KEYS:
        value = case.get(key)
        if isinstance(value, str) and value.strip():
            candidate = value if os.path.isabs(value) else os.path.join(case_dir or "", value)
            return os.path.abspath(candidate), "case.%s" % key
    for parent in ("input", "data", "files", "dataset"):
        value = case.get(parent)
        if isinstance(value, dict):
            for key in INPUT_KEYS:
                if isinstance(value.get(key), str) and value[key].strip():
                    candidate = value[key]
                    if not os.path.isabs(candidate):
                        candidate = os.path.join(case_dir or "", candidate)
                    return os.path.abspath(candidate), "case.%s.%s" % (parent, key)
    if material_entries(case):
        return None, None
    for candidate in ("/input/files", "/input/data", "/input/source", "/input/raw",
                      "/input/materials", "/input", "/app/input"):
        if os.path.isdir(candidate):
            return os.path.abspath(candidate), "probe:%s" % candidate
    return None, None


def material_entries(case):
    """Normalise ``materials`` / ``files`` lists into (source, name) pairs."""
    raw = case.get("materials") or case.get("files") or case.get("documents")
    if not isinstance(raw, list) or not raw:
        return []
    entries = []
    for index, item in enumerate(raw):
        if isinstance(item, str):
            entries.append({"path": item, "name": os.path.basename(item), "index": index})
        elif isinstance(item, dict):
            path = item.get("path") or item.get("file") or item.get("source")
            name = item.get("name") or (os.path.basename(path) if path else None)
            entries.append({"path": path, "name": name,
                            "content": item.get("content"), "index": index})
    return entries


def stage_materials(entries, case_dir, work_dir):
    """Copy or materialise case-provided files into a writable staging tree."""
    staging = os.path.join(work_dir, "_case_materials")
    if os.path.isdir(staging):
        shutil.rmtree(staging, ignore_errors=True)
    ensure_dir(staging)
    mapping = {}
    issues = []
    used = set()
    for entry in entries:
        name = os.path.basename(entry.get("name") or "material-%03d" % entry["index"])
        name = name or "material-%03d" % entry["index"]
        candidate = name
        counter = 1
        while candidate.lower() in used:
            counter += 1
            stem, ext = os.path.splitext(name)
            candidate = "%s__%d%s" % (stem, counter, ext)
        used.add(candidate.lower())
        target = os.path.join(staging, candidate)
        source = entry.get("path")
        try:
            if source:
                absolute = source if os.path.isabs(source) else os.path.join(case_dir or "", source)
                if os.path.isfile(absolute):
                    shutil.copy2(absolute, target)
                    mapping[candidate] = os.path.abspath(absolute)
                else:
                    issues.append({"kind": "material_missing", "name": candidate,
                                   "path": absolute})
            elif entry.get("content") is not None:
                payload = entry["content"]
                mode = "wb" if isinstance(payload, bytes) else "w"
                with open(target, mode) as handle:
                    handle.write(payload)
                mapping[candidate] = "case.json:materials[%d].content" % entry["index"]
            else:
                issues.append({"kind": "material_without_source", "name": candidate})
        except OSError as exc:
            issues.append({"kind": "material_copy_failed", "name": candidate,
                           "detail": str(exc)})
    return staging, mapping, issues


def resolve_output_root(cli_value):
    if cli_value:
        return os.path.abspath(cli_value)
    if os.path.isdir(DEFAULT_OUT) and os.access(DEFAULT_OUT, os.W_OK):
        return DEFAULT_OUT
    if os.path.isdir(os.path.dirname(DEFAULT_OUT)) and os.access(
            os.path.dirname(DEFAULT_OUT), os.W_OK):
        return DEFAULT_OUT
    return os.path.abspath("output")


def resolve_work_root(cli_value):
    if cli_value:
        return os.path.abspath(cli_value)
    if os.path.isdir(DEFAULT_WORK) and os.access(DEFAULT_WORK, os.W_OK):
        return DEFAULT_WORK
    return os.path.abspath("work")


# ---------------------------------------------------------------------------
# Helpers


def _cap(rows, note_sink=None, limit=MAX_ROWS_IN_RESULT):
    if len(rows) <= limit:
        return rows
    if note_sink is not None:
        note_sink.append("结果内仅保留前 %d 行，完整数据见对应 CSV" % limit)
    return rows[:limit]


def _artifact_record(path):
    try:
        digest, size = sha256_file(path)
        return {"path": os.path.basename(path), "abs_path": path, "bytes": size,
                "sha256": digest}
    except OSError:
        return {"path": os.path.basename(path), "abs_path": path, "bytes": None,
                "sha256": None}


def _write_csvs(out_dir, bundles):
    written = {}
    migration = bundles["ingested"]
    written["migration_table"] = csv_write(
        os.path.join(out_dir, "migration-table.csv"),
        ["source_relpath", "source_path_hex", "source_sha256", "source_bytes", "target_relpath",
         "target_sha256", "target_bytes", "action", "staging_verified",
         "final_verified", "collision_applied", "category", "retention_years",
         "expires_on", "access_scope", "origin"],
        [[item.get("source_relpath"), item.get("source_path_hex"),
          item.get("source_sha256"),
          item.get("source_bytes"), item.get("target_relpath"),
          item.get("target_sha256"), item.get("target_bytes"), item.get("action"),
          item.get("hash_verified_staging"), item.get("hash_verified_final"),
          (item.get("collision") or {}).get("applied"), item.get("category"),
          item.get("retention_years"), item.get("expires_on"),
          item.get("access_scope"), item.get("origin")] for item in migration])
    written["metadata"] = csv_write(
        os.path.join(out_dir, "metadata.csv"),
        ["file", "field", "value", "source", "locator", "method", "confidence",
         "status", "note"],
        [[row.get("file"), row.get("field"), row.get("value"), row.get("source"),
          row.get("locator"), row.get("method"), row.get("confidence"),
          row.get("status"), row.get("note")] for row in bundles["metadata"]])
    written["duplicates"] = csv_write(
        os.path.join(out_dir, "duplicates.csv"),
        ["group", "sha256", "bytes", "count", "canonical", "copies", "rule", "basis"],
        [[item.get("id"), item.get("sha256"), item.get("bytes"), item.get("count"),
          item.get("canonical", {}).get("relpath"),
          "; ".join(copy.get("relpath") or "" for copy in item.get("copies") or []),
          item.get("rule"), item.get("basis")] for item in bundles["duplicates"]])
    chain_rows = []
    for chain in bundles["versions"]:
        for index, member in enumerate(chain.get("members") or [], start=1):
            chain_rows.append([
                chain.get("id"), index, member.get("relpath"),
                member.get("target_relpath"), member.get("sha256"),
                member.get("bytes"), member.get("version_token"),
                member.get("mtime_iso"), chain.get("identity", {}).get("kind"),
                chain.get("identity", {}).get("key"), chain.get("confidence")])
    written["version_chains"] = csv_write(
        os.path.join(out_dir, "version-chains.csv"),
        ["chain", "member_index", "relpath", "target_relpath", "sha256", "bytes",
         "version_token", "mtime", "identity_kind", "identity_key", "confidence"],
        chain_rows)
    relation_rows = []
    for chain in bundles["versions"]:
        for relation in chain.get("relations") or []:
            diff = relation.get("diff") or {}
            text_diff = diff.get("text") or {}
            relation_rows.append([
                chain.get("id"), relation.get("superseded"),
                relation.get("superseded_by"), relation.get("superseded_target"),
                relation.get("superseded_by_target"), diff.get("bytes_delta"),
                diff.get("first_diff_offset"), diff.get("changed_bytes"),
                diff.get("changed_ratio"), text_diff.get("changed_lines"),
                text_diff.get("similarity"), "仅数字版本号推断，未确认替代关系。 " + (diff.get("note") or "")])
    written["version_relations"] = csv_write(
        os.path.join(out_dir, "version-relations.csv"),
        ["chain", "superseded", "superseded_by", "superseded_target",
         "superseded_by_target", "bytes_delta", "first_diff_offset",
         "changed_bytes", "changed_ratio", "changed_lines", "similarity", "note"],
        relation_rows)
    written["archive_manifest"] = csv_write(
        os.path.join(out_dir, "archive-manifest.csv"),
        ["path", "sha256", "bytes", "mode", "retention_years", "expires_on",
         "access_scope", "source_relpath", "source_sha256", "origin"],
        [[row.get("path"), row.get("sha256"), row.get("bytes"), row.get("mode"),
          row.get("retention_years"), row.get("expires_on"), row.get("access_scope"),
          row.get("source_relpath"), row.get("source_sha256"), row.get("origin")]
         for row in bundles["manifest"]])
    written["unprocessed"] = csv_write(
        os.path.join(out_dir, "unprocessed.csv"),
        ["id", "path", "kind", "reason", "suggestion", "evidence", "bytes",
         "sha256", "depth", "stage"],
        [[row.get("id"), row.get("path"), row.get("kind"), row.get("reason"),
          row.get("suggestion"), row.get("evidence"), row.get("bytes"),
          row.get("sha256"), row.get("depth"), row.get("stage")]
         for row in bundles["unprocessed"]])
    written["alias_candidates"] = csv_write(
        os.path.join(out_dir, "alias-candidates.csv"),
        ["group", "basis", "confidence", "members", "note"],
        [[item.get("id"), item.get("basis"), item.get("confidence"),
          "; ".join(member.get("relpath") or ""
                    for member in item.get("members") or []),
          item.get("note")] for item in bundles.get("aliases") or []])
    written["admin_notes"] = csv_write(
        os.path.join(out_dir, "admin-notes.csv"),
        ["kind", "files", "note", "line", "text", "confidence"],
        [[item.get("kind"), "; ".join(item.get("files") or []),
          item.get("note"), item.get("line"), item.get("text"),
          item.get("confidence")] for item in bundles.get("notices") or []])
    written["operation_log"] = csv_write(
        os.path.join(out_dir, "operation-log.csv"),
        ["seq", "ts", "phase", "action", "source", "target", "result", "bytes",
         "sha256_before", "sha256_after", "detail"],
        [[entry.get("seq"), entry.get("ts"), entry.get("phase"), entry.get("action"),
          entry.get("source"), entry.get("target"), entry.get("result"),
          entry.get("bytes"), entry.get("sha256_before"), entry.get("sha256_after"),
          entry.get("detail")] for entry in bundles["journal_entries"]])
    return written


def _write_inputs_json(out_dir, inventory):
    stats = inventory.get("stats") or {}
    payload = {
        "root": stats.get("root"),
        "files_scanned": stats.get("files_scanned"),
        "bytes_scanned": stats.get("bytes_scanned"),
        "max_depth": stats.get("max_depth"),
        "depth_histogram": stats.get("depth_histogram"),
        "ext_distribution": stats.get("ext_distribution"),
        "category_distribution": stats.get("category_distribution"),
        "unreadable_files": stats.get("unreadable_files"),
        "unreadable_dirs": stats.get("unreadable_dirs"),
        "symlinks": stats.get("symlinks"),
        "excluded": stats.get("excluded"),
        "empty_dirs": stats.get("empty_dirs"),
        "oversize": stats.get("oversize"),
        "hash_cache_hits": stats.get("hash_cache_hits"),
        "empty_dirs_sample": stats.get("empty_dirs_list"),
        "records": [{
            "id": record.get("id"),
            "relpath": record.get("relpath"),
            "kind": record.get("kind"),
            "bytes": record.get("bytes"),
            "depth": record.get("depth"),
            "ext": record.get("ext"),
            "category": record.get("category"),
            "sha256": record.get("sha256"),
            "accepted": record.get("accepted"),
            "anomalies": record.get("anomalies"),
        } for record in inventory.get("records") or []],
    }
    return json_write(os.path.join(out_dir, "inputs.json"), payload)


def _sha_of_file(path):
    try:
        return sha256_file(path)[0]
    except OSError:
        return None


def _early_result(case, case_id, out_dir, policy_info, policy_hash, run_id):
    contract = contract_module.extract_contract(case)
    keys = list(contract) if isinstance(contract, dict) else []
    payload = {
        "case_id": case_id,
        "task": "research_file_ingestion",
        "skill": {"name": "research-file-ledger", "version": "1.5.0",
                  "policy_source": policy_info["source"],
                  "policy_fingerprint": policy_hash},
        "generated_at": utc_now(),
        "run_id": run_id,
        "status": "partial",
        "status_reason": "运行中：已先写入 partial 占位结果；完成后会覆盖为最终结果",
        "phases": [],
        "summary": {},
        "errors": [],
        "uncertainty": [{"kind": "in_progress",
                         "message": "结果正在生成；占位文件不代表最终完成状态"}],
        "output_contract": {key: None for key in keys},
        "contract_gaps": [],
        "audit": {},
        "self_check": {},
    }
    target = os.path.join(out_dir, "result.json")
    if os.path.exists(target):
        target = os.path.join(out_dir, "result.inprogress.json")
    try:
        json_write(target, payload)
    except OSError:
        return None
    return target


def case_queries(case):
    """Collect explicit search/question items from case.json (no prose guessing)."""
    queries = []
    for key in ("searches", "queries", "questions", "search_queries"):
        raw = case.get(key)
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list):
            continue
        for item in raw:
            if isinstance(item, str) and item.strip():
                queries.append(item.strip())
            elif isinstance(item, dict):
                value = item.get("query") or item.get("text") or item.get("question")
                if isinstance(value, str) and value.strip():
                    queries.append(value.strip())
    seen = set()
    result = []
    for query in queries:
        if query.casefold() in seen:
            continue
        seen.add(query.casefold())
        result.append(query)
    return result


# ---------------------------------------------------------------------------
# Main pipeline


def run_pipeline(case, case_path, input_root, out_dir, work_dir, args, root_source=None):
    started = time.time()
    case_dir = os.path.dirname(os.path.abspath(case_path)) if case_path else None
    case_id = str(case.get("case_id") or case.get("id") or case.get("task_id")
                  or (Path(input_root).name if input_root else "unknown-case"))
    policy, policy_info = load_policy(case, case_dir, task_plan.levels(args.plan))
    policy_hash = policy_fingerprint(policy)
    run_id = "%s-%s" % (utc_stamp(), sha256_text(case_id + "|" + str(input_root)
                                                 + "|" + policy_hash)[:6])
    ensure_dir(out_dir)
    ensure_dir(work_dir)
    if not getattr(args, "decisions", None):
        for candidate in (os.path.join(work_dir, "decisions.json"),
                          os.path.join(out_dir, "decisions.json")):
            if os.path.isfile(candidate):
                args.decisions = candidate
                break
    journal = journal_module.Journal(os.path.join(work_dir, "journal.jsonl"), run_id)
    json_write(os.path.join(work_dir, "policy.json"), policy)
    early_path = _early_result(case, case_id, out_dir, policy_info, policy_hash, run_id)
    if early_path:
        journal.log("report", "placeholder", target=early_path, result="ok",
                    detail="先写入 partial 占位结果，防止超时后没有 result.json")

    errors = []
    uncertainty = []
    notes = []
    if case.get("_case_error"):
        uncertainty.append({"kind": "case_file", "message": case["_case_error"]})
    if policy_info["source"] == "builtin_default":
        uncertainty.append({
            "kind": "policy",
            "message": "案例未提供目录规范/字段字典，本次使用内置默认约定；"
                       "字段字典与命名规则见 policies/default.policy.json",
        })
    for issue in policy_info["issues"]:
        uncertainty.append({"kind": "policy_%s" % issue["level"],
                            "message": "%s: %s" % (issue["key"], issue["message"])})

    material_map = {}
    material_issues = []
    if root_source == "case.materials":
        input_root, material_map, material_issues = stage_materials(
            material_entries(case), case_dir, work_dir)
        journal.log("inventory", "materials_staged", source="case.json",
                    result="ok" if material_map else "failed",
                    detail="暂存 %d 个案例材料" % len(material_map))
        for issue in material_issues:
            uncertainty.append({"kind": issue["kind"],
                                "message": "案例材料无法读取：%s %s"
                                           % (issue.get("name"), issue.get("path") or "")})

    # ---- phase 1: inventory ------------------------------------------------
    phase_start = time.time()
    cache_path = os.path.join(work_dir, "hash-cache.json")
    hash_cache = json_read(cache_path, default={}) if args.resume else {}
    if not isinstance(hash_cache, dict):
        hash_cache = {}
    journal.log("inventory", "start", source=input_root, result="ok",
                detail="policy=%s" % policy_info["source"])
    excluded_inputs = set()
    if case_path:
        case_abs = os.path.abspath(case_path)
        if os.path.dirname(case_abs) == os.path.abspath(input_root):
            excluded_inputs.add(case_abs)
            task_md = os.path.join(os.path.dirname(case_abs), "task.md")
            if os.path.isfile(task_md):
                excluded_inputs.add(os.path.abspath(task_md))
    inventory = inventory_module.scan(input_root, policy, hash_cache=hash_cache,
                                      exclude_abs=excluded_inputs)
    if inventory.get("root_error"):
        errors.append({"kind": "input_root", "message": "输入根目录不可用：%s" % input_root})
        uncertainty.append({
            "kind": "input_hint",
            "message": "若这是包内演示案例，先运行 python3 examples/make_demo_case.py "
                       "生成 examples/demo-case/inbox，或改用 --input-dir 指向真实目录",
        })
    json_write(cache_path, inventory.get("cache") or {}, indent=0)
    json_write(os.path.join(work_dir, "inventory.json"), inventory)
    stats = inventory["stats"]
    journal.log("inventory", "scanned", source=input_root, result="ok",
                bytes_=stats.get("bytes_scanned"),
                detail="文件 %d，字节 %d，最大深度 %d，不可读 %d"
                       % (stats.get("files_scanned") or 0, stats.get("bytes_scanned") or 0,
                          stats.get("max_depth") or 0,
                          (stats.get("unreadable_files") or 0) + (stats.get("unreadable_dirs") or 0)))

    records = list(inventory.get("records") or [])
    archive_events = []
    archives = []
    extracted_paths = []

    if inventory.get("root_error"):
        result = _empty_result(case_id, policy, policy_info, policy_hash, run_id,
                               inventory, "error",
                               "输入根目录不可用：%s" % inventory["root_error"], errors,
                               uncertainty)
        _finalise_report(result, out_dir, work_dir, journal)
        journal.close()
        return result

    # ---- phase 1b: list/expand input archives ------------------------------
    expand_enabled = bool((policy.get("archives") or {}).get("expand"))
    for record in list(records):
        if record.get("kind") != "file" or not record.get("accepted"):
            continue
        if record.get("category") != "archives":
            continue
        listing = archive_module.inspect_archive(record["abspath"], policy)
        entry = {
            "relpath": record["relpath"], "sha256": record.get("sha256"),
            "bytes": record.get("bytes"), "format": listing.get("format"),
            "member_count": listing.get("member_count"),
            "file_members": listing.get("file_members"),
            "uncompressed_bytes": listing.get("uncompressed_bytes"),
            "rejected": listing.get("rejected") or [],
            "error": listing.get("error"),
            "expanded_files": 0,
        }
        journal.log("archive", "inspected", source=record["relpath"], result="ok",
                    detail="格式 %s，成员 %s，拒绝 %d" % (
                        listing.get("format"), listing.get("member_count"),
                        len(listing.get("rejected") or [])))
        if listing.get("error") and listing["error"] not in (
                "unsupported_archive_format", None):
            archive_events.append({
                "path": record["relpath"],
                "kind": "archive_unreadable" if listing["error"] != "archive_too_large"
                else "archive_too_large",
                "reason": "压缩包无法安全展开：%s" % listing["error"],
                "detail": listing.get("detail"),
                "bytes": record.get("bytes"), "sha256": record.get("sha256"),
                "depth": record.get("depth"),
            })
        if expand_enabled and listing.get("format") and not listing.get("error"):
            extracted = archive_module.expand_archive(
                record["abspath"], os.path.join(work_dir, "extracted"), policy,
                record.get("sha256"), archive_events, label=record["relpath"])
            extracted_paths.extend(extracted)
            entry["expanded_files"] = len(extracted)
            journal.log("archive", "expanded", source=record["relpath"], result="ok",
                        detail="展开 %d 个成员到工作区（不直接进库）" % len(extracted))
            if extracted:
                staging_root = os.path.join(work_dir, "extracted",
                                            (record.get("sha256") or "")[:8])
                sub_inventory = inventory_module.scan(staging_root, policy)
                expanded_set = {os.path.abspath(x) for x in extracted}
                added = 0
                for sub_record in sub_inventory.get("records") or []:
                    if sub_record.get("kind") != "file" or os.path.abspath(sub_record["abspath"]) not in expanded_set:
                        continue
                    sub_rel = sub_record["relpath"]
                    sub_record["relpath"] = "%s!/%s" % (record["relpath"], sub_rel)
                    sub_record["depth"] = (record.get("depth") or 0) + 1 + sub_record["depth"]
                    sub_record["origin"] = {
                        "archive": record["relpath"],
                        "archive_sha256": record.get("sha256"),
                        "member": sub_rel,
                    }
                    records.append(sub_record)
                    added += 1
                entry["expanded_files"] = added
                stats["extracted_files"] = stats.get("extracted_files", 0) + added
                stats["files_scanned"] = (stats.get("files_scanned") or 0) + added
        archives.append(entry)
    records.sort(key=lambda item: item["relpath"])
    for record in records:
        original = material_map.get(record["relpath"])
        if original:
            record["material_source"] = original
    for index, record in enumerate(records, start=1):
        record["id"] = "F%04d" % index
    stats["records"] = len(records)
    stats["accepted"] = sum(1 for item in records if item.get("accepted"))
    # the snapshot must include archive-extracted members, not just the walk
    json_write(os.path.join(work_dir, "inventory.json"),
               {"root": inventory.get("root"), "records": records,
                "stats": stats, "root_error": None,
                "cache": inventory.get("cache")})
    phases = [{"step": 1, "name": "inventory", "status": "ok",
               "seconds": round(time.time() - phase_start, 3),
               "counts": {"records": len(records),
                          "files": stats.get("files_scanned"),
                          "bytes": stats.get("bytes_scanned"),
                          "accepted": stats.get("accepted")}}]

    # ---- phase 2: metadata -------------------------------------------------
    phase_start = time.time()
    journal.log("metadata", "start", result="ok",
                detail="字段字典 %d 项" % len(policy.get("metadata", {}).get("fields") or {}))
    meta = metadata_module.extract(records, policy, input_root, case_dir)
    json_write(os.path.join(work_dir, "metadata.json"), meta)
    journal.log("metadata", "extracted", result="ok",
                detail="填写 %d，缺失 %d，冲突 %d" % (
                    meta["stats"]["filled"], meta["stats"]["missing"],
                    meta["stats"]["conflicts"]))
    phases.append({"step": 2, "name": "metadata", "status": "ok",
                   "seconds": round(time.time() - phase_start, 3),
                   "counts": {key: meta["stats"][key] for key in
                              ("fields_declared", "filled", "missing", "conflicts",
                               "manual")}})

    # ---- phase 3: ingest ---------------------------------------------------
    phase_start = time.time()
    library_root = os.path.join(out_dir, "library")
    plans = ingest_module.plan(records, policy, meta["by_file"], library_root)
    journal.log("ingest", "planned", result="ok",
                detail="计划落库 %d 项，其中同名已存在 %d 项" % (
                    len(plans), sum(1 for plan in plans
                                    if plan["action"] == "already_present")))
    execution = ingest_module.execute(plans, policy, journal, library_root,
                                      move=args.move, recheck=args.recheck)
    ingested = execution["ingested"]
    failures = execution["failures"]
    json_write(os.path.join(work_dir, "ingest.json"), execution)
    phases.append({"step": 3, "name": "ingest", "status": "ok",
                   "seconds": round(time.time() - phase_start, 3),
                   "counts": dict(execution["counts"])})

    # ---- phase 4: duplicates and versions ----------------------------------
    phase_start = time.time()
    version_bundle = versions_module.analyse(records, ingested, meta["by_file"], policy)
    journal.log("versions", "analysed", result="ok",
                detail="重复组 %d，版本链 %d，同名冲突 %d" % (
                    version_bundle["stats"]["duplicate_groups"],
                    version_bundle["stats"]["version_chains"],
                    version_bundle["stats"]["name_collisions"]))
    phases.append({"step": 4, "name": "duplicates_versions", "status": "ok",
                   "seconds": round(time.time() - phase_start, 3),
                   "counts": version_bundle["stats"]})

    # ---- phase 5: extract text, build content index, then archive ----------
    phase_start = time.time()
    content_bundle = fulltext.extract_library(ingested, work_dir, policy)
    for item in content_bundle.get("uncertainties") or []:
        uncertainty.append(item)
    alias_bundle = aliases_module.analyse(records, ingested, meta["by_file"])
    notice_bundle = notices_module.analyse(content_bundle["rows"], ingested)
    if notice_bundle.get("conflict"):
        uncertainty.append({"kind": "notice_conflict",
                            "message": notice_bundle.get("message")})
    if notice_bundle.get("current"):
        journal.log("content", "current_notice",
                    source=notice_bundle["current"].get("note"),
                    target=notice_bundle["current"].get("path"), result="ok",
                    detail="管理性版本说明指定当前稿（第 %s 行）"
                           % notice_bundle["current"].get("line"))
    journal.log("content", "extracted", result="ok",
                detail="抽取 %d/%d 个文件，字符 %d，无文本 %d"
                       % (content_bundle["stats"].get("extracted", 0),
                          content_bundle["stats"].get("files", 0),
                          content_bundle["stats"].get("chars", 0),
                          content_bundle["stats"].get("no_text", 0)))
    manifest_rows = [{
        "path": item["target_relpath"],
        "sha256": item["target_sha256"],
        "bytes": item["target_bytes"],
        "mode": (policy.get("permissions") or {}).get("file_mode") or "0444",
        "retention_years": item.get("retention_years"),
        "expires_on": item.get("expires_on"),
        "access_scope": item.get("access_scope"),
        "source_relpath": item.get("source_relpath"),
        "source_sha256": item.get("source_sha256"),
        "origin": item.get("origin"),
    } for item in ingested]
    archive_dir = os.path.join(out_dir, "archive")
    archive_info = {"path": None, "sha256": None, "bytes": None, "entries": 0,
                    "verified": False, "error": None, "verification": None,
                    "name": None}
    if ingested:
        built = archive_module.build_archive(library_root, archive_dir,
                                             manifest_rows, policy)
        archive_info.update(built)
        journal.log("archive", "built", target=built["path"], result="ok",
                    bytes_=built["bytes"], sha_after=built["sha256"],
                    detail="成员 %d" % built["entries"])
        verification = archive_module.verify_archive(built["path"], manifest_rows)
        archive_info["verification"] = verification
        archive_info["verified"] = bool(verification.get("ok"))
        archive_info["error"] = verification.get("error")
        journal.log("archive", "verified", target=built["path"],
                    result="ok" if verification.get("ok") else "failed",
                    detail="复核 %d 个成员，异常 %d" % (
                        verification.get("checked") or 0,
                        len(verification.get("mismatches") or [])
                        + len(verification.get("missing") or [])))
        if not verification.get("ok"):
            errors.append({"kind": "archive_verification",
                           "message": "归档完整性复核未通过"})
    else:
        journal.log("archive", "skipped", result="ok", detail="没有可归档的入库文件")
    phases.append({"step": 5, "name": "archive", "status": "ok",
                   "seconds": round(time.time() - phase_start, 3),
                   "counts": {"entries": archive_info.get("entries"),
                              "verified": archive_info.get("verified"),
                              "content_extracted": content_bundle["stats"].get("extracted"),
                              "content_chars": content_bundle["stats"].get("chars")}})

    # ---- unprocessed -------------------------------------------------------
    material_unprocessed = [{
        "path": issue.get("name") or issue.get("path") or "case-material",
        "kind": issue["kind"],
        "reason": issue.get("detail") or "案例声明的材料不可用：%s" % (issue.get("path") or ""),
        "suggestion": journal_module.suggestion_for(issue["kind"]),
        "evidence": issue.get("path"),
        "bytes": None, "sha256": None, "depth": None, "stage": "case_input",
    } for issue in material_issues]
    unprocessed = journal_module.unprocessed_rows(records, failures,
                                                  archive_events + material_unprocessed)
    status, status_reason = audit_module.decide_status(
        inventory, records, ingested, failures, archive_info)
    if material_issues and status == "complete":
        status = "partial"
        status_reason = ("案例声明的 %d 个材料不可用（缺失/无来源），已列入未处理清单"
                         % len(material_issues))
    blocking = [row for row in unprocessed
                if row.get("kind") in audit_module.BLOCKING_UNPROCESSED]
    if status == "complete" and blocking:
        status, status_reason = "partial", "存在未处理异常 %d 项" % len(blocking)

    # ---- build result ------------------------------------------------------
    tree = ingest_module.tree_text(ingested)
    text_write(os.path.join(out_dir, "tree.txt"), tree + "\n")
    inputs_path = _write_inputs_json(out_dir, inventory)
    csvs = _write_csvs(out_dir, {
        "ingested": ingested, "metadata": meta["rows"],
        "duplicates": version_bundle["duplicates"],
        "versions": version_bundle["versions"],
        "manifest": manifest_rows, "unprocessed": unprocessed,
        "journal_entries": journal.entries,
        "aliases": alias_bundle["groups"],
        "notices": notice_bundle["notes"],
    })
    try:
        csvs["library_index"] = library_index.build(out_dir, content_bundle["rows"])
    except Exception as exc:  # noqa: BLE001 - an index failure must not hide the report
        errors.append({"kind": "content_index", "message": "SQLite 索引构建失败：%s" % exc})
        uncertainty.append({"kind": "content_index",
                            "message": "全文索引构建失败，检索任务可能不可用：%s" % exc})
        try:
            csvs["library_index"] = library_index.build(out_dir)
        except Exception as fallback:  # noqa: BLE001
            errors.append({"kind": "content_index",
                           "message": "SQLite 基础索引也失败：%s" % fallback})
    auto_queries = []
    content_limit = int((policy.get("content") or {}).get("search_limit") or 50)
    index_ready = os.path.isfile(os.path.join(out_dir, "library.sqlite"))
    for query in case_queries(case):
        try:
            hits = (library_index.search_content(out_dir, query, content_limit)
                    if index_ready else [])
        except Exception:  # noqa: BLE001 - a query must not hide the report
            hits = []
        auto_queries.append({
            "query": query,
            "hits": hits,
            "count": len(hits),
            "note": "自动全文检索证据；没有 Agent 判读，不冒充最终答案",
        })
        if not hits:
            uncertainty.append({
                "kind": "auto_query_no_hit",
                "message": "自动全文检索未命中：%s（检索范围见 content/index）" % query,
            })
    summary = {
        "input_files": stats.get("files_scanned"),
        "input_bytes": stats.get("bytes_scanned"),
        "accepted": stats.get("accepted"),
        "ingested": len(ingested),
        "already_present": execution["counts"]["already_present"],
        "failed": len(failures),
        "duplicate_groups": version_bundle["stats"]["duplicate_groups"],
        "duplicate_copies": version_bundle["stats"]["duplicate_copies"],
        "version_chains": version_bundle["stats"]["version_chains"],
        "version_relations": version_bundle["stats"]["version_relations"],
        "metadata_filled": meta["stats"]["filled"],
        "metadata_missing": meta["stats"]["missing"],
        "metadata_conflicts": meta["stats"]["conflicts"],
        "unprocessed": len(unprocessed),
        "blocking_unprocessed": len(blocking),
        "archive_entries": archive_info.get("entries"),
        "archive_verified": archive_info.get("verified"),
        "content_files": content_bundle["stats"].get("files"),
        "content_extracted": content_bundle["stats"].get("extracted"),
        "content_chars": content_bundle["stats"].get("chars"),
        "alias_candidates": alias_bundle["total"],
        "admin_notes": len(notice_bundle["notes"]),
    }
    result = {
        "case_id": case_id,
        "task": "research_file_ingestion",
        "skill": {
            "name": "research-file-ledger",
            "version": "1.5.0",
            "policy_source": policy_info["source"],
            "policy_path": policy_info["path"],
            "policy_fingerprint": policy_hash,
            "input_root": input_root,
            "output_root": out_dir,
        },
        "generated_at": utc_now(),
        "run_id": run_id,
        "status": status,
        "status_reason": status_reason,
        "phases": [_phase_entry(item, ingested) for item in phases],
        "inputs": {
            "root": stats.get("root"),
            "files_scanned": stats.get("files_scanned"),
            "bytes_scanned": stats.get("bytes_scanned"),
            "max_depth": stats.get("max_depth"),
            "depth_histogram": stats.get("depth_histogram"),
            "ext_distribution": stats.get("ext_distribution"),
            "category_distribution": stats.get("category_distribution"),
            "unreadable_files": stats.get("unreadable_files"),
            "unreadable_dirs": stats.get("unreadable_dirs"),
            "symlinks": stats.get("symlinks"),
            "excluded": stats.get("excluded"),
            "empty_dirs": stats.get("empty_dirs"),
            "oversize": stats.get("oversize"),
            "hash_cache_hits": stats.get("hash_cache_hits"),
            "extracted_files": stats.get("extracted_files", 0),
            "materials_staged": bool(material_map),
            "materials": [{"staged": name, "source": source}
                          for name, source in sorted(material_map.items())],
            "archives": archives,
        },
        "summary": summary,
        "directory_tree": tree,
        "migration_table": _cap(ingested, notes),
        "metadata": _cap(meta["rows"], notes),
        "metadata_stats": meta["stats"],
        "duplicates": version_bundle["duplicates"],
        "versions": version_bundle["versions"],
        "name_collisions": version_bundle["name_collisions"],
        "version_stats": version_bundle["stats"],
        "archive": {key: archive_info.get(key) for key in
                    ("name", "sha256", "bytes", "entries", "verified", "error")},
        "archive_manifest": _cap(manifest_rows, notes),
        "content": {
            "stats": content_bundle["stats"],
            "text_dir": content_bundle["text_dir"],
            "index": "library.sqlite",
        },
        "auto_queries": auto_queries,
        "alias_candidates": alias_bundle["groups"],
        "admin_notes": notice_bundle["notes"],
        "current_version": None,
        "current_version_candidates": ([notice_bundle["current"]]
                                       if notice_bundle.get("current") else []),
        "current_version_candidate_paths": notice_bundle.get("current_candidates") or [],
        "operation_log": {
            "path": journal.path and str(journal.path),
            "entries": len(journal.entries),
            "by_action": journal.counts(),
        },
        "unprocessed": unprocessed,
        "conflicts": meta["conflicts"],
        "metadata_warnings": meta["warnings"][:200],
        "errors": errors,
        "uncertainty": uncertainty,
        "fingerprint": None,
        "main_result": {
            "library_root": library_root,
            "tree": tree,
            "migration_table": os.path.join(out_dir, "migration-table.csv"),
            "ingested": len(ingested),
            "verified": sum(1 for item in ingested if item.get("hash_verified_final")),
            "archive": archive_info.get("name"),
        },
        "artifacts": {},
        "output_contract": {},
        "contract_gaps": [],
        "self_check": {},
        "audit": {},
        "evidence": [],
        "notes": notes,
    }

    # metadata missing detail: make the "no evidence" case visible per field
    missing_fields = {}
    for row in meta["rows"]:
        if row.get("status") == "missing":
            missing_fields[row["field"]] = missing_fields.get(row["field"], 0) + 1
    if missing_fields:
        uncertainty.append({
            "kind": "metadata_missing",
            "message": "以下字段在允许来源中确实找不到，已留空并标注，未用文件名猜测",
            "counts": missing_fields,
        })
    if version_bundle["stats"]["name_collisions"]:
        uncertainty.append({
            "kind": "name_collision",
            "message": "%d 组同名不同内容且缺版本证据，未建立替代关系，需人工确认"
                       % version_bundle["stats"]["name_collisions"],
        })
    if any(record.get("origin") for record in records):
        uncertainty.append({
            "kind": "archive_expansion",
            "message": "压缩包成员已展开到工作区后按文件落库；原始压缩包按内容哈希保留",
        })
    for archive in archives:
        if archive.get("rejected"):
            uncertainty.append({
                "kind": "archive_members_rejected",
                "message": "%s 中有 %d 个成员因路径越界/链接/加密被拒绝展开"
                           % (archive["relpath"], len(archive["rejected"])),
            })

    if args.plan:
        result["task_plan"] = args.plan
        result["task_results"] = task_plan.evaluate(args.plan, out_dir, policy)
        json_write(os.path.join(out_dir, "task-plan.json"), args.plan)
        for tid, check in result["task_results"].items():
            journal.log("task", tid, result="ok" if check["ok"] else "pending",
                        detail=check["detail"])
    # ---- contract projection ----------------------------------------------
    contract = contract_module.extract_contract(case)
    if isinstance(contract, dict) and contract:
        projection, gaps = contract_module.project(result, contract)
        result["output_contract"] = projection
        result["contract_gaps"] = gaps
        for key, value in projection.items():
            if value is not None and key not in result:
                result[key] = value

    # ---- Agent decisions: semantic conclusions need citations --------------
    if getattr(args, "decisions", None):
        decision_report = decisions_module.apply(
            result, args.decisions, out_dir, work_dir, ingested, contract, case_id)
        journal.log("agent", "decisions", result=decision_report["status"],
                    detail="采用 %d 条，未通过 %d 条"
                           % (decision_report["applied"], decision_report["invalid"]))
        if result.get("status") == "partial":
            status = "partial"
    if result.get("contract_gaps"):
        uncertainty.append({
            "kind": "contract_gap",
            "message": "%d 个契约字段无法映射到实际产物，已写 null 并列出原因"
                       % len(result["contract_gaps"]),
            "fields": [gap["field"] for gap in result["contract_gaps"]],
        })
        if result.get("status") in ("complete", "empty"):
            result["status"] = status = "partial"
            result["status_reason"] = ("输出契约仍有 %d 个字段未完成；"
                                       % len(result["contract_gaps"])
                                       + result.get("status_reason", ""))

    pending = [key + " " + item["detail"] for key, item in result.get("task_results", {}).items() if not item["ok"]]
    if (case_dir and os.path.isfile(os.path.join(case_dir, "task.md"))
            and not args.plan and not getattr(args, "decisions", None)):
        uncertainty.append({
            "kind": "task_plan_absent",
            "message": "未提供 Agent 决策文件；已准备盘点/落库/元数据/版本/归档/全文索引与候选证据。"
                       "task.md 中的检索、问答、当前版本核查等语义要求需要 Agent 写入 decisions.json 后重跑；"
                       "本结果不声称完成这些任务。",
        })
        if result.get("status") in ("complete", "empty"):
            result["status"] = status = "partial"
            result["status_reason"] = ("等待 Agent 决策文件；"
                                       + result.get("status_reason", ""))
    if args.plan and result["contract_gaps"]:
        answers = result.get("task_results", {})
        absent = [g["field"] for g in result["contract_gaps"] if g["field"] not in answers]
        if absent:
            pending.append("未映射字段 " + ", ".join(absent) +
                           "，将对应任务的 id 改为字段原名，保留 op；当前 id 为 " + ", ".join(answers))
        elif not pending:
            pending.append("请核对输出字段类型和任务返回值")
    if pending:
        uncertainty.append({"kind": "task_pending", "items": pending})
        if result["status"] in ("complete", "empty"):
            result["status"] = status = "partial"
        result["status_reason"] = "待核验：" + "、".join(pending) + "。文件处理：" + result["status_reason"]
    # ---- phase 6: self-check + report -------------------------------------
    phase_start = time.time()
    audit_report = audit_module.run_checks(
        result, records, ingested, meta["rows"], version_bundle, archive_info,
        manifest_rows, unprocessed, policy, policy_hash,
        expected_fingerprint=args.expect_fingerprint)
    result["audit"] = audit_report
    result["self_check"] = _self_check_text(audit_report)
    result["fingerprint"] = audit_report["fingerprint"]
    result["evidence"] = _evidence(out_dir, result, archive_info, journal)
    for check in audit_report["checks"]:
        journal.log("self_check", check["id"],
                    result="ok" if check["ok"] else "failed",
                    detail="%s（违规 %d）" % (check["title"],
                                            check.get("violation_count") or 0))
    if not audit_report["ok"] and status == "complete":
        result["status"] = "partial"
        result["status_reason"] = "自检未通过：%s" % ", ".join(audit_report["blocking"])
    phases.append({"step": 6, "name": "self_check", "status":
                   "ok" if audit_report["ok"] else "failed",
                   "seconds": round(time.time() - phase_start, 3),
                   "counts": {"checks": len(audit_report["checks"]),
                              "blocking": len(audit_report["blocking"])}})
    result["phases"] = [_phase_entry(item, ingested) for item in phases]
    decisions_module.write_brief(result, contract, work_dir, out_dir)
    result["artifacts"] = _collect_artifacts(out_dir, work_dir, csvs, inputs_path)
    if contract:
        final, _ = contract_module.project(result, contract)
        for key in result["output_contract"]:
            if result["output_contract"][key] is not None:
                result["output_contract"][key] = final[key]
    result["runtime_seconds"] = round(time.time() - started, 3)
    json_write(os.path.join(out_dir, "result.json"), result)
    if args.plan:
        # Keep an independent record in the trusted work directory.
        json_write(os.path.join(work_dir, "delivery-check.json"), {
            "result_sha256": _sha_of_file(os.path.join(out_dir, "result.json")),
            "contract": contract,
            "tables": {os.path.basename(path): _sha_of_file(path) for path in csvs.values()}})
    json_write(os.path.join(out_dir, "audit.json"), audit_report)
    text_write(os.path.join(out_dir, "ARTIFACTS.txt"),
               _artifacts_text(result["artifacts"]))
    journal.log("report", "written", target=os.path.join(out_dir, "result.json"),
                result="ok", detail="status=%s，入库 %d 项"
                % (result["status"], result["summary"]["ingested"]))
    journal.close()

    # clean expanded staging (its content now lives in the library)
    if extracted_paths and not args.keep_extracted:
        for path in extracted_paths:
            try:
                os.unlink(path)
            except OSError:
                pass
        _prune_empty_dirs(os.path.join(work_dir, "extracted"))
    return result


def _phase_entry(phase, ingested):
    entry = dict(phase)
    if entry["name"] == "ingest":
        entry["counts"] = dict(entry["counts"])
        entry["counts"]["bytes_written"] = sum(
            item.get("target_bytes") or 0 for item in ingested)
    return entry


def _self_check_text(audit_report):
    return {
        "ok": audit_report["ok"],
        "blocking": audit_report["blocking"],
        "checks": [{
            "id": check["id"],
            "question": check["title"],
            "pass": check["ok"],
            "violations": check.get("violation_count", 0),
            "detail": {key: value for key, value in check.items()
                       if key not in ("violations", "title", "ok", "id")},
        } for check in audit_report["checks"]],
    }


def _evidence(out_dir, result, archive_info, journal):
    evidence = [
        {"claim": "每个入库文件都有源与目标哈希，且落库后复核一致",
         "artifact": "migration-table.csv", "locator": "columns source_sha256/target_sha256",
         "verified": result["self_check"]["checks"][0]["pass"]},
        {"claim": "元数据每个字段都带出处，文件名来源必须命中已声明规则",
         "artifact": "metadata.csv", "locator": "columns source/locator",
         "verified": result["self_check"]["checks"][1]["pass"]},
        {"claim": "重复按内容哈希、版本按内容哈希+版本证据判定", "artifact": "duplicates.csv",
         "locator": "sha256 + basis", "verified": result["self_check"]["checks"][2]["pass"]},
        {"claim": "所有异常（超大/深层/不可读/链接/排除）均进入未处理清单",
         "artifact": "unprocessed.csv", "locator": "id/kind/reason/suggestion",
         "verified": result["self_check"]["checks"][3]["pass"]},
        {"claim": "同名目标从不覆盖，一个目标只对应一份内容", "artifact": "migration-table.csv",
         "locator": "target_relpath + collision_applied",
         "verified": result["self_check"]["checks"][4]["pass"]},
        {"claim": "归档包逐成员复核哈希且与清单一致", "artifact": "archive-manifest.csv",
         "locator": "path/sha256", "verified": result["self_check"]["checks"][6]["pass"]},
        {"claim": "同一输入可复跑同一棵树（运行指纹）", "artifact": "audit.json",
         "locator": "fingerprint", "verified": result["self_check"]["checks"][5]["pass"]},
        {"claim": "操作日志可回放每一步（含失败与恢复）", "artifact": "operation-log.csv",
         "locator": "seq/phase/action/result", "verified": True},
    ]
    return evidence


def _collect_artifacts(out_dir, work_dir, csvs, inputs_path):
    known = {
        "result": os.path.join(out_dir, "result.json"),
        "audit": os.path.join(out_dir, "audit.json"),
        "tree": os.path.join(out_dir, "tree.txt"),
        "inputs": inputs_path,
        "journal": os.path.join(work_dir, "journal.jsonl"),
        "inventory": os.path.join(work_dir, "inventory.json"),
        "metadata_work": os.path.join(work_dir, "metadata.json"),
        "ingest_work": os.path.join(work_dir, "ingest.json"),
        "agent_brief": os.path.join(out_dir, "agent-brief.json"),
        "decisions": os.path.join(work_dir, "decisions.json"),
    }
    for key, path in csvs.items():
        known[key] = path
    artifacts = {}
    for key, path in known.items():
        if os.path.isfile(path):
            record = _artifact_record(path)
            record["path"] = os.path.relpath(path, out_dir) if path.startswith(out_dir) else path
            artifacts[key] = record
    archive_dir = os.path.join(out_dir, "archive")
    if os.path.isdir(archive_dir):
        for name in sorted(os.listdir(archive_dir)):
            if name.endswith(".tar.gz"):
                record = _artifact_record(os.path.join(archive_dir, name))
                record["path"] = os.path.join("archive", name)
                artifacts["archive"] = record
    return artifacts


def _artifacts_text(artifacts):
    lines = ["交付产物清单（path  bytes  sha256）", ""]
    for key, record in sorted(artifacts.items()):
        lines.append("%-22s %10s  %s  %s" % (
            key, record.get("bytes"), record.get("sha256") or "-", record.get("path")))
    return "\n".join(lines) + "\n"


def _empty_result(case_id, policy, policy_info, policy_hash, run_id, inventory,
                  status, reason, errors, uncertainty):
    return {
        "case_id": case_id,
        "task": "research_file_ingestion",
        "skill": {"name": "research-file-ledger", "version": "1.5.0",
                  "policy_source": policy_info["source"],
                  "policy_fingerprint": policy_hash},
        "generated_at": utc_now(), "run_id": run_id, "status": status,
        "status_reason": reason, "phases": [], "inputs": inventory.get("stats"),
        "summary": {"ingested": 0, "failed": 0, "unprocessed": 0},
        "directory_tree": "", "migration_table": [], "metadata": [],
        "duplicates": [], "versions": [], "name_collisions": [],
        "archive": {}, "archive_manifest": [], "operation_log": {},
        "unprocessed": [], "conflicts": [], "errors": errors,
        "uncertainty": uncertainty, "fingerprint": None, "main_result": {},
        "artifacts": {}, "output_contract": {}, "contract_gaps": [],
        "self_check": {"ok": False, "checks": []}, "audit": {},
        "evidence": [],
    }


def _finalise_report(result, out_dir, work_dir, journal):
    json_write(os.path.join(out_dir, "result.json"), result)
    journal.log("report", "written", target=os.path.join(out_dir, "result.json"),
                result="ok", detail="status=%s" % result["status"])


def _prune_empty_dirs(root):
    if not os.path.isdir(root):
        return
    for folder, _dirs, _files in os.walk(root, topdown=False):
        try:
            os.rmdir(folder)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Verify delivery


def verify_delivery(out_dir, work_dir, original_plan=None):
    result_path = os.path.join(out_dir, "result.json")
    if not os.path.isfile(result_path):
        print(json.dumps({"ok": False, "error": "result.json 不存在：%s" % result_path},
                         ensure_ascii=False))
        return 1
    result = json_read(result_path)
    ingested = []
    work_ingest = json_read(os.path.join(work_dir, "ingest.json"), default={})
    source_rows = (work_ingest.get("ingested")
                   if isinstance(work_ingest, dict) and work_ingest.get("ingested")
                   else result.get("migration_table") or [])
    for row in source_rows:
        entry = dict(row)
        # A moved delivery must be checked at the requested destination.
        library = Path(out_dir).resolve() / "library"
        target = library / (entry.get("target_relpath") or "")
        if library.is_symlink() or target.is_symlink() or library not in target.resolve().parents:
            entry["target_abspath"] = None
        else:
            entry["target_abspath"] = str(target)
        ingested.append(entry)
    inventory = json_read(os.path.join(work_dir, "inventory.json"), default={})
    records = inventory.get("records") or []
    version_bundle = {"duplicates": result.get("duplicates") or [],
                      "versions": result.get("versions") or [],
                      "name_collisions": result.get("name_collisions") or []}
    archive_info = dict(result.get("archive") or {})
    archive_info.setdefault("verification", None)
    manifest_rows = result.get("archive_manifest") or []
    if len(manifest_rows) < (archive_info.get("entries") or 0):
        manifest_rows = list(library_index.table(out_dir, "archive-manifest.csv"))
    all_metadata = result.get("metadata") or []
    if len(all_metadata) >= MAX_ROWS_IN_RESULT:
        all_metadata = list(library_index.table(out_dir, "metadata.csv"))
    archive_name = archive_info.get("name")
    if archive_name:
        archive_path = os.path.join(out_dir, "archive", archive_name)
        archive_info["path"] = archive_path
        if os.path.isfile(archive_path):
            verification = archive_module.verify_archive(archive_path, manifest_rows)
            digest, _size = sha256_file(archive_path)
            if digest != archive_info.get("sha256"):
                verification = dict(verification)
                verification["ok"] = False
                verification.setdefault("mismatches", []).append(
                    {"issue": "archive_sha_mismatch",
                     "expected": archive_info.get("sha256"), "actual": digest})
            archive_info["verification"] = verification
            archive_info["verified"] = bool(verification.get("ok"))
        else:
            archive_info["verified"] = False
            archive_info["verification"] = {
                "ok": False, "checked": 0,
                "mismatches": [{"issue": "archive_missing", "path": archive_path}]}
    saved_policy = json_read(os.path.join(work_dir, "policy.json"), default=None)
    policy, _info = load_policy({"policy": saved_policy} if isinstance(saved_policy, dict) else {})
    audit_report = audit_module.run_checks(
        result, records, ingested, all_metadata, version_bundle,
        archive_info, manifest_rows, result.get("unprocessed") or [], policy,
        result.get("skill", {}).get("policy_fingerprint"),
        expected_fingerprint=result.get("fingerprint"), verify_disk=True)
    receipt_path = os.path.join(work_dir, "delivery-check.json")
    if original_plan or "task_plan" in result or os.path.isfile(os.path.join(out_dir, "task-plan.json")):
        try:
            plan = json_read(os.path.join(out_dir, "task-plan.json"))
            same = (original_plan is None or original_plan == plan) and plan == result.get("task_plan") and bool(plan) and (
                task_plan.evaluate(plan, out_dir, policy) == result.get("task_results"))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error):
            same = False
        audit_report["task_replay"] = same
        if not same:
            audit_report["ok"] = False
            audit_report["blocking"].append("task_replay")
        receipt = json_read(receipt_path, default={})
        checks = {"result_digest": receipt.get("result_sha256") == _sha_of_file(result_path)}
        projected = result.get("output_contract") or {}
        checks["contract_consistency"] = set(projected) == set(receipt.get("contract", {})) and all(
            result.get(k) == v for k, v in projected.items())
        for k, digest in receipt.get("tables", {}).items():
            path = os.path.join(out_dir, os.path.basename(k))
            checks["table_" + k] = bool(path and digest and _sha_of_file(path) == digest)
        audit_report["delivery_checks"] = checks
        for key, passed in checks.items():
            if not passed:
                audit_report["ok"] = False
                audit_report["blocking"].append(key)
    audit_report["mode"] = "verify_delivery"
    json_write(os.path.join(out_dir, "audit-verify.json"), audit_report)
    print(json.dumps({
        "ok": audit_report["ok"],
        "blocking": audit_report["blocking"],
        "fingerprint": audit_report["fingerprint"],
        "checks": audit_report["summary"],
    }, ensure_ascii=False, indent=2))
    return 0 if audit_report["ok"] else 1


# ---------------------------------------------------------------------------
# CLI


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="科研资料库落库与归档（Research File Ledger）")
    parser.add_argument("--plan", help="可选的旧计划 JSON（默认不需要）")
    parser.add_argument("--decisions", default=None,
                        help="Agent 提交的 decisions.json；未指定时自动检测 work/decisions.json")
    parser.add_argument("--case", default=DEFAULT_CASE, help="case.json 路径")
    parser.add_argument("--input-dir", default=None, help="覆盖案例输入根目录")
    parser.add_argument("--out", default=None, help="输出目录（默认 /app/output）")
    parser.add_argument("--work", default=None, help="工作目录（默认 /app/work）")
    parser.add_argument("--dry-run", action="store_true", help="只扫描与规划，不写产物")
    parser.add_argument("--verify-delivery", action="store_true",
                        help="对已完成的交付重新核验")
    parser.add_argument("--resume", action="store_true", help="复用哈希缓存并跳过已核验副本")
    parser.add_argument("--recheck", action="store_true", help="对已存在的目标强制重新核验")
    parser.add_argument("--move", action="store_true", help="移动而非复制（默认复制）")
    parser.add_argument("--keep-extracted", action="store_true",
                        help="保留压缩包展开的临时文件")
    parser.add_argument("--expect-fingerprint", default=None,
                        help="期望的运行指纹（用于复跑一致性检查）")
    parser.add_argument("--json", action="store_true", help="stdout 输出结果 JSON")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    out_dir = resolve_output_root(args.out)
    work_dir = resolve_work_root(args.work)
    case = load_case(args.case)
    case_dir = os.path.dirname(case["_case_path"]) if case.get("_case_path") else None
    try:
        args.plan = task_plan.read_plan(args.plan, args.case, case)
        if args.verify_delivery:
            return verify_delivery(out_dir, work_dir, args.plan)
        if args.plan and args.move:
            raise ValueError("计划模式只允许复制")
    except (OSError, ValueError) as exc:
        print(json.dumps({"status":"error", "plan_error":str(exc)}, ensure_ascii=False))
        return 2
    input_root, root_source = resolve_input_root(case, case_dir, args.input_dir)
    materials = material_entries(case)
    if input_root is None and materials:
        input_root, root_source = "<case-materials>", "case.materials"
    if input_root is None:
        result = {
            "case_id": str(case.get("case_id") or "unknown-case"),
            "task": "research_file_ingestion",
            "status": "error",
            "status_reason": "找不到输入根目录：请提供 --input-dir 或在 case.json 中声明 input_root",
            "errors": [{"kind": "input_root_missing",
                        "message": "no input root resolved"}],
            "uncertainty": [], "artifacts": {},
        }
        ensure_dir(out_dir)
        json_write(os.path.join(out_dir, "result.json"), result)
        print(json.dumps(result, ensure_ascii=False, indent=2)[:2000])
        return 1
    if args.dry_run:
        policy, policy_info = load_policy(case, case_dir, task_plan.levels(args.plan))
        with tempfile.TemporaryDirectory() as scratch:
            issues = []
            if root_source == "case.materials":
                input_root, _, issues = stage_materials(materials, case_dir, scratch)
            excluded = {os.path.abspath(args.case), os.path.join(case_dir, "task.md")} if case_dir else set()
            inventory = inventory_module.scan(input_root, policy, exclude_abs=excluded)
            meta = metadata_module.extract(inventory["records"], policy, input_root, case_dir)
        plans = ingest_module.plan(inventory["records"], policy, meta["by_file"],
                                   os.path.join(out_dir, "library"))
        preview = {
            "dry_run": True,
            "material_issues": issues,
            "tasks": (args.plan or {}).get("tasks", []),
            "effective_levels": policy["library"]["levels"],
            "layout_conflict": bool(task_plan.levels(args.plan) and
                                    task_plan.levels(args.plan) != policy["library"]["levels"]),
            "case_id": case.get("case_id"),
            "input_root": input_root,
            "input_root_source": root_source,
            "policy_source": policy_info["source"],
            "stats": {key: inventory["stats"].get(key) for key in
                      ("files_scanned", "bytes_scanned", "max_depth", "accepted",
                       "unreadable_files", "unreadable_dirs", "symlinks",
                       "oversize", "excluded")},
            "metadata": {key: meta["stats"][key] for key in
                         ("fields_declared", "filled", "missing", "conflicts")},
            "planned": len(plans),
            "planned_collisions": sum(1 for plan in plans if plan["collision"]["applied"]),
            "planned_already_present": sum(1 for plan in plans
                                           if plan["action"] == "already_present"),
            "sample_targets": [plan["target_relpath"] for plan in plans[:10]],
            "wrote_nothing": True,
        }
        print(json.dumps(preview, ensure_ascii=False, indent=2))
        return 0

    try:
        result = run_pipeline(case, case.get("_case_path"), input_root, out_dir,
                              work_dir, args, root_source)
    except Exception as exc:  # noqa: BLE001 - the report must exist even on crash
        case_id = str(case.get("case_id") or "unknown-case")
        ensure_dir(out_dir)
        failure = {
            "case_id": case_id, "task": "research_file_ingestion",
            "status": "error", "generated_at": utc_now(),
            "status_reason": "未捕获异常：%s" % exc,
            "errors": [{"kind": "exception", "message": str(exc),
                        "traceback": traceback.format_exc()[-4000:]}],
            "uncertainty": [], "artifacts": {}, "summary": {},
        }
        json_write(os.path.join(out_dir, "result.json"), failure)
        print(json.dumps(failure, ensure_ascii=False, indent=2)[:4000], file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(json.dumps({
            "case_id": result["case_id"],
            "status": result["status"],
            "status_reason": result["status_reason"],
            "fingerprint": result.get("fingerprint"),
            "summary": result.get("summary"),
            "self_check": {check["id"]: ("pass" if check["pass"] else "fail")
                           for check in result["self_check"]["checks"]},
            "out": out_dir,
        }, ensure_ascii=False, indent=2))
    # "empty" is a legitimate finding (nothing to ingest), reported honestly;
    # only an error status is a non-zero exit.
    return 0 if result["status"] in ("complete", "partial", "empty") else 1


if __name__ == "__main__":
    sys.exit(main())
