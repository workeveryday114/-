#!/usr/bin/env python3
"""Append-only journal and the "unprocessed" ledger.

The journal is the artefact that makes a run re-playable: every phase appends
one JSON line with time, action, source, target, result and the hashes before
and after.  Nothing is ever rewritten, so a resumed run keeps the full history
(including failures and how they were recovered).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from lib_core import json_dumps, utc_now

SUGGESTIONS = {
    "oversize": "确认是否可拆分/压缩或调整 limits.max_file_bytes；在配额允许前保留原位，勿直接入库",
    "too_deep": "确认该深层目录是否必要；可先在源端扁平化到约定深度内再重跑",
    "deep_source_path": "源路径较深，已按约定扁平化落库；如需保留原始层级请调整 library.levels 或 deep_action",
    "source_path_long": "源路径过长，目标路径已重新生成；如落库失败请缩短文件名或层级",
    "name_encoding_invalid": "文件名不是合法 UTF-8；已保留原始字节串（path_bytes_hex）并落库，建议在源端改名",
    "path_too_long": "缩短源路径（改名或上移目录）后重跑；保留原名到 journal 以便追溯",
    "unreadable_file": "向数据所有者申请读权限或导出可读副本；不要用占位文件替代",
    "unreadable_dir": "核实目录权限/挂载状态；权限修复后重跑即可补入，已入库部分不会重复",
    "hash_error": "检查文件是否被占用或损坏；修复后重跑，脚本会重新计算指纹",
    "hash_cap_exceeded": "文件超过哈希上限；确认是否为误放的超大文件，或单独做大文件登记",
    "symlink": "确认链接目标是否应入库；默认不跟随以避免越界，如需入库请复制实体文件",
    "stat_error": "文件状态不可读（可能已删除或权限不足）；确认后重跑",
    "special_file": "管道/设备/套接字不是普通文件，不能落库；如为挂载点请改为普通目录",
    "ext_mismatch": "已按文件头归类；请核对原始扩展名，必要时改名后重跑",
    "name_sanitized": "已按命名规则清理特殊字符；原名见 journal，可在迁移表中对照",
    "name_control_chars": "文件名含控制字符，已清理；建议在源端改名",
    "name_too_long": "文件名超长已截断；建议在源端使用更短的名称后重跑",
    "zero_byte": "确认为占位文件还是采集失败；空文件会入库但需标注",
    "excluded_by_policy": "按约定排除；若确需入库，请把该名称从 scan.exclude_* 移出后重跑",
    "archive_member_rejected": "压缩包内含绝对路径/越界/链接成员，已拒绝展开；请人工检查压缩包来源",
    "archive_unreadable": "压缩包损坏或加密，未展开；请提供可读副本",
    "archive_too_large": "压缩包解压后超出限额，未展开；请拆分后重跑",
    "copy_failed": "复制失败，目标未写入；检查磁盘空间与目标权限后重跑（已入库部分会跳过）",
    "target_verify_failed": "落库后哈希与源不一致，目标已隔离；检查存储介质后重跑",
    "target_collision": "目标同名但内容不同，已追加序号，未覆盖；确认版本关系是否正确",
    "policy_error": "目录规范配置有误，已回退默认值；请修正 policy 后重跑",
    "material_missing": "案例声明的材料在磁盘上不存在；确认材料是否随案例提供，或改用 --input-dir",
    "material_without_source": "材料条目既没有路径也没有内容；修正 case.json 的材料声明",
    "material_copy_failed": "材料暂存失败；检查源文件权限与工作区磁盘空间后重跑",
    "archive_member_rejected": "压缩包内含绝对路径/越界/链接成员，已拒绝展开；请人工检查压缩包来源",
}


class Journal:
    """Append-only JSONL writer with a monotonic sequence number."""

    def __init__(self, path, run_id):
        self.path = Path(path)
        self.run_id = run_id
        self.entries = []
        self.seq = 0
        if self.path.exists():
            try:
                with open(self.path, "r", encoding="utf-8") as handle:
                    for line in handle:
                        if line.strip():
                            self.seq += 1
            except OSError:
                self.seq = 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = open(self.path, "a", encoding="utf-8", newline="\n")

    def log(self, phase, action, source=None, target=None, result="ok",
            detail=None, bytes_=None, sha_before=None, sha_after=None, **extra):
        self.seq += 1
        record = {
            "seq": self.seq,
            "ts": utc_now(),
            "run_id": self.run_id,
            "phase": phase,
            "action": action,
            "source": source,
            "target": target,
            "result": result,
            "detail": detail,
            "bytes": bytes_,
            "sha256_before": sha_before,
            "sha256_after": sha_after,
        }
        if extra:
            record["extra"] = {key: value for key, value in extra.items() if value is not None}
        self._handle.write(json_dumps(record, indent=None) + "\n")
        self._handle.flush()
        os.fsync(self._handle.fileno())
        self.entries.append(record)
        return record

    def close(self):
        try:
            self._handle.close()
        except OSError:
            pass

    def counts(self):
        result = {}
        for entry in self.entries:
            key = "%s/%s" % (entry["phase"], entry["action"])
            result[key] = result.get(key, 0) + 1
        return result


def read_journal(path):
    entries = []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    entries.append({"seq": None, "corrupt_line": line[:200]})
    except FileNotFoundError:
        return []
    return entries


def suggestion_for(kind):
    return SUGGESTIONS.get(kind) or "人工确认该条目的处置方式；不要静默忽略"


def unprocessed_rows(records, ingest_failures=None, archive_events=None):
    """Build the unprocessed ledger from inventory, ingest and archive events."""
    rows = []
    for record in records:
        kind = record.get("kind")
        anomalies = list(record.get("anomalies") or [])
        if kind == "excluded":
            rows.append(_row(record, "excluded_by_policy",
                             record.get("excluded_reason") or "按约定排除",
                             evidence=record.get("anomaly_reasons", {}).get("excluded_by_policy")))
            continue
        if kind in ("symlink", "unreadable_dir", "unreadable_file", "stat_error"):
            key = kind
            rows.append(_row(record, key,
                             record.get("anomaly_reasons", {}).get(key)
                             or record.get("detail") or key,
                             evidence=record.get("detail") or record.get("error")))
            continue
        for kind_name in anomalies:
            if kind_name in ("excluded_by_policy",):
                continue
            rows.append(_row(record, kind_name,
                             record.get("anomaly_reasons", {}).get(kind_name) or kind_name,
                             evidence=record.get("hash_error")
                             if kind_name == "hash_error" else None))
    for failure in ingest_failures or []:
        rows.append({
            "path": failure.get("source_relpath"), "kind": failure.get("kind", "copy_failed"),
            "reason": failure.get("reason"), "suggestion": failure.get("suggestion")
            or suggestion_for(failure.get("kind", "copy_failed")),
            "evidence": failure.get("detail"), "bytes": failure.get("bytes"),
            "sha256": failure.get("sha256"), "depth": failure.get("depth"),
            "stage": failure.get("stage", "ingest"),
        })
    for event in archive_events or []:
        rows.append({
            "path": event.get("path"), "kind": event.get("kind"),
            "reason": event.get("reason"), "suggestion": suggestion_for(event.get("kind")),
            "evidence": event.get("detail"), "bytes": event.get("bytes"),
            "sha256": event.get("sha256"), "depth": event.get("depth"),
            "stage": "archive",
        })
    rows.sort(key=lambda item: (str(item.get("kind")), str(item.get("path"))))
    for index, row in enumerate(rows, start=1):
        row["id"] = "U%04d" % index
    return rows


def _row(record, kind, reason, evidence=None):
    return {
        "path": record.get("relpath"),
        "kind": kind,
        "reason": reason,
        "suggestion": suggestion_for(kind),
        "evidence": evidence,
        "bytes": record.get("bytes"),
        "sha256": record.get("sha256"),
        "depth": record.get("depth"),
        "stage": "inventory",
    }
