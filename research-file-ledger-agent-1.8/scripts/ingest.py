#!/usr/bin/env python3
"""Ingest: plan the target tree, copy without ever overwriting, verify twice.

Design rules:

* the target path is derived from the policy (levels + naming template), never
  from the source directory shape;
* a same-name target is **never** overwritten.  Same content → idempotent skip;
  different content → deterministic ``__cN`` suffix (the version chain is
  rebuilt separately from content hashes);
* every copy is verified twice: while staging (hash computed during the copy)
  and again after the file lands at its final path.
"""

from __future__ import annotations

import hashlib
import tempfile
import os
import shutil
import stat
import time
from datetime import date

from lib_core import (
    ensure_dir,
    errno_name,
    mode_string,
    sanitize_component,
    sha256_file,
)
from policy import access_description, access_for, defaults, level_tokens, retention_for


def _token_values(record, fields, policy):
    def pick(name, fallback):
        entry = (fields or {}).get(name) or {}
        value = entry.get("value")
        if value is None or value == "":
            return fallback
        return str(value)

    base = defaults(policy)
    return {
        "stem": sanitize_component(os.path.splitext(os.path.basename(record["relpath"]))[0]),
        "ext": os.path.splitext(os.path.basename(record["relpath"]))[1],
        "hash8": (record.get("sha256") or "00000000")[:8],
        "category": record.get("category") or base.get("category", "other"),
        "ext_class": record.get("ext_class") or base.get("ext_class", "noext"),
        "year": pick("year", base.get("year", "unknown")),
        "doc_type": pick("doc_type", base.get("doc_type", "unknown")),
        "project": pick("project_id", base.get("project", "unknown")),
    }


def _render_name(tokens, policy):
    pattern = (policy.get("naming") or {}).get("pattern") or "{stem}{ext}"
    try:
        name = pattern.format_map(tokens)
    except (KeyError, IndexError, ValueError):
        name = tokens["stem"] + tokens["ext"]
    if tokens.get("ext") and not os.path.splitext(name)[1]:
        name += tokens["ext"]
    return sanitize_component(
        name, int((policy.get("naming") or {}).get("max_component_bytes") or 180))


def _suffix_name(filename, suffix):
    stem, ext = os.path.splitext(filename)
    return "%s%s%s" % (stem, suffix, ext)


def _file_sha_cached(path, cache):
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, st.st_size, st.st_mtime_ns)
    if key in cache:
        return cache[key]
    try:
        digest, _count = sha256_file(path)
    except OSError:
        digest = None
    cache[key] = digest
    return digest


def _origin_label(record):
    origin = record.get("origin")
    if isinstance(origin, dict) and origin.get("archive"):
        return "archive:%s!/%s" % (origin.get("archive"), origin.get("member"))
    return "original"


def plan(records, policy, metadata_by_file, library_root):
    """Compute deterministic target paths and collision decisions."""
    plans = []
    existing_cache = {}
    claimed = {}
    suffix_format = (policy.get("naming") or {}).get("suffix_format") or "__c{index}"
    collision_mode = (policy.get("naming") or {}).get("collision") or "suffix"
    for record in records:
        if record.get("kind") != "file" or not record.get("accepted"):
            continue
        fields = metadata_by_file.get(record["relpath"]) or {}
        tokens = _token_values(record, fields, policy)
        name = _render_name(tokens, policy)
        components = []
        for token in level_tokens(policy):
            components.append(sanitize_component(
                str(tokens.get(token) or defaults(policy).get(token) or "unknown")))
        base_rel = "/".join(components + [name])
        base_abs = os.path.join(library_root, *base_rel.split("/"))

        target_rel = base_rel
        target_abs = base_abs
        action = "copied"
        index = 1
        if base_abs in claimed or os.path.lexists(base_abs):
            if base_abs in claimed:
                action = "collision"
            else:
                digest = _file_sha_cached(base_abs, existing_cache)
                if digest and digest == record.get("sha256"):
                    action = "already_present"
                else:
                    action = "collision"
            if action == "collision" and collision_mode == "error":
                action = "reject_collision"
            while action == "collision":
                index += 1
                suffix = suffix_format.format(index=index)
                target_rel = "/".join(components + [_suffix_name(name, suffix)])
                target_abs = os.path.join(library_root, *target_rel.split("/"))
                if target_abs in claimed:
                    continue
                if os.path.lexists(target_abs):
                    digest = _file_sha_cached(target_abs, existing_cache)
                    if digest and digest == record.get("sha256"):
                        action = "already_present"
                        break
                    continue
                action = "copied"
                break
            if index == 1:
                collisions = {"index": 1, "applied": False}
            else:
                collisions = {"index": index, "applied": True,
                              "base": base_rel, "rule": "suffix"}
        else:
            collisions = {"index": 1, "applied": False}
        claimed[target_abs] = True
        category = record.get("category") or "other"
        plans.append({
            "record": record,
            "source_relpath": record["relpath"],
            "source_abspath": record["abspath"],
            "source_sha256": record.get("sha256"),
            "source_bytes": record.get("bytes"),
            "target_relpath": target_rel,
            "target_abspath": target_abs,
            "action": action,
            "collision": collisions,
            "tokens": {key: value for key, value in tokens.items()
                       if key not in ("stem",)},
            "category": category,
            "ext_class": record.get("ext_class"),
            "origin": _origin_label(record),
            "retention_years": retention_for(policy, category),
            "access_scope": access_for(policy, category),
            "access_description": access_description(policy, access_for(policy, category)),
        })
    plans.sort(key=lambda item: item["target_relpath"])
    return plans


def _expiry(mtime, years):
    if not mtime:
        return None
    try:
        stamp = time.gmtime(float(mtime))
        month, day_of_month = stamp.tm_mon, stamp.tm_mday
        if month == 2 and day_of_month == 29:
            day_of_month = 28
        return date(stamp.tm_year + years, month, day_of_month).isoformat()
    except (OverflowError, ValueError, OSError):
        return None


def _fsync_dir(path):
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _copy_hashed(source, temp):
    digest = hashlib.sha256()
    total = 0
    with os.fdopen(temp, "wb") as writer, open(source, "rb") as reader:
        while True:
            block = reader.read(1 << 20)
            if not block:
                break
            digest.update(block)
            writer.write(block)
            total += len(block)
        writer.flush()
        os.fsync(writer.fileno())
    return digest.hexdigest(), total


def _apply_mode(path, mode_text, permissions):
    if not permissions.get("apply", True):
        return True, None
    try:
        os.chmod(path, int(str(mode_text), 8))
        return True, None
    except (OSError, ValueError) as exc:
        return False, errno_name(exc)


def execute(plans, policy, journal, library_root, move=False, recheck=False):
    permissions = policy.get("permissions") or {}
    file_mode = permissions.get("file_mode") or "0444"
    dir_mode = permissions.get("dir_mode") or "0755"
    preserve_mtime = permissions.get("preserve_mtime", True)
    max_target_path = int((policy.get("limits") or {}).get("max_path_bytes") or 240)
    counts = {"copied": 0, "already_present": 0, "moved": 0, "failed": 0,
              "bytes_copied": 0, "verified": 0, "permission_warnings": 0,
              "rechecked": 0}
    ingested = []
    failures = []

    ensure_dir(library_root)
    try:
        os.chmod(library_root, int(str(dir_mode), 8))
    except (OSError, ValueError):
        pass

    for item in plans:
        record = item["record"]
        source = item["source_abspath"]
        target = item["target_abspath"]
        source_sha = item["source_sha256"]
        entry = {
            "source_relpath": item["source_relpath"],
            "source_path_hex": record.get("path_bytes_hex"),
            "source_sha256": source_sha,
            "source_bytes": item["source_bytes"],
            "target_relpath": item["target_relpath"],
            "target_abspath": target,
            "target_sha256": None,
            "target_bytes": None,
            "action": None,
            "hash_verified_staging": None,
            "hash_verified_final": None,
            "collision": item["collision"],
            "category": item["category"],
            "ext_class": item["ext_class"],
            "retention_years": item["retention_years"],
            "expires_on": _expiry(record.get("mtime"), item["retention_years"]),
            "access_scope": item["access_scope"],
            "origin": item["origin"],
            "journal_seq": [],
        }

        if item["action"] == "already_present" and not recheck:
            digest = _file_sha_cached(target, {}) if os.path.exists(target) else None
            if digest == source_sha:
                entry.update({"target_sha256": digest, "action": "already_present",
                              "hash_verified_final": True,
                              "target_bytes": record.get("bytes")})
                log = journal.log("ingest", "already_present", source=item["source_relpath"],
                                  target=item["target_relpath"], result="ok",
                                  sha_before=source_sha, sha_after=digest,
                                  detail="目标已存在且内容哈希一致，跳过重复复制")
                entry["journal_seq"].append(log["seq"])
                counts["already_present"] += 1
                counts["verified"] += 1
                ingested.append(entry)
                continue
            item["action"] = "copied"

        temp = None
        try:
            if item["action"] == "reject_collision":
                raise _IngestError("target_collision", "命名规则禁止重名，保留源件")
            relative_target = os.path.relpath(target, library_root)
            if len(relative_target.encode("utf-8")) > max_target_path:
                raise _IngestError(
                    "path_too_long",
                    "库内目标路径 %d 字节，超过上限 %d；请缩短命名模板或目录层级"
                    % (len(relative_target.encode("utf-8")), max_target_path))
            parent = os.path.dirname(target)
            ensure_dir(parent)
            try:
                os.chmod(parent, int(str(dir_mode), 8))
            except (OSError, ValueError):
                pass
            fd, temp = tempfile.mkstemp(prefix=".rfl-stage-", dir=parent)
            staging_sha, copied = _copy_hashed(source, fd)
            log = journal.log("ingest", "staged", source=item["source_relpath"],
                              target=item["target_relpath"], result="ok",
                              bytes_=copied, sha_before=source_sha,
                              sha_after=staging_sha,
                              detail="临时文件写入完成，待校验后落位")
            entry["journal_seq"].append(log["seq"])
            if staging_sha != source_sha:
                raise _IngestError("target_verify_failed",
                                   "暂存文件哈希与源不一致：%s != %s" % (staging_sha, source_sha))
            entry["hash_verified_staging"] = True

            if os.path.lexists(target):
                digest = _file_sha_cached(target, {})
                if digest == source_sha:
                    os.unlink(temp)
                    entry.update({"target_sha256": digest, "action": "already_present",
                                  "target_bytes": copied, "hash_verified_final": True})
                    log = journal.log("ingest", "already_present",
                                      source=item["source_relpath"],
                                      target=item["target_relpath"], result="ok",
                                      sha_before=source_sha, sha_after=digest,
                                      detail="落位前发现目标已存在且哈希一致")
                    entry["journal_seq"].append(log["seq"])
                    counts["already_present"] += 1
                    counts["verified"] += 1
                    ingested.append(entry)
                    continue
                raise _IngestError("target_collision",
                                   "目标已存在且内容不同，拒绝覆盖")

            try:
                os.link(temp, target)
            except FileExistsError:
                raise _IngestError("target_collision", "目标在落位瞬间被创建，拒绝覆盖")
            except OSError as exc:
                raise _IngestError("copy_failed", "无法独占落位，保留源件：" + str(exc))
            else:
                os.unlink(temp)
            _fsync_dir(parent)
            final_sha, final_bytes = sha256_file(target)
            if final_sha != source_sha:
                quarantine = os.path.join(os.path.dirname(library_root),
                                           "_quarantine", os.path.basename(target))
                ensure_dir(os.path.dirname(quarantine))
                os.replace(target, quarantine)
                raise _IngestError("target_verify_failed",
                                   "落库后哈希复核失败，已隔离到 %s" % quarantine)
            entry.update({"target_sha256": final_sha, "target_bytes": final_bytes,
                          "hash_verified_final": True})
            mode_ok, mode_error = _apply_mode(target, file_mode, permissions)
            if not mode_ok:
                counts["permission_warnings"] += 1
            if preserve_mtime:
                try:
                    os.utime(target, (record.get("mtime") or 0, record.get("mtime") or 0))
                except OSError:
                    pass
            log = journal.log("ingest", "copied", source=item["source_relpath"],
                              target=item["target_relpath"], result="ok",
                              bytes_=final_bytes, sha_before=source_sha,
                              sha_after=final_sha,
                              detail="落位并复核哈希；目标权限 %s" % file_mode,
                              move=move)
            entry["journal_seq"].append(log["seq"])
            counts["copied"] += 1
            counts["verified"] += 1
            counts["bytes_copied"] += final_bytes
            entry["action"] = "moved" if move else "copied"
            if move:
                try:
                    os.remove(source)
                except OSError as exc:
                    raise _IngestError("copy_failed",
                                       "复制已完成但源文件删除失败：%s" % errno_name(exc))
                log = journal.log("ingest", "source_removed", source=item["source_relpath"],
                                  target=item["target_relpath"], result="ok",
                                  detail="move 模式：源文件已删除")
                entry["journal_seq"].append(log["seq"])
                counts["moved"] += 1
            ingested.append(entry)
        except _IngestError as exc:
            counts["failed"] += 1
            failure = {
                "source_relpath": item["source_relpath"],
                "target_relpath": item["target_relpath"],
                "kind": exc.kind,
                "reason": exc.message,
                "detail": exc.message,
                "bytes": item["source_bytes"],
                "sha256": source_sha,
                "depth": record.get("depth"),
                "stage": "ingest",
            }
            failures.append(failure)
            journal.log("ingest", exc.kind, source=item["source_relpath"],
                        target=item["target_relpath"], result="failed",
                        detail=exc.message, sha_before=source_sha)
            _cleanup_temp(temp)
        except OSError as exc:
            counts["failed"] += 1
            failures.append({
                "source_relpath": item["source_relpath"],
                "target_relpath": item["target_relpath"],
                "kind": "copy_failed",
                "reason": "复制失败：%s" % errno_name(exc),
                "detail": str(exc), "bytes": item["source_bytes"],
                "sha256": source_sha, "depth": record.get("depth"),
                "stage": "ingest",
            })
            journal.log("ingest", "copy_failed", source=item["source_relpath"],
                        target=item["target_relpath"], result="failed",
                        detail=str(exc), sha_before=source_sha)
            _cleanup_temp(temp)
    return {"ingested": ingested, "failures": failures, "counts": counts}


class _IngestError(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind
        self.message = message


def _cleanup_temp(temp):
    if not temp:
        return
    try:
        if os.path.lexists(temp):
            os.unlink(temp)
    except OSError:
        pass


def tree_text(ingested, root_name="library"):
    """Render an ASCII tree from ingested target paths (sorted)."""
    paths = sorted(item["target_relpath"] for item in ingested)
    tree = {}
    for path in paths:
        node = tree
        for part in path.split("/"):
            node = node.setdefault(part, {})
    lines = [root_name + "/"]

    def walk(node, prefix):
        entries = sorted(node.items(), key=lambda pair: (not pair[1], pair[0]))
        for index, (name, child) in enumerate(entries):
            last = index == len(entries) - 1
            lines.append(prefix + ("└── " if last else "├── ") + name + ("/" if child else ""))
            if child:
                walk(child, prefix + ("    " if last else "│   "))

    walk(tree, "")
    return "\n".join(lines)
