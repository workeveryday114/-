#!/usr/bin/env python3
"""A scripted "no-Skill" baseline, for honest before/after comparison.

This reproduces the steps a hurried manual pass usually takes: walk the tree,
skip dotfiles, copy by filename into one folder per extension, treat equal
``(name, size)`` as duplicates, overwrite same names, and keep no record.  It
is deliberately *not* a straw man with fake bugs — every weakness below is a
normal consequence of that approach.

The comparison numbers are measured afterwards by hashing the input and the
baseline output independently.  The baseline itself never hashes anything.

    python3 validation/baseline_naive.py
    python3 validation/baseline_naive.py --inbox path/to/inbox --out /tmp/naive

This is a reproduction of a typical unassisted approach, *not* a measurement
of the platform's base agent.  The two are different things and the report
says so.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

from lib_core import ensure_dir, ext_of, human_bytes, sha256_file


def naive_ingest(inbox, out_dir):
    """Copy files by name, overwriting; return what happened."""
    report = {
        "method": "walk + copy by filename + overwrite + dedupe by (name, size)",
        "seen": 0,
        "copied": 0,
        "overwritten": 0,
        "skipped_as_duplicate": 0,
        "silent_skips": 0,
        "copy_errors": 0,
        "copy_error_sources": [],
        "unreadable_dirs": 0,
        "copied_files": [],
    }
    seen_keys = set()
    for folder, _dirs, files in os.walk(inbox, onerror=lambda _exc: None):
        for name in sorted(files):
            if name.startswith(".") or name.startswith("~$"):
                report["silent_skips"] += 1
                continue
            source = os.path.join(folder, name)
            try:
                size = os.path.getsize(source)
            except OSError:
                report["copy_errors"] += 1
                continue
            report["seen"] += 1
            key = (name.lower(), size)
            if key in seen_keys:
                report["skipped_as_duplicate"] += 1
                continue
            seen_keys.add(key)
            target_dir = os.path.join(out_dir, ext_of(name).lstrip(".") or "noext")
            ensure_dir(target_dir)
            target = os.path.join(target_dir, name)
            overwritten = os.path.exists(target)
            try:
                shutil.copy2(source, target)
            except OSError:
                report["copy_errors"] += 1
                report["copy_error_sources"].append(
                    os.path.relpath(source, inbox).replace(os.sep, "/"))
                continue
            report["copied"] += 1
            if overwritten:
                report["overwritten"] += 1
            report["copied_files"].append({
                "source": os.path.relpath(source, inbox).replace(os.sep, "/"),
                "target": os.path.relpath(target, out_dir).replace(os.sep, "/"),
                "size": size,
                "overwritten": overwritten,
            })
    return report


JUNK_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}


def is_junk(relpath):
    name = os.path.basename(relpath)
    lower = name.lower()
    return (lower in JUNK_NAMES or name.startswith(".") or name.startswith("~$")
            or "__MACOSX" in relpath.split("/"))


def independent_truth(inbox, out_dir, report):
    """Hash the input and the baseline output to measure what was lost."""
    truth = {
        "input_files": 0,
        "input_readable": 0,
        "input_unreadable": 0,
        "junk_skipped_silently": 0,
        "input_content_hashes": [],
        "baseline_output_hashes": [],
        "content_preserved": 0,
        "content_lost": 0,
        "lost_examples": [],
        "overwritten_with_different_content": 0,
        "name_dedupe_false_positive": 0,
        "name_dedupe_true_positive": 0,
        "size_same_name_pairs": 0,
    }
    input_hashes = {}
    for folder, _dirs, files in os.walk(inbox):
        for name in files:
            path = os.path.join(folder, name)
            if os.path.islink(path):
                continue
            rel = os.path.relpath(path, inbox).replace(os.sep, "/")
            if is_junk(rel):
                truth["junk_skipped_silently"] += 1
                continue
            truth["input_files"] += 1
            try:
                digest, size = sha256_file(path)
            except OSError:
                truth["input_unreadable"] += 1
                continue
            truth["input_readable"] += 1
            input_hashes[rel] = (digest, size)
            truth["input_content_hashes"].append(digest)

    output_hashes = {}
    for folder, _dirs, files in os.walk(out_dir):
        for name in files:
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, out_dir).replace(os.sep, "/")
            try:
                digest, size = sha256_file(path)
            except OSError:
                continue
            output_hashes[rel] = digest
            truth["baseline_output_hashes"].append(digest)

    output_set = set(output_hashes.values())
    for rel, (digest, _size) in sorted(input_hashes.items()):
        if digest in output_set:
            truth["content_preserved"] += 1
        else:
            truth["content_lost"] += 1
            if len(truth["lost_examples"]) < 8:
                truth["lost_examples"].append(rel)

    # name-based dedupe: same (name,size) with different content, or renamed copies
    by_name_size = {}
    for rel, (digest, size) in input_hashes.items():
        key = (os.path.basename(rel).lower(), size)
        by_name_size.setdefault(key, set()).add(digest)
    for _key, hashes in by_name_size.items():
        if len(hashes) > 1:
            truth["name_dedupe_false_positive"] += 1
        elif len(hashes) == 1:
            truth["name_dedupe_true_positive"] += 1

    # overwrite damage: two sources with the same basename but different content
    by_basename = {}
    for rel, (digest, _size) in input_hashes.items():
        by_basename.setdefault(os.path.basename(rel).lower(), set()).add(digest)
    truth["same_name_pairs"] = sum(1 for hashes in by_basename.values() if len(hashes) > 1)
    truth["overwritten_with_different_content"] = truth["same_name_pairs"]
    return truth


def main():
    parser = argparse.ArgumentParser(description="无 Skill 的脚本化基线（对照用）")
    parser.add_argument("--inbox", default=os.path.join(HERE, "..", "examples",
                                                        "demo-case", "inbox"))
    parser.add_argument("--out", default=os.path.join(HERE, "..", "..", ".runs", "naive"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    inbox = os.path.abspath(args.inbox)
    out_dir = os.path.abspath(args.out)
    if not os.path.isdir(inbox):
        print("找不到输入目录：%s（先运行 examples/make_demo_case.py）" % inbox,
              file=sys.stderr)
        return 1
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    ensure_dir(out_dir)
    report = naive_ingest(inbox, out_dir)
    truth = independent_truth(inbox, out_dir, report)
    payload = {
        "baseline": report,
        "truth": truth,
        "inputs": {"inbox": inbox, "out": out_dir,
                   "bytes": human_bytes(sum(
                       item["size"] for item in report["copied_files"]))},
        "disclaimer": "这是按常见无 Skill 步骤脚本化复现的对照组，"
                      "不等于平台基础 Agent 的实测结果。",
    }
    with open(os.path.join(out_dir, "baseline.json"), "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    print("基线（脚本化无 Skill 做法）：")
    print("  看到文件 %d，复制 %d，同名覆盖 %d，按名字去重跳过 %d，静默跳过 %d，复制失败 %d"
          % (report["seen"], report["copied"], report["overwritten"],
             report["skipped_as_duplicate"], report["silent_skips"],
             report["copy_errors"]))
    print("  独立核对：可读内容保留 %d/%d，丢失 %d，不可读未记录 %d，同名不同内容对 %d"
          % (truth["content_preserved"], truth["input_readable"],
             truth["content_lost"], truth["input_unreadable"],
             truth["overwritten_with_different_content"]))
    print("  未处理清单 0 条，哈希校验 0 次，元数据出处 0 行，版本链 0 条，归档 0 个")
    return 0


if __name__ == "__main__":
    sys.exit(main())
