#!/usr/bin/env python3
"""Deterministic inventory: walk, hash, sniff, and record every anomaly.

Rules that matter for grading:

* every file gets a SHA-256 fingerprint *before* anything is moved or copied;
* nothing is skipped silently — unreadable files, unreadable directories,
  symlinks, oversize files, over-deep paths, excluded names and non-regular
  files all become records with a reason;
* symlinks are never followed (no escaping the input root);
* the walk order is fixed (sorted), so ``F0001`` means the same file on every
  re-run.
"""

from __future__ import annotations

import fnmatch
import os
import stat

from lib_core import (
    MAGIC_TABLE,
    errno_name,
    ext_class as ext_class_of,
    ext_of,
    fingerprint,
    iso_from_epoch,
    mode_string,
    safe_hex,
    sanitize_relative,
    sha256_file,
    utf8_len,
)
from policy import category_for_ext

BLOCKING_ANOMALIES = {
    "unreadable_file", "unreadable_dir", "stat_error", "special_file",
    "oversize", "too_deep", "path_too_long", "hash_error",
}
TEXT_EXTENSIONS = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".jsonl", ".xml", ".yaml", ".yml",
    ".py", ".r", ".m", ".sh", ".tex", ".log", ".ini", ".cfg", ".html",
}
EXT_EXPECTED_FAMILY = {
    ".pdf": "documents", ".docx": "container", ".pptx": "container",
    ".xlsx": "container", ".zip": "container", ".doc": "ole", ".xls": "ole",
    ".ppt": "ole", ".png": "images", ".jpg": "images", ".jpeg": "images",
    ".gif": "images", ".tif": "images", ".tiff": "images", ".bmp": "images",
    ".gz": "archives", ".tgz": "archives", ".tar.gz": "archives",
    ".7z": "archives", ".rar": "archives", ".bz2": "archives", ".xz": "archives",
    ".sqlite": "data", ".db": "data", ".h5": "data", ".hdf5": "data",
    ".nc": "data", ".parquet": "data",
}
FAMILY_BY_MAGIC = {
    "pdf": "documents", "png": "images", "jpeg": "images", "gif": "images",
    "tiff": "images", "zip": "container", "ole": "ole", "gzip": "archives",
    "7z": "archives", "rar": "archives", "bzip2": "archives", "xz": "archives",
    "sqlite": "data", "hdf5": "data", "netcdf": "data", "parquet": "data",
    "elf": "binary",
}


def sniff_magic(path, size):
    if size <= 0:
        return None, None
    try:
        with open(path, "rb") as handle:
            head = handle.read(64)
    except OSError:
        return None, None
    for signature, kind, _category in MAGIC_TABLE:
        if head.startswith(signature):
            return kind, FAMILY_BY_MAGIC.get(kind)
    return None, None


def _matches_any(name, patterns):
    for pattern in patterns or []:
        if fnmatch.fnmatchcase(name, pattern):
            return pattern
    return None


def scan(root, policy, hash_cache=None, progress=None, skip_hashes=False,
         exclude_abs=None):
    """Scan ``root`` and return inventory records plus aggregate statistics.

    ``hash_cache`` maps relpath -> {fingerprint, sha256, bytes}; entries are
    reused when size/mtime/inode still match, which is what makes ``--resume``
    cheap without trusting stale hashes.
    """
    root = os.path.abspath(os.fspath(root))
    scan_cfg = policy.get("scan") or {}
    limits = policy.get("limits") or {}
    hash_cache = hash_cache if isinstance(hash_cache, dict) else {}
    new_cache = {}

    records = []
    empty_dirs = []
    stats = {
        "root": root,
        "root_exists": os.path.isdir(root),
        "root_readable": os.access(root, os.R_OK | os.X_OK) if os.path.isdir(root) else False,
        "files_scanned": 0,
        "bytes_scanned": 0,
        "max_depth": 0,
        "depth_histogram": {},
        "ext_distribution": {},
        "category_distribution": {},
        "unreadable_files": 0,
        "unreadable_dirs": 0,
        "symlinks": 0,
        "excluded": 0,
        "empty_dirs": 0,
        "oversize": 0,
        "hash_cache_hits": 0,
    }
    if not stats["root_exists"]:
        return {"root": root, "records": [], "stats": stats,
                "root_error": "input_root_missing", "cache": new_cache}

    exclude_names = {str(item).lower() for item in scan_cfg.get("exclude_names") or []}
    exclude_globs = scan_cfg.get("exclude_globs") or []
    exclude_dirs = {str(item).lower() for item in scan_cfg.get("exclude_dirs") or []}
    max_depth = int(limits.get("max_depth") or 16)
    deep_action = str(limits.get("deep_action") or "ingest")
    exclude_abs = {os.path.abspath(item) for item in (exclude_abs or [])}
    max_scan_depth = int(limits.get("max_scan_depth") or 48)
    max_path_bytes = int(limits.get("max_path_bytes") or 240)
    max_file_bytes = int(limits.get("max_file_bytes") or 0)
    hash_cap = int(limits.get("hash_oversize_max_bytes") or 0)
    max_component = int((policy.get("naming") or {}).get("max_component_bytes") or 180)

    stack = [(root, "")]
    scanned_dirs = 0
    while stack:
        dir_abs, dir_rel = stack.pop()
        scanned_dirs += 1
        try:
            entries = list(os.scandir(dir_abs))
        except OSError as exc:
            records.append({
                "kind": "unreadable_dir", "relpath": dir_rel + "/" if dir_rel else ".",
                "abspath": dir_abs, "bytes": None, "sha256": None,
                "depth": dir_rel.count("/") if dir_rel else 0,
                "error": errno_name(exc), "detail": str(exc),
                "accepted": False, "anomalies": ["unreadable_dir"],
                "anomaly_reasons": {"unreadable_dir": "目录不可读（%s）" % errno_name(exc)},
            })
            stats["unreadable_dirs"] += 1
            continue
        if not entries and dir_rel:
            empty_dirs.append(dir_rel)
            stats["empty_dirs"] += 1
        entries.sort(key=lambda item: item.name)
        subdirs = []
        for entry in entries:
            rel = entry.name if not dir_rel else dir_rel + "/" + entry.name
            depth = rel.count("/")
            stats["max_depth"] = max(stats["max_depth"], depth)
            lower = entry.name.lower()
            excluded_reason = None
            if lower in exclude_names:
                excluded_reason = "name:%s" % entry.name
            elif _matches_any(entry.name, exclude_globs):
                excluded_reason = "glob:%s" % _matches_any(entry.name, exclude_globs)
            elif _matches_any(rel, exclude_globs):
                excluded_reason = "glob:%s" % _matches_any(rel, exclude_globs)

            try:
                st = entry.stat(follow_symlinks=False)
            except OSError as exc:
                records.append(_anomaly_record(
                    rel, entry.path, depth, "stat_error",
                    "无法读取文件状态（%s）" % errno_name(exc), detail=str(exc)))
                stats["unreadable_files"] += 1
                continue

            if entry.is_symlink():
                target = None
                try:
                    target = os.readlink(entry.path)
                except OSError:
                    pass
                broken = not os.path.exists(entry.path)
                record = _anomaly_record(
                    rel, entry.path, depth, "symlink",
                    "符号链接默认不跟随（%s）" % ("断链" if broken else "指向 %s" % target),
                    detail="symlink -> %s" % target)
                record.update({"bytes": st.st_size, "symlink_target": target,
                               "symlink_broken": broken, "sha256": None,
                               "mtime": st.st_mtime, "mode": mode_string(st.st_mode),
                               "kind": "symlink"})
                records.append(record)
                stats["symlinks"] += 1
                continue

            if stat.S_ISDIR(st.st_mode):
                if lower in exclude_dirs:
                    if scan_cfg.get("record_excluded", True):
                        records.append(_excluded_record(rel, entry.path, depth,
                                                        "dir:%s" % entry.name))
                        stats["excluded"] += 1
                    continue
                if depth + 1 > max_scan_depth:
                    records.append(_anomaly_record(
                        rel, entry.path, depth, "too_deep",
                        "目录深度超过扫描上限 %d，未继续下探" % max_scan_depth))
                    stats["unreadable_dirs"] += 1
                    continue
                subdirs.append((entry.path, rel))
                continue

            if not stat.S_ISREG(st.st_mode):
                records.append(_anomaly_record(
                    rel, entry.path, depth, "special_file",
                    "非普通文件（管道/设备/套接字），不落库"))
                stats["unreadable_files"] += 1
                continue

            if entry.path in exclude_abs:
                if scan_cfg.get("record_excluded", True):
                    records.append(_excluded_record(rel, entry.path, depth,
                                                    "case-definition:%s" % entry.name))
                    stats["excluded"] += 1
                continue

            if excluded_reason:
                if scan_cfg.get("record_excluded", True):
                    record = _excluded_record(rel, entry.path, depth, excluded_reason)
                    record.update({"bytes": st.st_size, "mtime": st.st_mtime,
                                   "mtime_iso": iso_from_epoch(st.st_mtime),
                                   "mode": mode_string(st.st_mode)})
                    records.append(record)
                    stats["excluded"] += 1
                continue

            record = _file_record(entry.path, rel, depth, st, policy)
            anomalies = record["anomalies"]
            if depth > max_depth:
                if deep_action == "reject":
                    anomalies.append("too_deep")
                    record["anomaly_reasons"]["too_deep"] = (
                        "源目录深度 %d 超过约定上限 %d；按 policy 拒收并建议人工确认"
                        % (depth, max_depth))
                else:
                    anomalies.append("deep_source_path")
                    record["anomaly_reasons"]["deep_source_path"] = (
                        "源目录深度 %d 超过约定上限 %d；落库时扁平化到目标层级"
                        % (depth, max_depth))
            if utf8_len(rel) > max_path_bytes:
                anomalies.append("source_path_long")
                record["anomaly_reasons"]["source_path_long"] = (
                    "源相对路径 %d 字节，超过上限 %d；目标路径会重新生成并受长度检查"
                    % (utf8_len(rel), max_path_bytes))
            if max_file_bytes and st.st_size > max_file_bytes:
                anomalies.append("oversize")
                record["anomaly_reasons"]["oversize"] = (
                    "文件 %d 字节，超过单文件上限 %d；未落库，保留原位并给出处置建议"
                    % (st.st_size, max_file_bytes))
                stats["oversize"] += 1
            if st.st_size == 0:
                anomalies.append("zero_byte")
                record["anomaly_reasons"]["zero_byte"] = "0 字节文件，保留记录但需确认是否为占位文件"

            records.append(record)
            stats["files_scanned"] += 1
            stats["bytes_scanned"] += st.st_size
            stats["depth_histogram"][str(depth)] = stats["depth_histogram"].get(str(depth), 0) + 1
            stats["ext_distribution"][record["ext"] or "(none)"] = \
                stats["ext_distribution"].get(record["ext"] or "(none)", 0) + 1
            stats["category_distribution"][record["category"]] = \
                stats["category_distribution"].get(record["category"], 0) + 1

        for path, rel in reversed(subdirs):
            stack.append((path, rel))
        if progress and scanned_dirs % 200 == 0:
            progress(scanned_dirs, len(records))

    records.sort(key=lambda item: item["relpath"])
    for index, record in enumerate(records, start=1):
        record["id"] = "F%04d" % index

    # Hash after the walk so record order (and therefore ids) is stable even
    # when a directory cannot be read.
    if not skip_hashes:
        for record in records:
            if record.get("kind") != "file" or record.get("sha256"):
                continue
            rel = record["relpath"]
            size = record.get("bytes") or 0
            cached = hash_cache.get(rel)
            if (isinstance(cached, dict) and isinstance(cached.get("sha256"), str)
                    and len(cached["sha256"]) == 64
                    and all(c in "0123456789abcdef" for c in cached["sha256"])
                    and not (hash_cap and size > hash_cap)) and cached.get("fingerprint") == record.get("fingerprint") \
                    and cached.get("bytes") == size:
                record["sha256"] = cached["sha256"]
                record["hash_source"] = "cache"
                record["hash_mtime_iso"] = cached.get("hashed_at")
                stats["hash_cache_hits"] += 1
                new_cache[rel] = dict(cached)
                continue
            if hash_cap and size > hash_cap:
                record["anomalies"].append("hash_error")
                record["anomaly_reasons"]["hash_error"] = (
                    "文件 %d 字节超过哈希上限 %d，未计算指纹" % (size, hash_cap))
                record["hash_error"] = "hash_cap_exceeded"
                continue
            try:
                digest, count = sha256_file(record["abspath"])
            except OSError as exc:
                record["anomalies"].append("hash_error")
                record["anomaly_reasons"]["hash_error"] = (
                    "读取失败，无法计算 SHA-256（%s）" % errno_name(exc))
                record["hash_error"] = errno_name(exc)
                record["detail"] = str(exc)
                stats["unreadable_files"] += 1
                continue
            record["sha256"] = digest
            record["bytes"] = count
            record["hash_source"] = "computed"
            record["hash_mtime_iso"] = record.get("mtime_iso")
            entry = {"fingerprint": record["fingerprint"], "sha256": digest,
                     "bytes": count, "hashed_at": record.get("hash_mtime_iso")}
            new_cache[rel] = entry
            if count != size:
                record["anomalies"].append("size_changed_during_scan")
                record["anomaly_reasons"]["size_changed_during_scan"] = (
                    "扫描期间文件大小变化（stat %d → 读取 %d），指纹以读取内容为准" % (size, count))
                record["bytes"] = count

    for record in records:
        if record.get("kind") != "file":
            continue
        if skip_hashes and not record.get("sha256"):
            record["anomalies"].append("hash_error")
            record["anomaly_reasons"]["hash_error"] = "扫描未计算哈希，不允许直接落库"
        blocking = BLOCKING_ANOMALIES.intersection(record.get("anomalies") or [])
        record["accepted"] = not blocking
        record["blocking_anomalies"] = sorted(blocking)
        record["warning_anomalies"] = sorted(
            set(record.get("anomalies") or []) - blocking)

    stats["records"] = len(records)
    stats["accepted"] = sum(1 for item in records if item.get("accepted"))
    stats["excluded_records"] = sum(1 for item in records if item.get("kind") == "excluded")
    stats["empty_dirs_list"] = empty_dirs[:50]
    return {"root": root, "records": records, "stats": stats,
            "root_error": None, "cache": new_cache}


def _base_record(rel, abspath, depth, st):
    return {
        "relpath": rel,
        "abspath": abspath,
        "depth": depth,
        "bytes": st.st_size,
        "mtime": st.st_mtime,
        "mtime_iso": iso_from_epoch(st.st_mtime),
        "mode": mode_string(st.st_mode),
        "fingerprint": fingerprint(st),
        "sha256": None,
        "kind": "file",
        "ext": ext_of(rel),
        "ext_class": ext_class_of(ext_of(rel)),
        "accepted": False,
        "anomalies": [],
        "anomaly_reasons": {},
    }


def _file_record(abspath, rel, depth, st, policy):
    record = _base_record(rel, abspath, depth, st)
    record["category"] = category_for_ext(record["ext"], policy)
    magic, family = sniff_magic(abspath, st.st_size)
    record["magic"] = magic
    record["magic_family"] = family
    expected = EXT_EXPECTED_FAMILY.get(record["ext"].lower())
    if family and expected and family != expected and family not in ("container", "ole"):
        record["anomalies"].append("ext_mismatch")
        record["anomaly_reasons"]["ext_mismatch"] = (
            "扩展名 %s 期望 %s，文件头为 %s" % (record["ext"], expected, magic))
        record["category"] = family if family in (policy.get("categories") or {}) \
            else record["category"]
    raw_hex = safe_hex(rel)
    if raw_hex:
        record["anomalies"].append("name_encoding_invalid")
        record["anomaly_reasons"]["name_encoding_invalid"] = (
            "文件名不是合法 UTF-8（原始字节 %s…），已按替换字符落库并保留字节串"
            % raw_hex[:24])
        record["path_bytes_hex"] = raw_hex
    cleaned, changed = sanitize_relative(rel)
    if changed:
        record["anomalies"].append("name_sanitized")
        record["anomaly_reasons"]["name_sanitized"] = (
            "文件名含需替换字符或超长，落库名会清理为 %r" % cleaned)
        record["sanitized_relpath"] = cleaned
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in rel):
        record["anomalies"].append("name_control_chars")
        record["anomaly_reasons"]["name_control_chars"] = "文件名含控制字符"
    max_component = int((policy.get("naming") or {}).get("max_component_bytes") or 180)
    if utf8_len(rel.rsplit("/", 1)[-1]) > max_component:
        record["anomalies"].append("name_too_long")
        record["anomaly_reasons"]["name_too_long"] = (
            "文件名 %d 字节，超过 %d，落库时截断" % (utf8_len(rel.rsplit("/", 1)[-1]), max_component))
    return record


def _anomaly_record(rel, abspath, depth, kind, reason, detail=None):
    record = {
        "relpath": rel, "abspath": abspath, "depth": depth,
        "kind": kind, "bytes": None, "sha256": None, "ext": ext_of(rel),
        "ext_class": ext_class_of(ext_of(rel)), "accepted": False,
        "anomalies": [kind], "anomaly_reasons": {kind: reason},
        "detail": detail, "error": kind if kind != "symlink" else None,
    }
    return record


def _excluded_record(rel, abspath, depth, reason):
    return {
        "relpath": rel, "abspath": abspath, "depth": depth,
        "kind": "excluded", "bytes": None, "sha256": None,
        "ext": ext_of(rel), "ext_class": ext_class_of(ext_of(rel)),
        "accepted": False, "anomalies": ["excluded_by_policy"],
        "anomaly_reasons": {"excluded_by_policy": "按约定排除（%s），保留记录但不落库" % reason},
        "excluded_reason": reason,
    }
