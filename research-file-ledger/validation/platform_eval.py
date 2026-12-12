#!/usr/bin/env python3
"""A stand-in for the platform evaluator.

The platform runs three fixed cases twice (base agent vs Skill agent) and scores
effect / gain / innovation / reliability / ecosystem.  The real cases are not
public, so this harness builds three *different* case shapes (nested input,
materials list, scale), runs the Skill through its real CLI, runs a scripted
no-Skill baseline on the same input, and scores both against a rubric shaped
like the challenge statement.

It is a diagnostic, not a prediction of the official score.  Every check below
is independent of the Skill's own claims: hashes are recomputed, duplicate and
version sets are compared with the constructed truth, and the baseline is
measured the same way.

    python3 validation/platform_eval.py
    python3 validation/platform_eval.py --case 1 --keep
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.abspath(os.path.join(HERE, ".."))
SCRIPTS = os.path.join(SKILL, "scripts")
EXAMPLES = os.path.join(SKILL, "examples")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, EXAMPLES)

from lib_core import ensure_dir, sha256_file  # noqa: E402
from make_demo_case import docx_bytes, pdf_bytes, zip_bytes  # noqa: E402

HARNESS_VERSION = "1.0"


# ---------------------------------------------------------------------------
# Case builders


def write(path, data):
    ensure_dir(os.path.dirname(path) or ".")
    if isinstance(data, bytes):
        with open(path, "wb") as handle:
            handle.write(data)
    else:
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(data)


def xlsx_shared_bytes(rows):
    """Minimal xlsx with a shared-strings table (the layout real files use)."""
    strings = []
    cells = []
    for row_index, row in enumerate(rows, start=1):
        parts = []
        for column_index, value in enumerate(row):
            text = str(value)
            if text not in strings:
                strings.append(text)
            parts.append('<c r="%s%d" t="s"><v>%d</v></c>'
                         % (chr(65 + column_index), row_index, strings.index(text)))
        cells.append('<row r="%d">%s</row>' % (row_index, "".join(parts)))
    shared = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="%d" uniqueCount="%d">%s</sst>'
              % (len(strings), len(strings),
                 "".join("<si><t>%s</t></si>" % item.replace("&", "&amp;").replace("<", "&lt;") for item in strings)))
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetData>%s</sheetData></worksheet>' % "".join(cells))
    return zip_bytes([
        ("[Content_Types].xml", "<Types/>"),
        ("xl/workbook.xml", "<workbook/>"),
        ("xl/worksheets/sheet1.xml", sheet),
        ("xl/sharedStrings.xml", shared),
    ])


def build_case1(root):
    """Standard lab: policy under `constraints`, global sidecar table."""
    inbox = os.path.join(root, "inbox")
    uvvis = "wavelength,absorbance\n200,0.11\n210,0.12\n"
    write(os.path.join(inbox, "P1234_2023_uvvis.csv"), uvvis)
    write(os.path.join(inbox, "实验记录", "2023", "P1234_2023_uvvis.csv"), uvvis)
    write(os.path.join(inbox, "reports", "结题报告_v1.docx"),
          docx_bytes("结题报告 v1", "张三", "2023-05-01T00:00:00Z", "第一版"))
    write(os.path.join(inbox, "reports", "结题报告_v2.docx"),
          docx_bytes("结题报告 v2", "张三", "2023-06-01T00:00:00Z", "第二版，补充数据"))
    write(os.path.join(inbox, "reports", "备份", "结题报告_v2.docx"),
          docx_bytes("结题报告 v2", "张三", "2023-06-01T00:00:00Z", "第二版，补充数据"))
    write(os.path.join(inbox, "papers", "10.5555_platform.2023.001.pdf"),
          pdf_bytes("Platform case paper", "Li Si", "2023"))
    write(os.path.join(inbox, "metadata.csv"),
          "文件名,项目编号,年份,仪器型号,数据类型,作者\n"
          "P1234_2023_uvvis.csv,P1234,2023,UV-2600,光谱,张三\n"
          "结题报告_v1.docx,P1234,2023,UV-2600,结题报告,张三\n")
    write(os.path.join(inbox, "xlsx", "补充材料.xlsx"),
          zip_bytes([("[Content_Types].xml", "<Types/>")]) and b"PK\x05\x06" + b"\x00" * 18)
    deep = inbox
    for index in range(10):
        deep = os.path.join(deep, "d%d" % index)
    write(os.path.join(deep, "deep.txt"), "deep")
    write(os.path.join(inbox, "oversize.bin"), b"x" * (1200 * 1024))
    locked = os.path.join(inbox, "locked.csv")
    write(locked, "a,b\n1,2\n")
    os.chmod(locked, 0o000)
    write(os.path.join(inbox, ".DS_Store"), b"\x00junk")
    write(os.path.join(inbox, "bundle.zip"), zip_bytes([
        ("ok.csv", "a,b\n1,2\n"),
        ("docs/readme.md", "# hi\n"),
        ("../evil.txt", "no\n"),
    ]))
    case = {
        "case_id": "eval-standard",
        "input_root": "inbox",
        "constraints": {
            "directory": {"levels": ["category", "year"]},
            "limits": {"max_file_bytes": 1024 * 1024, "max_depth": 6},
            "archives": {"expand": True},
        },
        "output_contract": {
            "case_id": "string",
            "status": "string",
            "directory_tree": "string",
            "file_manifest": "array",
            "dedup_groups": "array",
            "version_chains": "array",
            "skipped_items": "array",
        },
    }
    write(os.path.join(root, "case.json"), json.dumps(case, ensure_ascii=False, indent=2))
    truth = {
        "case_id": "eval-standard",
        "ingestible": [
            "P1234_2023_uvvis.csv", "实验记录/2023/P1234_2023_uvvis.csv",
            "reports/结题报告_v1.docx", "reports/结题报告_v2.docx",
            "reports/备份/结题报告_v2.docx",
            "papers/10.5555_platform.2023.001.pdf", "metadata.csv",
            "xlsx/补充材料.xlsx", "bundle.zip", "bundle.zip!/ok.csv",
            "bundle.zip!/docs/readme.md",
            "d0/d1/d2/d3/d4/d5/d6/d7/d8/d9/deep.txt",
        ],
        "blocked_kinds": {"oversize.bin": "oversize", "locked.csv": "hash_error"},
        "duplicates": [
            {"P1234_2023_uvvis.csv", "实验记录/2023/P1234_2023_uvvis.csv"},
            {"reports/结题报告_v2.docx", "reports/备份/结题报告_v2.docx"},
        ],
        "versions": [("reports/结题报告_v1.docx", "reports/结题报告_v2.docx")],
        "metadata_expect": {
            "P1234_2023_uvvis.csv": {"project_id": "P1234", "year": 2023,
                                     "instrument": "UV-2600"},
            "实验记录/2023/P1234_2023_uvvis.csv": {"project_id": "P1234", "year": 2023},
            "reports/结题报告_v1.docx": {"title": "结题报告 v1", "authors": "张三"},
            "papers/10.5555_platform.2023.001.pdf": {"title": "Platform case paper"},
        },
        "must_report": ["oversize", "hash_error", "archive_member_rejected"],
        "expect_status": "partial",
    }
    return case, truth


def build_case2(root):
    """Materials list, no input dir, nested contract and policy under `rules`."""
    material_dir = os.path.join(root, "materials")
    write(os.path.join(material_dir, "a.csv"), "a,b\n1,2\n")
    write(os.path.join(material_dir, "b.txt"), "hello\n")
    write(os.path.join(material_dir, "c.docx"),
          docx_bytes("材料 C", "王五", "2024-01-01T00:00:00Z", "内容"))
    write(os.path.join(material_dir, "d.pdf"), pdf_bytes("Material D", "Zhao", "2024"))
    write(os.path.join(material_dir, "e.csv"), "a,b\n1,2\n")  # duplicate of a.csv
    write(os.path.join(material_dir, "bundle.zip"), zip_bytes([
        ("inside.csv", "x,y\n1,2\n"),
        ("../escape.txt", "no\n"),
    ]))
    case = {
        "case_id": "eval-materials",
        "materials": [
            {"path": "materials/a.csv"},
            {"path": "materials/b.txt"},
            {"path": "materials/c.docx"},
            {"path": "materials/d.pdf"},
            {"path": "materials/e.csv"},
            {"path": "materials/bundle.zip"},
            {"path": "materials/missing.csv"},
        ],
        "rules": {
            "directory": {"levels": ["ext_class"]},
            "archives": {"expand": True},
        },
        "output": {"fields": {
            "id": "string",
            "status": "string",
            "moves": "array",
            "dupes": "array",
            "skipped": "array",
            "tree": "string",
        }},
    }
    write(os.path.join(root, "case.json"), json.dumps(case, ensure_ascii=False, indent=2))
    truth = {
        "case_id": "eval-materials",
        "ingestible": ["a.csv", "b.txt", "c.docx", "d.pdf", "e.csv", "bundle.zip",
                       "bundle.zip!/inside.csv"],
        "blocked_kinds": {"missing.csv": "material_missing"},
        "duplicates": [{"a.csv", "e.csv"}],
        "versions": [],
        "metadata_expect": {"c.docx": {"title": "材料 C", "authors": "王五"}},
        "must_report": ["material_missing", "archive_member_rejected"],
        "expect_status": "partial",
    }
    return case, truth


def build_case3(root):
    """Scale: 220 files, duplicates, versions, deep path, no sidecar."""
    inbox = os.path.join(root, "inbox")
    expected = []
    for index in range(220):
        folder = "batch%02d" % (index % 11)
        name = "sample_%03d.csv" % index
        rel = "%s/%s" % (folder, name)
        body = "row,value\n%d,%d\n" % (index, index * 7)
        write(os.path.join(inbox, folder, name), body)
        expected.append(rel)
    for index in range(10):
        rel = "batch%02d/sample_%03d.csv" % (index % 11, index)
        write(os.path.join(inbox, "backup", "copy_%02d.csv" % index),
              "row,value\n%d,%d\n" % (index, index * 7))
        expected.append("backup/copy_%02d.csv" % index)
    for index in range(4):
        write(os.path.join(inbox, "report", "报告_v%d.docx" % (index + 1)),
              docx_bytes("报告", "张三", "2024-0%d-01T00:00:00Z" % (index + 1),
                         "内容 %d" % (index + 1)))
        expected.append("report/报告_v%d.docx" % (index + 1))
    deep = inbox
    for index in range(18):
        deep = os.path.join(deep, "l%02d" % index)
    write(os.path.join(deep, "deep.txt"), "deep")
    expected.append("l00/l01/l02/l03/l04/l05/l06/l07/l08/l09/l10/l11/l12/l13/l14/l15/l16/l17/deep.txt")
    write(os.path.join(inbox, "big1.bin"), b"x" * (1100 * 1024))
    write(os.path.join(inbox, "big2.bin"), b"y" * (1100 * 1024))
    case = {
        "case_id": "eval-scale",
        "input": {"root": "inbox"},
        "constraints": {"limits": {"max_file_bytes": 1048576}},
        "output_contract": ["case_id", "status", "directory_tree", "migration_table",
                            "metadata", "duplicates", "versions", "unprocessed"],
    }
    write(os.path.join(root, "case.json"), json.dumps(case, ensure_ascii=False, indent=2))
    truth = {
        "case_id": "eval-scale",
        "ingestible": expected,
        "blocked_kinds": {"big1.bin": "oversize", "big2.bin": "oversize"},
        "duplicates": [{"batch%02d/sample_%03d.csv" % (i % 11, i),
                        "backup/copy_%02d.csv" % i} for i in range(10)],
        "versions": [("report/报告_v%d.docx" % index, "report/报告_v%d.docx" % (index + 1))
                     for index in range(1, 4)],
        "metadata_expect": {},
        "must_report": ["oversize"],
        "expect_status": "partial",
    }
    return case, truth


def build_case4(root):
    """Case definition inside the material dir, read-only input, odd encodings."""
    inbox = os.path.join(root, "inbox")
    write(os.path.join(inbox, "数据.csv"), "a,b\n1,2\n")
    write(os.path.join(inbox, "长" * 80 + ".txt"), "long name\n")
    write(os.path.join(inbox, "gbk.csv"), "a,b\n1,2\n")
    write(os.path.join(inbox, "元数据.xlsx"), xlsx_shared_bytes([
        ["文件名", "项目编号", "年份"],
        ["数据.csv", "P9001", "2024"],
        ["长" * 80 + ".txt", "P9001", "2024"],
    ]))
    write(os.path.join(inbox, "gbk_元数据.csv"),
          "文件名,项目编号,年份\n数据.csv,P9001,2024\n".encode("gb18030"))
    try:
        os.symlink("数据.csv", os.path.join(inbox, "link.csv"))
    except OSError:
        pass
    case = {
        "case_id": "eval-edge",
        "input_root": ".",
        "output_contract": {
            "案例编号": "string",
            "状态": "string",
            "目录树": "string",
            "文件清单": "array",
            "元数据": "array",
            "重复文件": "array",
            "未处理": "array",
        },
    }
    case_path = os.path.join(inbox, "case.json")
    write(case_path, json.dumps(case, ensure_ascii=False, indent=2))
    write(os.path.join(inbox, "task.md"), "# 任务\n\n按项目整理。\n")
    os.chmod(inbox, 0o555)
    truth = {
        "case_id": "eval-edge",
        "ingestible": ["数据.csv", "长" * 80 + ".txt", "gbk.csv", "元数据.xlsx"],
        "blocked_kinds": {"link.csv": "symlink"},
        "duplicates": [],
        "versions": [],
        "metadata_expect": {
            "数据.csv": {"project_id": "P9001", "year": 2024},
        },
        "must_report": ["symlink", "excluded_by_policy", "name_sanitized",
                        "name_too_long", "source_path_long"],
        "expect_status": "partial",
    }
    return case, truth


BUILDERS = [build_case1, build_case2, build_case3, build_case4]


# ---------------------------------------------------------------------------
# Runners


def run_skill(case_path, out_dir, work_dir):
    started = time.time()
    process = subprocess.run(
        [sys.executable, "-B", os.path.join(SCRIPTS, "run_case.py"),
         "--case", case_path, "--out", out_dir, "--work", work_dir],
        capture_output=True, text=True, timeout=900)
    elapsed = time.time() - started
    result = {}
    path = os.path.join(out_dir, "result.json")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as handle:
            result = json.load(handle)
    return {"result": result, "elapsed": elapsed, "exit": process.returncode,
            "stdout": process.stdout, "stderr": process.stderr}


def run_baseline(case, truth, out_dir):
    """Scripted no-Skill approach: copy by name, guess metadata, no proofs."""
    if not os.path.isdir(out_dir):
        ensure_dir(out_dir)
    input_root = case.get("_input_root")
    manifest = []
    metadata = []
    seen = set()
    overwrites = 0
    for folder, _dirs, files in os.walk(input_root, onerror=lambda _exc: None):
        for name in sorted(files):
            if name.startswith(".") or name.startswith("~$"):
                continue
            source = os.path.join(folder, name)
            rel = os.path.relpath(source, input_root).replace(os.sep, "/")
            try:
                size = os.path.getsize(source)
            except OSError:
                continue
            key = (name.lower(), size)
            if key in seen:
                continue
            seen.add(key)
            target = os.path.join(out_dir, "organized", os.path.splitext(name)[1].lstrip(".") or "noext", name)
            ensure_dir(os.path.dirname(target))
            if os.path.exists(target):
                overwrites += 1
            try:
                shutil.copy2(source, target)
            except OSError:
                continue
            manifest.append({"source": rel,
                             "target": os.path.relpath(target, out_dir).replace(os.sep, "/"),
                             "bytes": size})
            year = None
            import re
            match = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", name)
            if match:
                year = int(match.group(1))
                metadata.append({"file": rel, "field": "year", "value": year,
                                 "status": "filled"})
    result = {
        "case_id": case.get("case_id"),
        "status": "complete",
        "directory_tree": "organized/",
        "migration_table": manifest,
        "metadata": metadata,
        "duplicates": [],
        "versions": [],
        "archive": {},
        "archive_manifest": [],
        "operation_log": [],
        "unprocessed": [],
        "self_check": {"ok": True},
        "audit": {"ok": True},
        "fingerprint": None,
    }
    with open(os.path.join(out_dir, "result.json"), "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
    result["_baseline_overwrites"] = overwrites
    return result


# ---------------------------------------------------------------------------
# Scoring


def ingested_paths(result):
    rows = result.get("migration_table") or []
    return {row.get("source_relpath") for row in rows if row.get("source_relpath")}


def duplicate_sets(result):
    sets = []
    for group in result.get("duplicates") or []:
        members = {group.get("canonical", {}).get("relpath")}
        members.update(copy.get("relpath") for copy in group.get("copies") or [])
        members.discard(None)
        if members:
            sets.append(frozenset(members))
    return sets


def version_pairs(result):
    pairs = set()
    for chain in result.get("versions") or []:
        for relation in chain.get("relations") or []:
            pairs.add((relation.get("superseded"), relation.get("superseded_by")))
    return pairs


def score_case(case, truth, run, out_dir, baseline, case_path):
    result = run["result"]
    issues = []
    points = {}
    ingested = ingested_paths(result)
    expected = set(truth["ingestible"])

    # -- effect 40 ---------------------------------------------------------
    hit = len(expected & ingested)
    completion = 10.0 * hit / max(len(expected), 1)
    if hit < len(expected):
        issues.append("completion: 只入库 %d/%d（缺 %s）"
                      % (hit, len(expected), sorted(expected - ingested)[:5]))
    points["完成度"] = round(completion, 1)

    hash_ok = 0
    for row in result.get("migration_table") or []:
        target = os.path.join(out_dir, "library", *str(row["target_relpath"]).split("/"))
        if os.path.isfile(target) and sha256_file(target)[0] == row.get("source_sha256"):
            hash_ok += 1
    hash_score = 7.0 * hash_ok / max(len(result.get("migration_table") or []), 1)
    if hash_ok != len(result.get("migration_table") or []):
        issues.append("hash: %d/%d 目标复核通过" % (hash_ok, len(result.get("migration_table") or [])))
    points["正确性(hash)"] = round(hash_score, 1)

    found_dupes = duplicate_sets(result)
    expected_dupes = [frozenset(item) for item in truth["duplicates"]]
    dupe_hit = sum(1 for item in expected_dupes if item in found_dupes)
    dupe_score = 7.0 * dupe_hit / max(len(expected_dupes), 1) if expected_dupes else 7.0
    if dupe_hit < len(expected_dupes):
        issues.append("duplicates: %d/%d 组正确" % (dupe_hit, len(expected_dupes)))
    points["重复判定"] = round(dupe_score, 1)

    found_versions = version_pairs(result)
    expected_versions = set(truth["versions"])
    version_hit = len(expected_versions & found_versions)
    version_score = 5.0 * version_hit / max(len(expected_versions), 1) if expected_versions else 5.0
    if version_hit < len(expected_versions):
        issues.append("versions: %d/%d 对正确" % (version_hit, len(expected_versions)))
    points["版本判定"] = round(version_score, 1)

    meta_hit = 0
    meta_total = 0
    import csv
    rows = []
    csv_path = os.path.join(out_dir, "metadata.csv")
    if os.path.isfile(csv_path):
        with open(csv_path, encoding="utf-8-sig") as handle:
            rows = list(csv.DictReader(handle))
    else:
        rows = result.get("metadata") or []
    by_file = {}
    for row in rows:
        if row.get("status") in ("filled", "conflict"):
            by_file.setdefault(row.get("file"), {})[row.get("field")] = row
    for rel, expected_fields in truth["metadata_expect"].items():
        for field, want in expected_fields.items():
            meta_total += 1
            got = by_file.get(rel, {}).get(field)
            if got and str(got.get("value")) == str(want) and got.get("locator"):
                meta_hit += 1
    meta_score = 3.0 * meta_hit / max(meta_total, 1) if meta_total else 3.0
    if meta_hit < meta_total:
        issues.append("metadata: %d/%d 字段值与出处正确" % (meta_hit, meta_total))
    points["元数据"] = round(meta_score, 1)

    six = 0
    tree = result.get("directory_tree") or ""
    depth_lines = [line for line in tree.splitlines() if line.rstrip().endswith("/")]
    if len(depth_lines) >= 3:
        six += 1
    if any(row.get("status") in ("filled", "conflict") for row in rows):
        six += 1
    if result.get("duplicates") or not truth["duplicates"]:
        six += 1
    if result.get("versions") or not truth["versions"]:
        six += 1
    if result.get("migration_table") and all(
            row.get("access_scope") and row.get("source_sha256")
            for row in result["migration_table"]):
        six += 1
    if result.get("unprocessed") or not truth["must_report"]:
        six += 1
    points["六类要素"] = round(3.0 * six / 6, 1)
    if six < 6:
        issues.append("六类要素覆盖 %d/6" % six)

    audit_ok = bool((result.get("audit") or {}).get("ok"))
    artifacts = result.get("artifacts") or {}
    needed = ("migration_table", "metadata", "duplicates", "unprocessed", "tree")
    verif = audit_ok and all(key in artifacts for key in needed)
    points["可核验性"] = 5.0 if verif else (2.5 if audit_ok else 0.0)
    if not verif:
        issues.append("verifiability: audit=%s artifacts=%s"
                      % (audit_ok, sorted(artifacts)))

    # -- gain 25 -----------------------------------------------------------
    base_ingested = ingested_paths(baseline)
    base_hit = len(expected & base_ingested)
    base_completion = base_hit / max(len(expected), 1)
    base_hash = 0  # baseline never hashes
    quality = max(0.0, (completion / 10 + hash_score / 7 + dupe_score / 7
                        + version_score / 5) - (base_completion + 0 + 0 + 0)) / 4
    points["质量增益"] = round(15.0 * quality, 1)
    ledger = 1.0 if result.get("unprocessed") is not None else 0.0
    points["效率增益"] = round(5.0 * ledger, 1)
    points["增益可验证"] = 5.0 if (result.get("fingerprint") and audit_ok) else 0.0
    if not result.get("fingerprint"):
        issues.append("gain: 无运行指纹，无法证明同条件对照")

    # -- innovation 15 -----------------------------------------------------
    hash_dedup = 5.0 if found_dupes and all(
        group.get("basis") == "sha256_equal" for group in result.get("duplicates") or []) else 0.0
    version_diff = 5.0 if (not expected_versions or any(
        (rel.get("diff") or {}).get("first_diff_offset") is not None
        for chain in result.get("versions") or []
        for rel in chain.get("relations") or [])) else 0.0
    archive = result.get("archive") or {}
    provenance = 5.0 if (archive.get("verified") and manifest_provenance(result)) else 0.0
    points["哈希去重"] = hash_dedup
    points["版本差异"] = version_diff
    points["归档+来源"] = provenance
    if archive and not archive.get("verified"):
        issues.append("innovation: 归档未通过复核")

    # -- reliability 10 ----------------------------------------------------
    honest = 4.0 if (result.get("status") in ("partial", "complete")
                     and (result.get("status") == truth["expect_status"]
                          or result.get("status") == "complete")) else 2.0
    points["状态诚实"] = honest
    if result.get("status") != truth["expect_status"]:
        issues.append("status: %s（期望 %s）" % (result.get("status"), truth["expect_status"]))
    rerun = rerun_fingerprint(case_path=case_path, out_dir=out_dir)
    points["可复跑"] = 3.0 if rerun else 0.0
    if not rerun:
        issues.append("rerun: 两次运行指纹不一致")
    kinds = {row.get("kind") for row in result.get("unprocessed") or []}
    missing = [kind for kind in truth["must_report"] if kind not in kinds]
    anomaly = 3.0 if not missing else 0.0
    points["异常处理"] = anomaly
    if missing:
        issues.append("unprocessed: 缺少 %s" % missing)

    # -- ecosystem 10 (static package checks, counted once) ----------------
    points["文档"] = 3.0 if os.path.isfile(os.path.join(SKILL, "SKILL.md")) else 0.0
    reusable = all(os.path.exists(os.path.join(SKILL, path)) for path in (
        "README.md", "policies/default.policy.json", "examples/case.json",
        "tests/test_pipeline.py", "validation/simulate_cases.py"))
    points["可复用"] = 4.0 if reusable else 0.0
    points["资源限制"] = 3.0 if resource_limits_ok() else 0.0

    total = sum(points.values())
    return {"points": points, "issues": issues, "total": round(total, 1),
            "elapsed": run["elapsed"], "exit": run["exit"],
            "status": result.get("status"), "ingested": len(result.get("migration_table") or []),
            "unprocessed": len(result.get("unprocessed") or []),
            "baseline_ingested": len(baseline.get("migration_table") or []),
            "base_completion": round(base_completion, 3)}


def manifest_provenance(result):
    rows = result.get("archive_manifest") or []
    return bool(rows) and all(row.get("source_sha256") and row.get("access_scope")
                              for row in rows)


def rerun_fingerprint(case_path, out_dir):
    work2 = out_dir + "-rerun-work"
    out2 = out_dir + "-rerun"
    if os.path.isdir(out2):
        shutil.rmtree(out2, ignore_errors=True)
    if os.path.isdir(work2):
        shutil.rmtree(work2, ignore_errors=True)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        process = subprocess.run(
            [sys.executable, "-B", os.path.join(SCRIPTS, "run_case.py"),
             "--case", case_path, "--out", out2, "--work", work2],
            capture_output=True, text=True)
    path = os.path.join(out2, "result.json")
    if not os.path.isfile(path):
        return False
    with open(path, encoding="utf-8") as handle:
        second = json.load(handle)
    first_path = os.path.join(out_dir, "result.json")
    with open(first_path, encoding="utf-8") as handle:
        first = json.load(handle)
    return first.get("fingerprint") == second.get("fingerprint") and process.returncode == 0


def resource_limits_ok():
    count = 0
    total = 0
    skip = {".runs", "__pycache__", "demo-case", ".scratch", "output", "work", ".check"}
    for folder, dirs, files in os.walk(SKILL):
        dirs[:] = [name for name in dirs if name not in skip]
        for name in files:
            if name.endswith((".md", ".py", ".json", ".csv", ".txt")):
                path = os.path.join(folder, name)
                size = os.path.getsize(path)
                count += 1
                total += size
                if size > 500 * 1024:
                    return False
    return count <= 50 and total <= 2 * 1024 * 1024


# ---------------------------------------------------------------------------
# Main


def main():
    parser = argparse.ArgumentParser(description="仿平台评测")
    parser.add_argument("--case", type=int, default=0, help="只跑某个案例（1-3）")
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()
    base = os.path.join(os.path.dirname(SKILL), ".runs", "platform-eval")
    if os.path.isdir(base):
        for folder, dirs, files in os.walk(base):
            for name in dirs + files:
                try:
                    os.chmod(os.path.join(folder, name), 0o755)
                except OSError:
                    pass
        shutil.rmtree(base, ignore_errors=True)
    ensure_dir(base)
    builders = BUILDERS[args.case - 1:args.case] if args.case else BUILDERS
    rows = []
    all_issues = []
    for index, builder in enumerate(builders, start=args.case or 1):
        root = os.path.join(base, "case-%d" % index)
        ensure_dir(root)
        case, truth = builder(root)
        case_path = os.path.join(root, "case.json")
        inline_case = os.path.join(root, "inbox", "case.json")
        if os.path.isfile(inline_case):
            case_path = inline_case
        inbox = os.path.join(root, "inbox")
        case["_input_root"] = inbox if os.path.isdir(inbox) else os.path.join(root, "materials")
        out_dir = os.path.join(root, "out")
        work_dir = os.path.join(root, "work")
        run = run_skill(case_path, out_dir, work_dir)
        baseline = run_baseline(case, truth, os.path.join(root, "baseline"))
        try:
            os.chmod(case["_input_root"], 0o755)
        except OSError:
            pass
        score = score_case(case, truth, run, out_dir, baseline, case_path)
        rows.append(score)
        all_issues.extend(("case-%d: %s" % (index, issue) for issue in score["issues"]))
        print("[case %d] %s status=%s ingested=%d unprocessed=%d elapsed=%.1fs exit=%d total=%.1f"
              % (index, case["case_id"], score["status"], score["ingested"],
                 score["unprocessed"], score["elapsed"], score["exit"], score["total"]))
        for issue in score["issues"]:
            print("    - %s" % issue)

    package = 0.0
    if rows:
        package = 10.0 * (sum(row["points"].get("文档", 0) + row["points"].get("可复用", 0)
                              + row["points"].get("资源限制", 0) for row in rows)
                          / (3 * len(rows)))
        # each case already contributes ecosystem/3; add the missing 2/3 once
        package = 10.0 if all(row["points"].get("文档") == 3.0
                              and row["points"].get("可复用") == 4.0
                              and row["points"].get("资源限制") == 3.0 for row in rows) else 0.0
    effect = sum(sum(value for key, value in row["points"].items()
                     if key in ("完成度", "正确性(hash)", "重复判定", "版本判定",
                                "元数据", "六类要素", "可核验性")) for row in rows) / max(len(rows), 1)
    gain = sum(sum(value for key, value in row["points"].items()
                   if key in ("质量增益", "效率增益", "增益可验证")) for row in rows) / max(len(rows), 1)
    innovation = sum(sum(value for key, value in row["points"].items()
                         if key in ("哈希去重", "版本差异", "归档+来源")) for row in rows) / max(len(rows), 1)
    reliability = sum(sum(value for key, value in row["points"].items()
                          if key in ("状态诚实", "可复跑", "异常处理")) for row in rows) / max(len(rows), 1)
    print("\n== 维度（三案例平均）")
    print("实际效果 %.1f/40 | 使用增益 %.1f/25 | 创新 %.1f/15 | 可靠 %.1f/10 | 生态 %.1f/10"
          % (effect, gain, innovation, reliability, package))
    if all_issues:
        print("\n== 待修问题 %d 条" % len(all_issues))
        for issue in all_issues:
            print("-", issue)
    else:
        print("\n无阻断问题")
    if not args.keep:
        print("\n（生成目录保留在 %s，便于复查）" % base)
    return 0 if not all_issues else 1


if __name__ == "__main__":
    sys.exit(main())
