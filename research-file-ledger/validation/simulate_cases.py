#!/usr/bin/env python3
"""Adversarial validation: build N messy libraries, run the Skill, assert invariants.

Each scenario is generated from a fixed seed, so failures are reproducible.
Every assertion is checked against the files on disk, not only against the
Skill's own claims — the point is to catch a self-consistent but wrong run.

    python3 validation/simulate_cases.py
    python3 validation/simulate_cases.py --cases 20 --keep /tmp/rfl
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import random
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "scripts")
sys.path.insert(0, SCRIPTS)

import run_case
from lib_core import json_read, sha256_file


SCENARIOS = [
    {"name": "clean-small", "seed": 1, "files": 6, "dupes": 0, "versions": 0,
     "anomalies": []},
    {"name": "dupes-and-renames", "seed": 2, "files": 8, "dupes": 3, "versions": 0,
     "anomalies": []},
    {"name": "version-chain", "seed": 3, "files": 5, "dupes": 1, "versions": 3,
     "anomalies": []},
    {"name": "awkward-names", "seed": 4, "files": 6, "dupes": 1, "versions": 0,
     "anomalies": ["chinese", "spaces", "control", "hash-in-name"]},
    {"name": "permissions", "seed": 5, "files": 6, "dupes": 1, "versions": 0,
     "anomalies": ["unreadable-file", "unreadable-dir"]},
    {"name": "size-and-depth", "seed": 6, "files": 5, "dupes": 1, "versions": 0,
     "anomalies": ["oversize", "deep"]},
    {"name": "links", "seed": 7, "files": 4, "dupes": 0, "versions": 0,
     "anomalies": ["symlink", "broken-symlink"]},
    {"name": "archive", "seed": 8, "files": 4, "dupes": 0, "versions": 0,
     "anomalies": ["zip", "zip-slip"]},
    {"name": "everything", "seed": 9, "files": 10, "dupes": 4, "versions": 3,
     "anomalies": ["chinese", "control", "unreadable-file", "oversize", "deep",
                   "symlink", "zip-slip"]},
    {"name": "mostly-clean", "seed": 10, "files": 12, "dupes": 2, "versions": 1,
     "anomalies": ["chinese"]},
    {"name": "empty-input", "seed": 11, "files": 0, "dupes": 0, "versions": 0,
     "anomalies": []},
    {"name": "single-file", "seed": 12, "files": 1, "dupes": 0, "versions": 0,
     "anomalies": []},
]


def write(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if isinstance(data, bytes):
        with open(path, "wb") as handle:
            handle.write(data)
    else:
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(data)


def build_library(root, spec):
    rng = random.Random(spec["seed"])
    inbox = os.path.join(root, "inbox")
    os.makedirs(inbox, exist_ok=True)
    anomalies = set(spec["anomalies"])
    contents = []
    for index in range(spec["files"]):
        body = "".join("row=%d,value=%d\n" % (line, rng.randint(0, 999))
                       for line in range(rng.randint(1, 6)))
        name = "sample_%02d.csv" % index
        write(os.path.join(inbox, "data", name), body)
        contents.append((name, body))
    if spec["files"] >= 3 and "chinese" in anomalies:
        write(os.path.join(inbox, "中文目录", "数据（终版）#1.csv"), "a,b\n1,2\n")
    if spec["files"] >= 3 and "spaces" in anomalies:
        write(os.path.join(inbox, "with space", "file with spaces .txt"), "spaces\n")
    if "control" in anomalies:
        write(os.path.join(inbox, "control", "bad\x02name.txt"), "control\n")
    if "hash-in-name" in anomalies and contents:
        name, body = contents[0]
        write(os.path.join(inbox, "hashed", "abcdef12_" + name), body)

    for index in range(spec["dupes"]):
        if not contents:
            break
        name, body = contents[index % len(contents)]
        write(os.path.join(inbox, "backup", "copy_%02d_%s" % (index, name)), body)

    for index in range(spec["versions"]):
        write(os.path.join(inbox, "report", "报告_v%d.txt" % (index + 1)),
              "版本 %d\n" % (index + 1) + "内容行\n" * (index + 1))
    if spec["versions"] >= 2:
        write(os.path.join(inbox, "report", "旧", "报告_v1.txt"),
              "旧目录副本：版本 1 的另一份拷贝\n")

    if "unreadable-file" in anomalies and os.geteuid() != 0:
        path = os.path.join(inbox, "权限", "secret.csv")
        write(path, "a,b\n1,2\n")
        os.chmod(path, 0o000)
    if "unreadable-dir" in anomalies and os.geteuid() != 0:
        folder = os.path.join(inbox, "锁定目录")
        write(os.path.join(folder, "note.txt"), "hidden\n")
        os.chmod(folder, 0o000)
    if "oversize" in anomalies:
        write(os.path.join(inbox, "big", "raw.bin"), b"x" * (700 * 1024))
    if "deep" in anomalies:
        deep = inbox
        for index in range(9):
            deep = os.path.join(deep, "level%d" % index)
        write(os.path.join(deep, "deep-note.txt"), "deep\n")
    os.makedirs(os.path.join(inbox, "links"), exist_ok=True)
    if "symlink" in anomalies and contents:
        try:
            os.symlink(os.path.join("..", "data", contents[0][0]),
                       os.path.join(inbox, "links", "data-link.csv"))
        except OSError:
            pass
    if "broken-symlink" in anomalies:
        try:
            os.symlink(os.path.join("..", "missing.csv"),
                       os.path.join(inbox, "links", "broken.csv"))
        except OSError:
            pass

    if "zip-slip" in anomalies:
        sys.path.insert(0, os.path.join(HERE, "..", "examples"))
        from make_demo_case import zip_bytes
        write(os.path.join(inbox, "archive", "bundle.zip"), zip_bytes([
            ("inside.csv", "a,b\n1,2\n"),
            ("docs/readme.md", "# inside\n"),
            ("../escape.txt", "rejected\n"),
            ("/abs/escape.txt", "rejected\n"),
        ]))

    if contents:
        write(os.path.join(inbox, "data", "metadata.csv"),
              "文件名,项目编号,年份,仪器型号,数据类型,作者\n"
              + "".join("%s,P%d,2023,UV-2600,光谱,张三\n" % (name, spec["seed"])
                        for name, _body in contents[:3]))
    return inbox


def build_case(root, spec):
    inbox = build_library(root, spec)
    policy = {
        "policy_name": "validation-%s" % spec["name"],
        "limits": {"max_file_bytes": 512 * 1024, "max_depth": 6,
                   "hash_oversize_max_bytes": 4 * 1024 * 1024},
        "archives": {"expand": True, "expand_max_files": 50,
                     "expand_max_bytes": 4 * 1024 * 1024},
        "naming": {"max_component_bytes": 100},
    }
    policy_path = os.path.join(root, "policy.json")
    write(policy_path, json.dumps(policy, ensure_ascii=False, indent=2))
    case = {"case_id": "sim-%s" % spec["name"], "input_root": "inbox",
            "policy_path": "policy.json",
            "output_contract": {"case_id": "string", "status": "string",
                                "directory_tree": "string",
                                "migration_table": "array",
                                "metadata_table": "array",
                                "unprocessed": "array"}}
    case_path = os.path.join(root, "case.json")
    write(case_path, json.dumps(case, ensure_ascii=False, indent=2))
    return case_path


def run_quiet(argv):
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        return run_case.main(argv)


def check_scenario(root, spec):
    failures = []
    case_path = os.path.join(root, "case.json")
    out = os.path.join(root, "out")
    work = os.path.join(root, "work")
    code = run_quiet(["--case", case_path, "--out", out, "--work", work])
    if code != 0:
        failures.append("pipeline exit code %d" % code)
        return failures, {"name": spec["name"], "status": "exit-%d" % code}

    result = json_read(os.path.join(out, "result.json"))
    status = result.get("status")
    summary = result.get("summary") or {}
    if status not in ("complete", "partial", "empty"):
        failures.append("unexpected status %r (%s)" % (status, result.get("status_reason")))
    if status == "complete" and (summary.get("blocking_unprocessed") or 0) > 0:
        failures.append("complete status with blocking unprocessed items")

    # 1. every target matches its source hash and exists on disk
    ingested = result.get("migration_table") or []
    for row in ingested:
        target = os.path.join(out, "library", *str(row["target_relpath"]).split("/"))
        if not os.path.isfile(target):
            failures.append("missing target %s" % row["target_relpath"])
            continue
        digest, _size = sha256_file(target)
        if digest != row["source_sha256"]:
            failures.append("hash mismatch on %s" % row["target_relpath"])
        if not row.get("hash_verified_final"):
            failures.append("final verification flag missing on %s" % row["target_relpath"])

    # 2. never two contents under one target path
    by_target = {}
    for row in ingested:
        by_target.setdefault(row["target_relpath"], set()).add(row["source_sha256"])
    for target, hashes in by_target.items():
        if len(hashes) > 1:
            failures.append("target overwritten by %d contents: %s" % (len(hashes), target))

    # 3. duplicate groups really are identical content
    for group in result.get("duplicates") or []:
        members = [group["canonical"]] + list(group.get("copies") or [])
        hashes = {member.get("sha256") for member in members if member.get("sha256")}
        canonical = group["canonical"].get("relpath")
        canonical_hash = next((row["source_sha256"] for row in ingested
                               if row["source_relpath"] == canonical), None)
        for member in members:
            row = next((item for item in ingested
                        if item["source_relpath"] == member.get("relpath")), None)
            if row and canonical_hash and row["source_sha256"] != canonical_hash:
                failures.append("duplicate group %s mixes different content" % group["id"])
                break
        if len(hashes) > 1:
            failures.append("duplicate group %s has mismatched member hashes" % group["id"])

    # 4. version relations are between different contents
    for chain in result.get("versions") or []:
        for relation in chain.get("relations") or []:
            if relation.get("sha_before") == relation.get("sha_after"):
                failures.append("version relation with equal hashes in %s" % chain["id"])

    # 5. unprocessed covers the anomalies the scan counted
    unprocessed = result.get("unprocessed") or []
    for row in unprocessed:
        if not row.get("reason") or not row.get("suggestion"):
            failures.append("unprocessed row without reason/suggestion: %s" % row.get("path"))
    inputs = result.get("inputs") or {}
    expected_min = (inputs.get("oversize") or 0) + (inputs.get("unreadable_files") or 0) \
        + (inputs.get("unreadable_dirs") or 0) + (inputs.get("symlinks") or 0)
    if expected_min and len(unprocessed) < expected_min:
        failures.append("unprocessed rows %d < counted anomalies %d"
                        % (len(unprocessed), expected_min))

    # 6. metadata provenance
    for row in result.get("metadata") or []:
        if row.get("status") in ("filled", "conflict"):
            if not row.get("source") or not row.get("locator"):
                failures.append("metadata row without provenance: %s/%s"
                                % (row.get("file"), row.get("field")))
        if row.get("status") == "missing" and "留空" not in str(row.get("note")):
            failures.append("missing metadata row without explanation: %s/%s"
                            % (row.get("file"), row.get("field")))

    # 7. archive covers exactly the ingested files and verifies
    archive = result.get("archive") or {}
    if ingested:
        if not archive.get("verified"):
            failures.append("archive not verified")
        if archive.get("entries") != len(ingested):
            failures.append("archive entries %r != ingested %d"
                            % (archive.get("entries"), len(ingested)))

    # 8. self audit passes
    if not (result.get("audit") or {}).get("ok"):
        failures.append("self audit failed: %s"
                        % (result.get("audit") or {}).get("blocking"))

    # 9. deterministic re-run
    out2 = os.path.join(root, "out2")
    work2 = os.path.join(root, "work2")
    run_quiet(["--case", case_path, "--out", out2, "--work", work2])
    second = json_read(os.path.join(out2, "result.json"))
    if result.get("fingerprint") != second.get("fingerprint"):
        failures.append("fingerprint changed between runs")
    if (result.get("archive") or {}).get("sha256") != (second.get("archive") or {}).get("sha256"):
        failures.append("archive hash changed between runs")

    # 10. verify-delivery must pass on the finished delivery
    verify = run_quiet(["--verify-delivery", "--out", out, "--work", work])
    if verify != 0:
        failures.append("verify-delivery returned %d" % verify)

    metrics = {
        "name": spec["name"], "status": status,
        "files": summary.get("input_files"), "ingested": summary.get("ingested"),
        "dupes": summary.get("duplicate_groups"),
        "chains": summary.get("version_chains"),
        "unprocessed": summary.get("unprocessed"),
        "metadata": summary.get("metadata_filled"),
    }
    return failures, metrics


def cleanup(root):
    for folder, dirnames, filenames in os.walk(root, topdown=True):
        for name in dirnames + filenames:
            path = os.path.join(folder, name)
            try:
                os.chmod(path, 0o755 if name in dirnames else 0o644)
            except OSError:
                pass
    shutil.rmtree(root, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description="对抗性用例验证")
    parser.add_argument("--cases", type=int, default=len(SCENARIOS))
    parser.add_argument("--keep", default=None, help="保留生成目录到指定路径")
    args = parser.parse_args()
    failures = 0
    rows = []
    base = args.keep or tempfile.mkdtemp(prefix="rfl-sim-")
    os.makedirs(base, exist_ok=True)
    try:
        for index, spec in enumerate(SCENARIOS[:args.cases], start=1):
            root = os.path.join(base, "case-%02d-%s" % (index, spec["name"]))
            os.makedirs(root, exist_ok=True)
            build_case(root, spec)
            problems, metrics = check_scenario(root, spec)
            rows.append(metrics)
            mark = "ok" if not problems else "FAIL"
            print("[%2d/%2d] %-16s %-8s files=%-3s ingested=%-3s dupes=%-2s "
                  "chains=%-2s unprocessed=%-2s %s"
                  % (index, len(SCENARIOS[:args.cases]), spec["name"],
                     metrics.get("status"), metrics.get("files"),
                     metrics.get("ingested"), metrics.get("dupes"),
                     metrics.get("chains"), metrics.get("unprocessed"), mark))
            for problem in problems:
                print("        - %s" % problem)
            failures += len(problems)
    finally:
        if not args.keep:
            cleanup(base)
    print("\n%d scenarios, %d invariant failures" % (len(rows), failures))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
