#!/usr/bin/env python3
"""Side-by-side comparison: scripted no-Skill baseline vs this Skill.

Both run on the same synthetic demo library.  The baseline is a reproduction of
a typical manual approach (copy by name, overwrite, dedupe by name+size, no
record); it is **not** a measurement of the platform's base agent.  The Skill
numbers come from a real run of ``scripts/run_case.py`` on the same input.

    python3 validation/compare.py
    python3 validation/compare.py --inbox path/to/inbox --out .runs/compare
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(SKILL, "scripts"))
sys.path.insert(0, os.path.join(SKILL, "examples"))

import run_case
from baseline_naive import independent_truth, is_junk, naive_ingest
from lib_core import ensure_dir, json_read, sha256_file


def run_skill(inbox, root):
    out = os.path.join(root, "skill-out")
    work = os.path.join(root, "skill-work")
    policy = json_read(os.path.join(SKILL, "examples", "demo.policy.json"))
    policy.setdefault("metadata", {})["overrides"] = os.path.join(
        SKILL, "examples", "overrides.json")
    case = {"case_id": "compare-demo", "input_root": inbox, "policy": policy}
    case_path = os.path.join(root, "case.json")
    with open(case_path, "w", encoding="utf-8") as handle:
        json.dump(case, handle, ensure_ascii=False)
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        code = run_case.main(["--case", case_path, "--out", out, "--work", work])
    result = json_read(os.path.join(out, "result.json"))
    return code, result, out, work


def skill_accounting(inbox, result, library):
    """Every readable input content is ingested or explicitly listed."""
    ingested_hashes = {row["source_sha256"] for row in result.get("migration_table") or []}
    unprocessed = result.get("unprocessed") or []
    listed_paths = {row.get("path") for row in unprocessed}
    listed_hashes = {row.get("sha256") for row in unprocessed if row.get("sha256")}
    readable = 0
    accounted = 0
    unreadable = 0
    unreadable_accounted = 0
    missing = []
    for folder, _dirs, files in os.walk(inbox):
        for name in files:
            path = os.path.join(folder, name)
            if os.path.islink(path):
                continue
            rel = os.path.relpath(path, inbox).replace(os.sep, "/")
            if is_junk(rel):
                continue
            try:
                digest, _size = sha256_file(path)
            except OSError:
                unreadable += 1
                if rel in listed_paths:
                    unreadable_accounted += 1
                continue
            readable += 1
            if digest in ingested_hashes or digest in listed_hashes or rel in listed_paths:
                accounted += 1
            else:
                missing.append(rel)
    return {
        "readable": readable, "accounted": accounted,
        "unreadable": unreadable, "unreadable_accounted": unreadable_accounted,
        "missing": missing,
        "ingested": result["summary"]["ingested"],
        "unprocessed": result["summary"]["unprocessed"],
        "blocking_unprocessed": result["summary"]["blocking_unprocessed"],
        "duplicate_groups": result["summary"]["duplicate_groups"],
        "duplicate_copies": result["summary"]["duplicate_copies"],
        "version_chains": result["summary"]["version_chains"],
        "version_relations": result["summary"]["version_relations"],
        "metadata_filled": result["summary"]["metadata_filled"],
        "metadata_missing": result["summary"]["metadata_missing"],
        "metadata_conflicts": result["summary"]["metadata_conflicts"],
        "archive_entries": result["summary"]["archive_entries"],
        "archive_verified": result["summary"]["archive_verified"],
        "status": result["status"],
        "fingerprint": result["fingerprint"],
        "name_collisions": len(result.get("name_collisions") or []),
        "checks_passed": sum(1 for check in result["self_check"]["checks"]
                             if check["pass"]),
        "checks_total": len(result["self_check"]["checks"]),
    }


def markdown_table(rows):
    lines = ["| 检查项 | 脚本化基线（无 Skill） | 本 Skill |", "|---|---|---|"]
    for item, baseline, skill in rows:
        lines.append("| %s | %s | %s |" % (item, baseline, skill))
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="基线对照")
    parser.add_argument("--inbox", default=os.path.join(SKILL, "examples",
                                                        "demo-case", "inbox"))
    parser.add_argument("--out", default=os.path.join(os.path.dirname(SKILL), ".runs", "compare"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    inbox = os.path.abspath(args.inbox)
    if not os.path.isdir(inbox):
        print("找不到 %s；先运行 python3 examples/make_demo_case.py" % inbox,
              file=sys.stderr)
        return 1
    root = os.path.abspath(args.out)
    if os.path.isdir(root):
        shutil.rmtree(root)
    ensure_dir(root)

    naive_dir = os.path.join(root, "naive")
    ensure_dir(naive_dir)
    naive = naive_ingest(inbox, naive_dir)
    naive_truth = independent_truth(inbox, naive_dir, naive)

    code, result, skill_out, work = run_skill(inbox, root)
    skill = skill_accounting(inbox, result, os.path.join(skill_out, "library"))
    verify_buffer = io.StringIO()
    with contextlib.redirect_stdout(verify_buffer):
        verify_code = run_case.verify_delivery(skill_out, work)

    rows = [
        ("可读输入内容有下落", "%d/%d 复制，%d 条丢失"
         % (naive_truth["content_preserved"], naive_truth["input_readable"],
            naive_truth["content_lost"]),
         "%d/%d 入库或列入未处理清单" % (skill["accounted"], skill["readable"])),
        ("不可读输入", "复制失败 %d 条，无记录" % naive_truth["input_unreadable"],
         "未处理清单列明 %d/%d 条" % (skill["unreadable_accounted"],
                                     skill["unreadable"] or 0)),
        ("同名不同内容", "直接覆盖 %d 次，丢失 %d 份"
         % (naive["overwritten"], naive_truth["content_lost"]),
         "同名目标从不覆盖；同名冲突 %d 组另列" % skill["name_collisions"]),
        ("重复副本", "按（文件名, 大小）去重，命中 %d 次"
         % naive["skipped_as_duplicate"],
         "按内容哈希识别 %d 组 / %d 份副本"
         % (skill["duplicate_groups"], skill["duplicate_copies"])),
        ("版本链", "无", "%d 条链 / %d 组替代关系（含差异摘要）"
         % (skill["version_chains"], skill["version_relations"])),
        ("元数据出处", "0 行", "%d 行带 file+locator（缺失 %d 行也标注原因）"
         % (skill["metadata_filled"], skill["metadata_missing"])),
        ("异常清单", "0 条（静默跳过 %d 个垃圾文件、%d 条不可读）"
         % (naive["silent_skips"], naive_truth["input_unreadable"]),
         "%d 条未处理 / %d 条阻断，含原因与建议"
         % (skill["unprocessed"], skill["blocking_unprocessed"])),
        ("哈希校验", "0 次", "落库前 + 落位后各一次，%d 个目标全部复核"
         % skill["ingested"]),
        ("归档", "无", "%d 个成员，逐成员复核 %s"
         % (skill["archive_entries"],
            "通过" if skill["archive_verified"] else "失败")),
        ("复跑一致性", "不可复跑（无指纹）",
         "指纹 %s…，交付复核 %s"
         % ((skill["fingerprint"] or "")[:12],
            "通过" if verify_code == 0 else "失败")),
        ("状态诚实性", "无状态概念（失败也不报）",
         "%s；自检 %d/%d 通过" % (skill["status"], skill["checks_passed"],
                                  skill["checks_total"])),
    ]
    payload = {"naive": naive, "naive_truth": naive_truth, "skill": skill,
               "skill_exit": code, "verify_exit": verify_code,
               "markdown": markdown_table(rows), "out": root,
               "disclaimer": "基线的数字来自脚本化复现，不是平台基础 Agent 的实测。"}
    with open(os.path.join(root, "compare.json"), "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print("演示案例：%s" % inbox)
        print(markdown_table(rows))
        print("\n基线：%s" % naive["method"])
        print("说明：基线是按常见无 Skill 步骤脚本化复现的对照组，"
              "不等于平台基础 Agent 的实测结果。")
    return 0 if verify_code == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
