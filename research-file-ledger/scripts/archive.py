#!/usr/bin/env python3
"""Archive handling: safe listing/expansion, deterministic packing, verification.

Two separate jobs:

1. **Unpacking input archives** (optional, policy ``archives.expand``): archive
   members are read one at a time and written to a staging area; absolute
   paths, ``..`` traversal, links, devices and oversized members are rejected
   and reported — never extracted.
2. **Building the delivery archive**: a ``tar.gz`` whose gzip header carries a
   zero mtime and whose members are sorted with fixed metadata, so the same
   library always produces the same archive hash.  After writing, the archive
   is re-opened and every member is re-hashed against the manifest.
"""

from __future__ import annotations

import gzip
import hashlib
import tempfile
import stat
import os
import tarfile
import zipfile

from lib_core import ensure_dir, errno_name, sanitize_relative, sha256_file, within


def _bad_member(name):
    text = str(name).replace("\\", "/")
    if text.startswith(("/", "~")) or (text[1:2] == ":" and text[:1].isalpha()):
        return "absolute_path"
    if any(part == ".." for part in text.split("/")):
        return "path_traversal"
    if len(text.encode("utf-8", "replace")) > 512:
        return "member_name_too_long"
    return None


def inspect_archive(path, policy):
    """List members without extracting anything."""
    limits = policy.get("limits") or {}
    max_members = int(limits.get("max_archive_members") or 10000)
    max_bytes = int(limits.get("max_archive_uncompressed") or 2 * 1024 ** 3)
    result = {"format": None, "member_count": 0, "file_members": 0,
              "uncompressed_bytes": 0, "members": [], "rejected": [],
              "error": None, "encrypted": False}
    suffix = os.path.basename(path).lower()
    try:
        if suffix.endswith(".zip") or suffix.endswith(".docx") or suffix.endswith(".xlsx"):
            with zipfile.ZipFile(path) as archive:
                infos = archive.infolist()
                result["format"] = "zip"
                result["member_count"] = len(infos)
                for info in infos:
                    if info.is_dir():
                        continue
                    reason = _bad_member(info.filename)
                    if stat.S_ISLNK(info.external_attr >> 16):
                        reason = "link_member"
                    if info.flag_bits & 0x1:
                        reason = "encrypted"
                    result["uncompressed_bytes"] += info.file_size
                    result["file_members"] += 1
                    row = {"name": info.filename, "bytes": info.file_size,
                           "compressed_bytes": info.compress_size,
                           "kind": "file"}
                    if reason:
                        result["rejected"].append({"name": info.filename, "reason": reason})
                    else:
                        result["members"].append(row)
                    if len(result["members"]) > max_members:
                        result["error"] = "too_many_members"
                        break
        elif tarfile.is_tarfile(path):
            with tarfile.open(path, "r:*") as archive:
                result["format"] = "tar"
                members = archive.getmembers()
                result["member_count"] = len(members)
                for member in members:
                    if member.isdir():
                        continue
                    result["file_members"] += 1
                    result["uncompressed_bytes"] += max(member.size, 0)
                    reason = _bad_member(member.name)
                    if member.issym() or member.islnk():
                        reason = "link_member"
                    elif not member.isreg():
                        reason = "non_regular_member"
                    if reason:
                        result["rejected"].append({"name": member.name, "reason": reason})
                    else:
                        result["members"].append({"name": member.name,
                                                  "bytes": member.size,
                                                  "kind": "file"})
                    if len(result["members"]) > max_members:
                        result["error"] = "too_many_members"
                        break
        elif suffix.endswith(".gz"):
            result["format"] = "gzip"
            result["member_count"] = 1
            result["file_members"] = 1
            result["members"] = [{"name": os.path.basename(path)[:-3],
                                  "bytes": None, "kind": "file"}]
        else:
            result["error"] = "unsupported_archive_format"
    except (OSError, zipfile.BadZipFile, tarfile.TarError) as exc:
        result["error"] = errno_name(exc)
        result["detail"] = str(exc)
    if result["uncompressed_bytes"] > max_bytes:
        result["error"] = result["error"] or "archive_too_large"
    return result


def expand_archive(path, dest_root, policy, archive_sha, events=None, label=None):
    """Safely extract regular members; return the extracted absolute paths."""
    cfg = policy.get("archives") or {}
    max_files = int(cfg.get("expand_max_files") or 2000)
    max_bytes = int(cfg.get("expand_max_bytes") or 512 * 1024 ** 2)
    max_depth = int(cfg.get("expand_max_depth") or 6)
    prefix = (archive_sha or "unknown")[:8]
    display = label or os.path.basename(path)
    target_root = os.path.join(dest_root, prefix)
    extracted = []
    written = 0
    total = 0

    def emit(kind, name, reason, detail=None):
        if events is not None:
            events.append({"path": "%s!/%s" % (display, name),
                           "kind": kind, "reason": reason, "detail": detail,
                           "stage": "archive_expand"})

    def save(reader, destination, name):
        nonlocal total, written
        if not within(destination, target_root):
            emit("archive_member_rejected", name, "escape_detected")
            return
        if destination in extracted:
            emit("archive_member_rejected", name, "duplicate_destination")
            return
        folder = os.path.dirname(destination)
        ensure_dir(folder)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as writer:
                temporary = writer.name
                while True:
                    block = reader.read(min(1 << 20, max_bytes - total + 1))
                    if not block:
                        break
                    if len(block) > max_bytes - total:
                        emit("archive_too_large", name, "解压后超出限额")
                        return
                    total += len(block)
                    writer.write(block)
            os.replace(temporary, destination)
            temporary = None
            extracted.append(destination)
            written += 1
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)

    if zipfile.is_zipfile(path):
        try:
            archive = zipfile.ZipFile(path)
        except (OSError, zipfile.BadZipFile) as exc:
            emit("archive_unreadable", "", "压缩包无法打开：%s" % errno_name(exc))
            return extracted
        with archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                reason = _bad_member(info.filename)
                if stat.S_ISLNK(info.external_attr >> 16):
                    reason = "link_member"
                if info.flag_bits & 0x1:
                    reason = "encrypted"
                if reason:
                    emit("archive_member_rejected", info.filename, reason)
                    continue
                if written >= max_files or total + info.file_size > max_bytes:
                    emit("archive_too_large", info.filename,
                         "超出展开限额（文件数 %d / 字节 %d）" % (max_files, max_bytes))
                    break
                if len(info.filename.split("/")) > max_depth:
                    emit("archive_member_rejected", info.filename, "member_too_deep")
                    continue
                rel, _changed = sanitize_relative(info.filename)
                destination = os.path.join(target_root, *rel.split("/"))
                if not within(destination, target_root):
                    emit("archive_member_rejected", info.filename, "escape_detected")
                    continue
                try:
                    with archive.open(info) as reader:
                        save(reader, destination, info.filename)
                except (OSError, RuntimeError, EOFError, zipfile.BadZipFile) as exc:
                    emit("archive_unreadable", info.filename, "成员读取失败：" + str(exc))
        return extracted

    if tarfile.is_tarfile(path):
        try:
            archive = tarfile.open(path, "r:*")
        except (OSError, EOFError, tarfile.TarError) as exc:
            emit("archive_unreadable", "", "压缩包无法打开：%s" % errno_name(exc))
            return extracted
        with archive:
            for member in archive.getmembers():
                if member.isdir():
                    continue
                reason = _bad_member(member.name)
                if member.issym() or member.islnk():
                    reason = "link_member"
                elif not member.isreg():
                    reason = "non_regular_member"
                if reason:
                    emit("archive_member_rejected", member.name, reason)
                    continue
                if written >= max_files or total + member.size > max_bytes:
                    emit("archive_too_large", member.name,
                         "超出展开限额（文件数 %d / 字节 %d）" % (max_files, max_bytes))
                    break
                if len(member.name.split("/")) > max_depth:
                    emit("archive_member_rejected", member.name, "member_too_deep")
                    continue
                rel, _changed = sanitize_relative(member.name)
                destination = os.path.join(target_root, *rel.split("/"))
                if not within(destination, target_root):
                    emit("archive_member_rejected", member.name, "escape_detected")
                    continue
                try:
                    with archive.extractfile(member) as handle:
                        save(handle, destination, member.name)
                except (OSError, EOFError, tarfile.TarError) as exc:
                    emit("archive_unreadable", member.name, "成员读取失败：" + str(exc))
        return extracted

    if os.path.basename(path).lower().endswith(".gz"):
        rel, _changed = sanitize_relative(os.path.basename(path)[:-3] or "payload")
        destination = os.path.join(target_root, rel)
        try:
            with gzip.open(path, "rb") as reader:
                save(reader, destination, rel)
        except (OSError, EOFError) as exc:
            emit("archive_unreadable", rel, "gzip 解压失败：" + str(exc))
    else:
        emit("archive_unreadable", "", "不支持的压缩格式")
    return extracted


# ---------------------------------------------------------------------------
# Deterministic archive build


def _manifest_of(library_root):
    rows = []
    for folder, _dirs, files in os.walk(library_root):
        for name in files:
            absolute = os.path.join(folder, name)
            rel = os.path.relpath(absolute, library_root).replace(os.sep, "/")
            rows.append((rel, absolute))
    rows.sort(key=lambda item: item[0])
    return rows


def build_archive(library_root, out_dir, manifest_rows, policy):
    """Write a deterministic tar.gz and return its metadata."""
    cfg = policy.get("archive") or {}
    compresslevel = int(cfg.get("compresslevel") or 9)
    name_pattern = cfg.get("name_pattern") or "library-snapshot-{fingerprint8}.tar.gz"
    ensure_dir(out_dir)
    temp_path = os.path.join(out_dir, ".archive-building.tar.gz")
    entries = 0
    with open(temp_path, "wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw,
                           compresslevel=compresslevel, mtime=0) as gz:
            with tarfile.open(fileobj=gz, mode="w",
                              format=tarfile.GNU_FORMAT) as archive:
                for rel, absolute in _manifest_of(library_root):
                    try:
                        stat_result = os.stat(absolute)
                        info = tarfile.TarInfo(name=rel)
                        info.size = stat_result.st_size
                        info.mtime = 0
                        info.mode = 0o444
                        info.uid = 0
                        info.gid = 0
                        info.uname = ""
                        info.gname = ""
                        with open(absolute, "rb") as handle:
                            archive.addfile(info, handle)
                        entries += 1
                    except OSError:
                        continue
    digest, size = sha256_file(temp_path)
    final_name = name_pattern.format(fingerprint8=digest[:8])
    final_path = os.path.join(out_dir, final_name)
    os.replace(temp_path, final_path)
    return {"path": final_path, "sha256": digest, "bytes": size,
            "entries": entries, "name": final_name}


def verify_archive(archive_path, manifest_rows):
    """Re-open the archive and compare every member hash with the manifest."""
    expected = {row["path"]: row["sha256"] for row in manifest_rows}
    seen = set()
    mismatches = []
    if len(expected) != len(manifest_rows):
        mismatches.append({"issue":"duplicate_manifest_entry"})
    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            for member in archive:
                if not member.isreg() or member.name in seen:
                    mismatches.append({"path":member.name, "issue":"non_regular_or_duplicate"})
                    continue
                handle = archive.extractfile(member)
                if handle is None:
                    mismatches.append({"path": member.name, "issue": "unreadable"})
                    continue
                digest = hashlib.sha256()
                while True:
                    block = handle.read(1 << 20)
                    if not block:
                        break
                    digest.update(block)
                seen.add(member.name)
                value = digest.hexdigest()
                if member.name not in expected:
                    mismatches.append({"path": member.name, "issue": "unexpected_member",
                                       "sha256": value})
                elif expected[member.name] != value:
                    mismatches.append({"path": member.name, "issue": "hash_mismatch",
                                       "expected": expected[member.name], "actual": value})
    except (OSError, EOFError, tarfile.TarError) as exc:
        return {"ok": False, "checked": len(seen), "mismatches": mismatches,
                "error": errno_name(exc), "detail": str(exc)}
    missing = sorted(set(expected) - seen)
    extra = sorted(seen - set(expected))
    return {"ok": not mismatches and not missing and not extra,
            "checked": len(seen),
            "mismatches": mismatches[:50],
            "missing": missing[:50],
            "unexpected": extra[:50],
            "error": None}
