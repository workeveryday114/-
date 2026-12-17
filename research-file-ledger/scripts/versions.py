#!/usr/bin/env python3
"""Duplicate groups and version chains, decided by content hash.

Two different questions, two different rules:

* **duplicate** — same bytes (SHA-256 equal).  Filename never decides this.
  One copy becomes the canonical one, the rest are listed with their locators.
* **version** — different bytes, but there is evidence that one document
  replaced another: an explicit version token (``v2``, ``修订``, ``最终``,
  ``副本``) or a shared strong identifier (DOI).  The chain records who
  supersedes whom and a byte/line level diff.  Same name + different content
  *without* that evidence is reported as a name collision, not as a version.
"""

from __future__ import annotations

import difflib
import os
import re
import unicodedata
import zipfile
from xml.etree import ElementTree as ET

from lib_core import deep_get

TEXT_EXTENSIONS = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".jsonl", ".xml", ".yaml", ".yml",
    ".py", ".r", ".m", ".sh", ".tex", ".log", ".ini", ".cfg", ".html", ".srt",
}
FORMAT_FAMILY = {
    ".docx": ".doc", ".doc": ".doc", ".odt": ".doc", ".rtf": ".doc",
    ".xlsx": ".xls", ".xls": ".xls", ".ods": ".xls",
    ".pptx": ".ppt", ".ppt": ".ppt", ".odp": ".ppt",
    ".jpg": ".jpg", ".jpeg": ".jpg",
    ".tif": ".tif", ".tiff": ".tif",
    ".htm": ".html", ".html": ".html",
}
COPY_MARKERS = re.compile(
    r"(?i)(?:[\s_\-（(]*(?:副本|拷贝|复制|copy|backup)\s*\d*[\s_\-）)]*)")


def format_family(ext):
    return FORMAT_FAMILY.get((ext or "").lower(), (ext or "").lower())


def version_token(name, policy):
    """Return (number or None, token text or None) using declared patterns."""
    stem = os.path.splitext(name)[0]
    for pattern in deep_get(policy, "versions.token_patterns") or []:
        try:
            match = re.search(pattern, stem)
        except re.error:
            continue
        if not match:
            continue
        number = None
        if match.groups():
            for group in match.groups():
                if group and str(group).isdigit():
                    number = int(group)
                    break
        return number, match.group(0).strip()
    return None, None


def base_identity(relpath, policy):
    """Normalised stem used only to *candidate* a chain, never to merge by itself."""
    stem = os.path.splitext(os.path.basename(relpath))[0]
    text = stem
    for pattern in deep_get(policy, "versions.token_patterns") or []:
        try:
            text = re.sub(pattern, " ", text)
        except re.error:
            continue
    text = COPY_MARKERS.sub(" ", text)
    text = re.sub(r"[（(]\s*\d+\s*[)）]\s*$", "", text)
    text = re.sub(r"[\s_\-]+", " ", text).strip()
    return unicodedata.normalize("NFC", text).casefold()


def _read_bytes(path, limit=None):
    try:
        with open(path, "rb") as handle:
            return handle.read() if limit is None else handle.read(limit)
    except OSError:
        return None


def office_text(path, ext):
    """Plain text from docx/pptx so version diffs are semantic, not byte soup."""
    if (ext or "").lower() not in (".docx", ".pptx"):
        return None
    try:
        with zipfile.ZipFile(path) as archive:
            if ext.lower() == ".docx":
                names = ["word/document.xml"]
            else:
                names = sorted(name for name in archive.namelist()
                               if name.startswith("ppt/slides/slide")
                               and name.endswith(".xml"))
            chunks = []
            for name in names:
                try:
                    root = ET.fromstring(archive.read(name))
                except (KeyError, ET.ParseError):
                    continue
                text = "".join(node.text or "" for node in root.iter()
                               if node.tag.endswith("}t"))
                if text:
                    chunks.append(text)
            return "\n".join(chunks) if chunks else None
    except (OSError, zipfile.BadZipFile):
        return None


def _is_text(ext, blob):
    if (ext or "").lower() not in TEXT_EXTENSIONS:
        return False
    return b"\x00" not in blob[:4096]


def diff_pair(path_a, path_b, ext, policy):
    """Byte-level diff, plus a line diff for text files."""
    cap = int(deep_get(policy, "versions.diff_text_max_bytes") or 4 * 1024 ** 2)
    result = {
        "bytes_from": None, "bytes_to": None, "bytes_delta": None,
        "first_diff_offset": None, "changed_bytes": None,
        "changed_ratio": None, "text": None, "note": None,
    }
    try:
        size_a = os.path.getsize(path_a)
        size_b = os.path.getsize(path_b)
    except OSError:
        result["note"] = "无法读取文件大小"
        return result
    result["bytes_from"] = size_a
    result["bytes_to"] = size_b
    result["bytes_delta"] = size_b - size_a
    first = None
    changed = 0
    with open(path_a, "rb") as handle_a, open(path_b, "rb") as handle_b:
        offset = 0
        while True:
            block_a = handle_a.read(1 << 20)
            block_b = handle_b.read(1 << 20)
            if not block_a and not block_b:
                break
            if block_a != block_b:
                limit = min(len(block_a), len(block_b))
                for index in range(limit):
                    if block_a[index] != block_b[index]:
                        changed += 1
                        if first is None:
                            first = offset + index
                changed += abs(len(block_a) - len(block_b))
                if first is None:
                    first = offset + limit
            offset += max(len(block_a), len(block_b))
    result["first_diff_offset"] = first
    result["changed_bytes"] = changed
    result["changed_ratio"] = round(changed / max(size_a, size_b, 1), 6)
    if size_a <= cap and size_b <= cap:
        text_a = office_text(path_a, ext)
        text_b = office_text(path_b, ext)
        source = "office_xml_text" if text_a is not None or text_b is not None else None
        if text_a is None and text_b is None:
            blob_a = _read_bytes(path_a)
            blob_b = _read_bytes(path_b)
            if blob_a is not None and blob_b is not None and _is_text(ext, blob_a) \
                    and _is_text(ext, blob_b):
                text_a = _decode(blob_a)
                text_b = _decode(blob_b)
                source = "plain_text"
        if text_a is not None or text_b is not None:
            lines_a = (text_a or "").splitlines()
            lines_b = (text_b or "").splitlines()
            matcher = difflib.SequenceMatcher(None, lines_a, lines_b)
            changed_lines = 0
            for tag, i1, i2, j1, j2 in matcher.get_opcodes():
                if tag == "equal":
                    continue
                changed_lines += max(i2 - i1, j2 - j1)
            result["text"] = {
                "source": source,
                "lines_from": len(lines_a), "lines_to": len(lines_b),
                "changed_lines": changed_lines,
                "similarity": round(matcher.ratio(), 4),
            }
        else:
            result["note"] = "非文本格式（无文本层），仅给出字节级差异"
    else:
        result["note"] = "文件超过逐行比较上限，仅给出字节级差异"
    return result


def _decode(blob):
    for encoding in ("utf-8", "gb18030", "latin-1"):
        try:
            return blob.decode(encoding)
        except UnicodeDecodeError:
            continue
    return blob.decode("utf-8", "replace")


def canonical_key(record):
    base = os.path.basename(record["relpath"])
    directories = record["relpath"].split("/")[:-1]
    looks_like_copy = bool(COPY_MARKERS.search(base)) or any(
        part.lower() in ("备份", "backup", "副本", "旧", "old", "copy")
        for part in directories)
    return (looks_like_copy, record["relpath"].count("/"),
            record.get("mtime") or 0, record["relpath"])


def analyse(records, ingested, metadata_by_file, policy):
    accepted = [item for item in records
                if item.get("kind") == "file" and item.get("accepted")
                and item.get("sha256")]
    target_by_source = {item["source_relpath"]: item["target_relpath"]
                        for item in ingested}
    canonical_rule = deep_get(policy, "dedup.canonical") or "shortest_then_oldest"

    # -- duplicates -------------------------------------------------------
    groups = {}
    for record in accepted:
        groups.setdefault(record["sha256"], []).append(record)
    duplicates = []
    duplicate_paths = set()
    for index, (digest, members) in enumerate(
            sorted(groups.items(), key=lambda pair: pair[1][0]["relpath"]), start=1):
        if len(members) < 2:
            continue
        members.sort(key=canonical_key)
        canonical = members[0]
        copies = members[1:]
        duplicate_paths.update(item["relpath"] for item in copies)
        duplicates.append({
            "id": "D%04d" % index,
            "sha256": digest,
            "bytes": canonical.get("bytes"),
            "count": len(members),
            "canonical": {
                "relpath": canonical["relpath"],
                "target_relpath": target_by_source.get(canonical["relpath"]),
                "depth": canonical["depth"],
            },
            "copies": [{
                "relpath": item["relpath"],
                "target_relpath": target_by_source.get(item["relpath"]),
                "depth": item["depth"],
                "bytes": item.get("bytes"),
                "mtime_iso": item.get("mtime_iso"),
            } for item in copies],
            "rule": canonical_rule,
            "basis": "sha256_equal",
            "confidence": 1.0,
            "note": "内容哈希相同，保留主副本；文件名/目录不同不影响判定",
        })

    # -- version chains ---------------------------------------------------
    candidates = {}
    for record in accepted:
        fields = metadata_by_file.get(record["relpath"]) or {}
        doi_field = fields.get("doi") or {}
        if doi_field.get("status") == "conflict":
            continue
        doi = doi_field.get("value")
        if doi:
            key = ("doi", str(doi).lower())
        else:
            key = ("stem", base_identity(record["relpath"], policy),
                   format_family(record.get("ext")))
        candidates.setdefault(key, []).append(record)

    versions = []
    chained = set()
    name_collisions = []

    def partition(members):
        """Split only on conflicting known projects, or on folders when no
        project is known.  A missing project must not break a chain whose
        explicit numeric tokens and stem already agree (1.0.1 behaviour)."""
        projects = {}
        for item in members:
            field = (metadata_by_file.get(item["relpath"]) or {}).get("project_id") or {}
            if field.get("status") == "conflict":
                continue
            value = field.get("value")
            projects[item["relpath"]] = str(value) if value else None
        members = [item for item in members if item["relpath"] in projects]
        known = {value for value in projects.values() if value}
        if len(known) > 1:
            buckets = {}
            for item in members:
                buckets.setdefault(projects[item["relpath"]] or "__unknown__", []).append(item)
            return list(buckets.values())
        tops = {item["relpath"].split("/")[0] if "/" in item["relpath"] else ""
                for item in members}
        if not known and len(tops) > 1:
            buckets = {}
            for item in members:
                buckets.setdefault(item["relpath"].split("/")[0]
                                   if "/" in item["relpath"] else "", []).append(item)
            return list(buckets.values())
        return [members]

    for key, all_members in sorted(candidates.items(), key=lambda pair: str(pair[0])):
        for members in partition(all_members):
            distinct = {item["sha256"] for item in members}
            if len(members) < 2 or len(distinct) < 2:
                continue
            by_hash = {}
            for item in members:
                by_hash.setdefault(item["sha256"], []).append(item)
            representatives = [sorted(group, key=canonical_key)[0]
                               for group in by_hash.values()]
            tokens = [version_token(os.path.basename(item["relpath"]), policy)
                      for item in representatives]
            has_token = any(number is not None or text for number, text in tokens)
            if key[0] != "doi" and not has_token:
                continue
            if len(representatives) < 2:
                continue

            def order(item):
                token = version_token(os.path.basename(item["relpath"]), policy)[0]
                return (token if token is not None else 0,
                        item.get("mtime") or 0, item["sha256"], item["relpath"])

            # A label such as "final", DOI or mtime alone cannot order revisions.
            numbers = [number for number, _ in tokens if number is not None]
            ordered = sorted((r for r in representatives if order(r)[0] in numbers
                              and version_token(os.path.basename(r["relpath"]), policy)[0] is not None),
                             key=order)
            if len(numbers) != len(set(numbers)):
                continue
            relations = []
            for earlier, later in zip(ordered, ordered[1:]):
                if earlier["sha256"] == later["sha256"]:
                    continue
                relations.append({
                    "basis": "inferred_numeric_order", "confirmed": False,
                    "superseded": earlier["relpath"],
                    "superseded_target": target_by_source.get(earlier["relpath"]),
                    "superseded_by": later["relpath"],
                    "superseded_by_target": target_by_source.get(later["relpath"]),
                    "sha_before": earlier["sha256"],
                    "sha_after": later["sha256"],
                    "diff": diff_pair(earlier["abspath"], later["abspath"],
                                      later.get("ext"), policy),
                })
            if not relations:
                continue
            token_numbers = [version_token(os.path.basename(item["relpath"]), policy)[0]
                             for item in ordered]
            basis_kind = "metadata_identity" if key[0] == "doi" else "filename_version_token"
            confidence = 0.9 if key[0] == "doi" else 0.65
            versions.append({
                "id": "V%04d" % (len(versions) + 1),
                "identity": {
                    "kind": basis_kind,
                    "key": "doi:%s" % key[1] if key[0] == "doi" else "stem:%s" % key[1],
                    "value": key[1],
                    "version_tokens": token_numbers,
                    "partition": "project" if len({
                        ((metadata_by_file.get(item["relpath"]) or {})
                         .get("project_id") or {}).get("value") for item in ordered
                        if ((metadata_by_file.get(item["relpath"]) or {})
                            .get("project_id") or {}).get("value")}) > 0 else "directory",
                },
                "members": [{
                    "relpath": item["relpath"],
                    "target_relpath": target_by_source.get(item["relpath"]),
                    "sha256": item["sha256"],
                    "bytes": item.get("bytes"),
                    "mtime_iso": item.get("mtime_iso"),
                    "version_token": version_token(os.path.basename(item["relpath"]), policy)[0],
                } for item in ordered],
                "relations": relations,
                "confidence": confidence,
                "note": "仅按显式数字版本号推断顺序，不证明替代关系。未编号成员不参与排序。",
            })
            chained.update(item["relpath"] for item in ordered)

    # -- name collisions without version evidence -------------------------
    by_name = {}
    for record in accepted:
        by_name.setdefault(os.path.basename(record["relpath"]).casefold(), []).append(record)
    for name, members in sorted(by_name.items()):
        hashes = {item["sha256"] for item in members}
        if len(members) < 2 or len(hashes) < 2:
            continue
        if any(item["relpath"] in chained for item in members):
            continue
        if len(members) > 1 and all(item["relpath"] in duplicate_paths for item in members[1:]):
            continue
        name_collisions.append({
            "basename": members[0]["relpath"].rsplit("/", 1)[-1],
            "members": [{
                "relpath": item["relpath"],
                "sha256": item["sha256"],
                "bytes": item.get("bytes"),
                "target_relpath": target_by_source.get(item["relpath"]),
            } for item in sorted(members, key=lambda value: value["relpath"])],
            "note": "同名但内容不同，且缺版本证据；不判为版本链，需人工确认替代关系",
            "confidence": 0.5,
        })

    stats = {
        "duplicate_groups": len(duplicates),
        "duplicate_copies": sum(item["count"] - 1 for item in duplicates),
        "bytes_reclaimable": sum((item["count"] - 1) * (item["bytes"] or 0)
                                 for item in duplicates),
        "version_chains": len(versions),
        "version_relations": sum(len(item["relations"]) for item in versions),
        "name_collisions": len(name_collisions),
        "chained_files": len(chained),
    }
    return {"duplicates": duplicates, "versions": versions,
            "name_collisions": name_collisions, "stats": stats}
