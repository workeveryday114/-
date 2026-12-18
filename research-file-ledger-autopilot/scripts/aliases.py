#!/usr/bin/env python3
"""Group files that appear to be the same work under different names.

Evidence is explicit: identical content hash, identical DOI, or near-identical
titles (with the same project when metadata provides one).  Title grouping is
labelled as low confidence and never rewrites the version chain.
"""

from __future__ import annotations

import difflib
import re
import unicodedata


def _title(value):
    text = unicodedata.normalize("NFC", str(value or "")).casefold()
    text = re.sub(r"[^\w\u4e00-\u9fff]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _member(record, target_by_source):
    return {
        "relpath": record["relpath"],
        "target_relpath": target_by_source.get(record["relpath"]),
        "sha256": record.get("sha256"),
        "bytes": record.get("bytes"),
    }


def analyse(records, ingested, metadata_by_file):
    accepted = [item for item in records
                if item.get("kind") == "file" and item.get("accepted")
                and item.get("sha256")]
    target_by_source = {item["source_relpath"]: item["target_relpath"]
                        for item in ingested}
    by_sha = {}
    for record in accepted:
        by_sha.setdefault(record["sha256"], []).append(record)

    groups = []
    seen_pairs = set()

    def add(members, basis, confidence, note):
        keys = tuple(sorted(item["relpath"] for item in members))
        if len(keys) < 2 or keys in seen_pairs:
            return
        seen_pairs.add(keys)
        groups.append({
            "id": "A%04d" % (len(groups) + 1),
            "members": [_member(item, target_by_source) for item in members],
            "basis": basis, "confidence": confidence, "note": note,
        })

    for digest, members in sorted(by_sha.items()):
        if len(members) > 1:
            add(members, "same_sha256", 1.0,
                "内容哈希相同；文件名/目录不同不影响同一作品判断")

    by_doi = {}
    for record in accepted:
        value = ((metadata_by_file.get(record["relpath"]) or {})
                 .get("doi") or {}).get("value")
        if value:
            by_doi.setdefault(str(value).casefold(), []).append(record)
    for doi, members in sorted(by_doi.items()):
        if len(members) > 1:
            add(members, "same_doi", 0.9, "DOI 相同：%s" % doi)

    titled = []
    for record in accepted:
        fields = metadata_by_file.get(record["relpath"]) or {}
        title = _title((fields.get("title") or {}).get("value"))
        if len(title) >= 6:
            titled.append((record, title))
    buckets = {}
    for record, title in titled:
        buckets.setdefault(title[:24], []).append((record, title))
    parent = {item[0]["relpath"]: item[0]["relpath"] for item in titled}

    def find(name):
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    def union(left, right):
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    for bucket in buckets.values():
        for index, (left, left_title) in enumerate(bucket):
            for right, right_title in bucket[index + 1:]:
                if left["sha256"] == right["sha256"]:
                    union(left["relpath"], right["relpath"])
                    continue
                left_project = ((metadata_by_file.get(left["relpath"]) or {})
                                .get("project_id") or {}).get("value")
                right_project = ((metadata_by_file.get(right["relpath"]) or {})
                                 .get("project_id") or {}).get("value")
                if left_project and right_project and left_project != right_project:
                    continue
                ratio = difflib.SequenceMatcher(None, left_title, right_title).ratio()
                if ratio >= 0.92:
                    union(left["relpath"], right["relpath"])
    clusters = {}
    for record, title in titled:
        clusters.setdefault(find(record["relpath"]), []).append(record)
    for members in clusters.values():
        if len(members) > 1:
            add(members, "title_similarity", 0.55,
                "标题归一化后高度相似；仅作候选，未改写版本链")
    return {"groups": groups, "total": len(groups)}
