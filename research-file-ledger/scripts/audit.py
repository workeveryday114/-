#!/usr/bin/env python3
"""Machine self-checks: the five questions a reviewer will ask anyway.

1. does every ingested file match its source hash?
2. does every metadata field carry a locator?
3. are duplicates/versions decided by content, not by name?
4. does the unprocessed list cover every anomaly the scan saw?
5. can someone else re-run this and get the same tree?

The audit is run at the end of every case and again by
``run_case.py --verify-delivery`` against the files actually on disk.
"""

from __future__ import annotations

import os

from lib_core import mode_string, run_fingerprint, sha256_file

BLOCKING_UNPROCESSED = {
    "oversize", "too_deep", "path_too_long", "special_file", "hash_error",
    "unreadable_file", "unreadable_dir", "stat_error", "symlink",
    "copy_failed", "target_verify_failed", "target_collision",
    "archive_unreadable", "archive_too_large", "policy_error",
}
INFORMATIONAL_UNPROCESSED = {
    "ext_mismatch", "name_sanitized", "name_control_chars", "name_too_long",
    "zero_byte", "size_changed_during_scan", "excluded_by_policy",
    "archive_member_rejected", "deep_source_path", "source_path_long",
    "name_encoding_invalid",
}


def check_hash_match(ingested, verify_disk=False):
    violations = []
    checked = 0
    for item in ingested:
        checked += 1
        if not item.get("hash_verified_final"):
            violations.append({"target": item.get("target_relpath"),
                               "issue": "final_hash_not_verified"})
            continue
        if item.get("target_sha256") != item.get("source_sha256"):
            violations.append({"target": item.get("target_relpath"),
                               "issue": "target_source_hash_mismatch"})
        if verify_disk:
            absolute = item.get("target_abspath")
            if not absolute or not os.path.isfile(absolute):
                violations.append({"target": item.get("target_relpath"),
                                   "issue": "target_missing_on_disk"})
                continue
            try:
                digest, _count = sha256_file(absolute)
            except OSError:
                violations.append({"target": item.get("target_relpath"),
                                   "issue": "target_unreadable"})
                continue
            if digest != item.get("source_sha256"):
                violations.append({"target": item.get("target_relpath"),
                                   "issue": "target_changed_after_ingest",
                                   "expected": item.get("source_sha256"),
                                   "actual": digest})
    return {
        "id": "hash_match_all",
        "title": "每个入库文件都能对上源文件哈希",
        "ok": not violations,
        "checked": checked,
        "violations": violations[:50],
        "violation_count": len(violations),
        "disk_reverified": bool(verify_disk),
    }


def check_metadata_provenance(rows, policy):
    violations = []
    declared_rules = {rule.get("id") for rule in
                      (policy.get("metadata", {}).get("filename_rules") or [])
                      if isinstance(rule, dict)}
    for row in rows:
        if row.get("status") not in ("filled", "conflict"):
            continue
        if not row.get("source") or not row.get("locator"):
            violations.append({"file": row.get("file"), "field": row.get("field"),
                               "issue": "missing_source_or_locator"})
            continue
        if row.get("source") == "filename":
            locator = str(row.get("locator"))
            if "filename:pattern=" not in locator and "filename:keyword=" not in locator:
                violations.append({"file": row.get("file"), "field": row.get("field"),
                                   "issue": "filename_value_without_declared_rule",
                                   "locator": locator})
    return {
        "id": "metadata_provenance",
        "title": "每个元数据字段都有出处（文件名来源必须命中已声明规则）",
        "ok": not violations,
        "checked": sum(1 for row in rows if row.get("status") in ("filled", "conflict")),
        "declared_filename_rules": sorted(item for item in declared_rules if item),
        "violations": violations[:50],
        "violation_count": len(violations),
    }


def check_dedup_by_content(records, duplicates, versions, name_collisions):
    violations = []
    by_relpath = {record["relpath"]: record for record in records}
    expected_groups = {}
    for record in records:
        if record.get("kind") == "file" and record.get("accepted") and record.get("sha256"):
            expected_groups.setdefault(record["sha256"], set()).add(record["relpath"])
    seen = set()
    for group in duplicates:
        members = [group.get("canonical") or {}] + list(group.get("copies") or [])
        digest = group.get("sha256")
        actual = {m.get("relpath") for m in members}
        if (len(actual) < 2 or len(actual) != len(members) or digest in seen or
                actual != expected_groups.get(digest) or group.get("count") != len(actual)):
            violations.append({"group": group.get("id"), "issue":"duplicate_members_mismatch"})
        seen.add(digest)
        hashes = set()
        for member in members:
            record = by_relpath.get(member.get("relpath"))
            if record is None:
                violations.append({"group": group.get("id"), "issue": "member_not_in_inventory",
                                   "path": member.get("relpath")})
                continue
            hashes.add(record.get("sha256"))
        if len(hashes) > 1 or (hashes and group.get("sha256") not in hashes):
            violations.append({"group": group.get("id"), "issue": "duplicate_group_hash_mismatch"})
    for digest, paths in expected_groups.items():
        if len(paths)>1 and digest not in seen:
            violations.append({"issue":"missing_duplicate_group","sha256":digest})
    for chain in versions:
        tokens = {m.get("relpath"):m.get("version_token") for m in chain.get("members",[])}
        for relation in chain.get("relations") or []:
            a, b = relation.get("superseded"), relation.get("superseded_by")
            if (relation.get("basis") != "inferred_numeric_order" or relation.get("confirmed") is not False
                    or a not in by_relpath or b not in by_relpath
                    or by_relpath[a].get("sha256") != relation.get("sha_before")
                    or by_relpath[b].get("sha256") != relation.get("sha_after")
                    or type(tokens.get(a)) is not int or type(tokens.get(b)) is not int
                    or tokens[a] >= tokens[b]):
                violations.append({"chain":chain.get("id"),"issue":"invalid_version_evidence"})
            if relation.get("sha_before") == relation.get("sha_after"):
                violations.append({"chain": chain.get("id"),
                                   "issue": "version_pair_same_hash",
                                   "path": relation.get("superseded")})
        if chain.get("identity", {}).get("kind") not in (
                "metadata_identity", "filename_version_token"):
            violations.append({"chain": chain.get("id"), "issue": "chain_without_basis"})
        if not (chain.get("relations") or []):
            violations.append({"chain": chain.get("id"), "issue": "empty_chain"})
    for collision in name_collisions:
        hashes = {member.get("sha256") for member in collision.get("members") or []}
        if len(hashes) < 2:
            violations.append({"basename": collision.get("basename"),
                               "issue": "collision_without_distinct_content"})
    return {
        "id": "dedup_by_content",
        "title": "重复与版本按内容哈希判定，不按文件名判定",
        "ok": not violations,
        "duplicate_groups_checked": len(duplicates),
        "version_chains_checked": len(versions),
        "name_collisions_checked": len(name_collisions),
        "violations": violations[:50],
        "violation_count": len(violations),
    }


def check_unprocessed_coverage(records, unprocessed):
    listed = {(row.get("path"), row.get("kind")) for row in unprocessed}
    violations = []
    expected = 0
    for record in records:
        kinds = set(record.get("anomalies") or [])
        if record.get("kind") == "excluded":
            kinds = {"excluded_by_policy"}
        if not kinds:
            continue
        expected += 1
        missing = [kind for kind in kinds if (record["relpath"], kind) not in listed]
        if missing:
            violations.append({"path": record["relpath"], "missing_kinds": sorted(missing)})
    return {
        "id": "unprocessed_coverage",
        "title": "未处理清单覆盖扫描到的每一类异常（无静默跳过）",
        "ok": not violations,
        "anomalous_records": expected,
        "listed_rows": len(unprocessed),
        "violations": violations[:50],
        "violation_count": len(violations),
    }


def check_no_overwrite(ingested):
    by_target = {}
    for item in ingested:
        by_target.setdefault(item.get("target_relpath"), set()).add(
            item.get("source_sha256"))
    violations = [{"target": target, "distinct_sources": len(hashes)}
                  for target, hashes in by_target.items() if len(hashes) > 1]
    return {
        "id": "no_silent_overwrite",
        "title": "同名目标从不覆盖（一个目标只对应一份内容）",
        "ok": not violations,
        "targets": len(by_target),
        "violations": violations,
        "violation_count": len(violations),
    }


def check_reproducible(ingested, records, policy_fingerprint, expected=None):
    pairs = [(item.get("target_relpath"), item.get("target_sha256")) for item in ingested]
    fingerprint = run_fingerprint(pairs)
    violations = []
    if expected and expected != fingerprint:
        violations.append({"issue": "fingerprint_mismatch", "expected": expected,
                           "actual": fingerprint})
    return {
        "id": "reproducible",
        "title": "同一输入可复跑出同一棵目录树（运行指纹一致）",
        "ok": not violations,
        "fingerprint": fingerprint,
        "policy_fingerprint": policy_fingerprint,
        "method": "sha256 over sorted (target_relpath, target_sha256)",
        "expected": expected,
        "violations": violations,
        "violation_count": len(violations),
    }


def check_archive(archive_info, manifest_rows):
    violations = []
    if not archive_info.get("entries") and not archive_info.get("path") \
            and not archive_info.get("name") and not archive_info.get("error") and not manifest_rows:
        return {"id": "archive_integrity",
                "title": "归档包逐成员复核哈希，清单与包内容一致",
                "ok": True, "entries": 0, "note": "没有可归档文件，未生成归档包",
                "violations": [], "violation_count": 0}
    if archive_info.get("error"):
        violations.append({"issue": archive_info["error"]})
    if not archive_info.get("verified"):
        violations.append({"issue": "archive_not_verified"})
    if archive_info.get("entries") != len(manifest_rows):
        violations.append({"issue": "entry_count_mismatch",
                           "archive": archive_info.get("entries"),
                           "manifest": len(manifest_rows)})
    verify = archive_info.get("verification") or {}
    if verify and not verify.get("ok"):
        violations.append({"issue": "member_hash_mismatch",
                           "detail": verify.get("mismatches"),
                           "missing": verify.get("missing")})
    return {
        "id": "archive_integrity",
        "title": "归档包逐成员复核哈希，清单与包内容一致",
        "ok": not violations,
        "entries": archive_info.get("entries"),
        "archive_sha256": archive_info.get("sha256"),
        "violations": violations,
        "violation_count": len(violations),
    }


def check_status_honesty(status, unprocessed, failures, checks):
    blocking = [row for row in unprocessed if row.get("kind") in BLOCKING_UNPROCESSED]
    failed_checks = [check["id"] for check in checks if not check["ok"]]
    violations = []
    if status not in ("empty", "partial", "error", "complete"):
        violations.append({"issue":"invalid_status"})
    if status == "complete":
        if blocking:
            violations.append({"issue": "complete_with_blocking_unprocessed",
                               "count": len(blocking)})
        if failures:
            violations.append({"issue": "complete_with_failures", "count": len(failures)})
        if failed_checks:
            violations.append({"issue": "complete_with_failed_checks",
                               "checks": failed_checks})
    return {
        "id": "status_honesty",
        "title": "状态与证据一致：有失败项时绝不报告“全部完成”",
        "ok": not violations,
        "status": status,
        "blocking_unprocessed": len(blocking),
        "failed_checks": failed_checks,
        "violations": violations,
        "violation_count": len(violations),
    }


def run_checks(result, records, ingested, metadata_rows, versions_bundle,
               archive_info, manifest_rows, unprocessed, policy, policy_fingerprint,
               expected_fingerprint=None, verify_disk=False):
    checks = [
        check_hash_match(ingested, verify_disk=verify_disk),
        check_metadata_provenance(metadata_rows, policy),
        check_dedup_by_content(records, versions_bundle.get("duplicates") or [],
                               versions_bundle.get("versions") or [],
                               versions_bundle.get("name_collisions") or []),
        check_unprocessed_coverage(records, unprocessed),
        check_no_overwrite(ingested),
        check_reproducible(ingested, records, policy_fingerprint, expected_fingerprint),
        check_archive(archive_info, manifest_rows),
    ]
    checks.append(check_status_honesty(result.get("status"), unprocessed,
                                       result.get("errors") or [], checks))
    blocking = [check["id"] for check in checks if not check["ok"]]
    return {
        "ok": not blocking,
        "checks": checks,
        "blocking": blocking,
        "fingerprint": checks[5]["fingerprint"],
        "summary": {check["id"]: ("pass" if check["ok"] else "fail") for check in checks},
    }


def decide_status(inventory, records, ingested, failures, archive_info):
    """complete / partial / empty / error, with an explicit reason."""
    stats = inventory.get("stats") or {}
    if inventory.get("root_error"):
        return "error", "输入根目录不可用：%s" % inventory["root_error"]
    if not stats.get("root_readable"):
        return "error", "输入根目录不可读（权限或挂载问题）"
    file_records = [record for record in records if record.get("kind") == "file"]
    if not file_records:
        return "empty", "输入目录中没有任何普通文件"
    blocking = [row for row in journal_blocking(records)]
    if failures:
        return "partial", "有 %d 个文件落库失败，详见未处理清单" % len(failures)
    if blocking:
        return "partial", "有 %d 项异常未处理（超大/过深/不可读/链接等），详见未处理清单" % len(blocking)
    if not ingested:
        return "empty", "扫描到文件但没有可入库项"
    if archive_info and archive_info.get("error"):
        return "partial", "归档构建/校验异常：%s" % archive_info["error"]
    return "complete", "全部可入库文件均已落库并通过双重哈希复核"


def journal_blocking(records):
    rows = []
    for record in records:
        if record.get("kind") == "excluded":
            continue
        if record.get("accepted"):
            continue
        blocking = [item for item in (record.get("anomalies") or [])
                    if item in BLOCKING_UNPROCESSED]
        if blocking:
            rows.append(record)
    return rows
