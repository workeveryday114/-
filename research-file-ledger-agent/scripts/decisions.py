#!/usr/bin/env python3
"""Validate and apply the Agent's evidence-backed decisions.

The deterministic pipeline never decides semantic questions such as "which
draft is current" or "what is the answer".  It prepares evidence and leaves a
small, explicit hand-off for the Agent.  A decision may only enter the final
result after every citation has been checked against the actual text.
"""

from __future__ import annotations

import copy
import json
import os
import re
import unicodedata
from pathlib import Path

GENERATED_TABLES = {
    "metadata.csv", "migration-table.csv", "duplicates.csv",
    "version-chains.csv", "version-relations.csv", "archive-manifest.csv",
    "unprocessed.csv", "operation-log.csv", "alias-candidates.csv",
    "admin-notes.csv", "tree.txt", "inputs.json",
}
PROTECTED = {
    "case_id", "status", "status_reason", "errors", "uncertainty",
    "self_check", "audit", "fingerprint", "output_contract", "contract_gaps",
    "agent_decisions", "artifacts", "phases", "summary", "inputs", "skill",
    "migration_table", "metadata", "duplicates", "versions", "archive",
    "archive_manifest", "operation_log", "unprocessed", "evidence",
    "runtime_seconds", "notes",
}
CORE_KEYS = {"path", "source_relpath", "target_relpath", "file", "relpath"}


def _norm(value):
    text = unicodedata.normalize("NFC", str(value or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text.casefold()


def _read(path):
    return Path(path).read_text(encoding="utf-8-sig")


def _citation_text(citation, out_dir, work_dir, by_source, by_target):
    raw = str(citation.get("path") or "").strip().replace("\\", "/")
    raw = raw.removeprefix("./")
    if not raw:
        return None, "引文 path 为空"
    item = by_source.get(raw) or by_target.get(raw)
    if item is None and raw.startswith("library/"):
        item = by_target.get(raw[len("library/"):])
    if item is None or raw.startswith("output/"):
        if raw in GENERATED_TABLES:
            path = os.path.join(out_dir, raw)
        elif raw.startswith("output/"):
            path = os.path.join(out_dir, raw[len("output/"):])
        else:
            path = ""
        if path and os.path.isfile(path):
            try:
                return _read(path), raw
            except (OSError, UnicodeDecodeError) as exc:
                return None, "无法读取 %s：%s" % (raw, exc)
        if raw in GENERATED_TABLES or raw.startswith("output/"):
            return None, "生成表不存在：%s" % raw
        return None, "引文路径不是本案例的入库文件：%s" % raw
    if item is None:
        return None, "引文路径不是本案例的入库文件：%s" % raw
    digest = item.get("source_sha256") or item.get("target_sha256")
    cache = os.path.join(work_dir, "fulltext", str(digest) + ".txt")
    if digest and os.path.isfile(cache):
        try:
            return _read(cache), raw
        except (OSError, UnicodeDecodeError) as exc:
            return None, "无法读取正文缓存 %s：%s" % (raw, exc)
    target = item.get("target_abspath")
    if not target:
        target = os.path.join(out_dir, "library", item.get("target_relpath") or "")
    if os.path.isfile(target):
        try:
            return _read(target), raw
        except (OSError, UnicodeDecodeError) as exc:
            return None, "文件无文本层，无法核验该引文：%s（%s）" % (raw, exc)
    return None, "文件不存在或无文本层：%s" % raw


def _locate(text, citation):
    needle = _norm(citation.get("text"))
    if not needle:
        return None, "引文 text 为空"
    line = citation.get("line", "auto")
    lines = text.splitlines()
    if line == "auto":
        matches = [index + 1 for index, value in enumerate(lines)
                   if needle in _norm(value)]
        if not matches:
            return None, "引文未在文本中找到"
        if len(matches) > 1:
            return None, "引文匹配多行（%s），请给出明确行号" % ",".join(map(str, matches[:8]))
        return matches[0], None
    if isinstance(line, str) and line.isdigit():
        line = int(line)
    if not isinstance(line, int) or isinstance(line, bool) or line < 1:
        return None, "line 必须是正整数或 auto"
    if line > len(lines):
        return None, "行号 %d 超出文本行数 %d" % (line, len(lines))
    if needle not in _norm(lines[line - 1]):
        return None, "第 %d 行不包含给定引文" % line
    return line, None


def _value_path(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("path", "source_relpath", "target_relpath", "file", "current"):
            if isinstance(value.get(key), str):
                return value[key]
    return None


def _load(path):
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if isinstance(data, list):
        return {"case_id": None, "decisions": data}
    if isinstance(data, dict):
        decisions = data.get("decisions")
        if decisions is None:
            decisions = data.get("answers") or data.get("items")
        if not isinstance(decisions, list):
            raise ValueError("decisions.json 需要 decisions 数组（或 answers 对象）")
        return {"case_id": data.get("case_id"), "decisions": decisions,
                "note": data.get("note")}
    raise ValueError("decisions.json 必须是对象或数组")


def _entry_value(entry):
    for key in ("value", "answer", "result"):
        if key in entry:
            return entry[key]
    return None


def _citations(entry):
    raw = entry.get("citations")
    if raw is None:
        raw = entry.get("evidence")
    if isinstance(raw, dict):
        raw = [raw]
    return raw if isinstance(raw, list) else []


def apply(result, path, out_dir, work_dir, ingested, contract, case_id):
    """Validate decisions and apply them to ``result``; returns a report."""
    report = {
        "file": path,
        "status": "not_applied",
        "entries": [],
        "errors": [],
        "applied": 0,
        "invalid": 0,
    }
    by_source = {item.get("source_relpath"): item for item in ingested or []}
    by_target = {item.get("target_relpath"): item for item in ingested or []}
    try:
        document = _load(path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        message = "Agent 决策文件无效：%s" % exc
        result.setdefault("errors", []).append({"kind": "agent_decisions", "message": message})
        result.setdefault("uncertainty", []).append(
            {"kind": "agent_decisions_invalid", "message": message})
        if result.get("status") in ("complete", "empty"):
            result["status"] = "partial"
            result["status_reason"] = message + "；" + result.get("status_reason", "")
        report["status"] = "invalid"
        report["errors"].append(message)
        result["agent_decisions"] = report
        return report
    if document.get("case_id") is not None and str(document["case_id"]) != str(case_id):
        message = "决策文件 case_id 不符：%s != %s" % (document["case_id"], case_id)
        result.setdefault("errors", []).append({"kind": "agent_decisions", "message": message})
        result.setdefault("uncertainty", []).append(
            {"kind": "agent_decisions_invalid", "message": message})
        if result.get("status") in ("complete", "empty"):
            result["status"] = "partial"
            result["status_reason"] = message + "；" + result.get("status_reason", "")
        report["status"] = "invalid"
        report["errors"].append(message)
        result["agent_decisions"] = report
        return report
    seen = set()
    contract = contract or {}
    for index, entry in enumerate(document.get("decisions") or []):
        record = {"index": index, "verified": False, "errors": []}
        if not isinstance(entry, dict):
            record["errors"].append("决策项必须是对象")
            report["entries"].append(record)
            report["invalid"] += 1
            continue
        identifier = entry.get("id") or entry.get("field")
        value = _entry_value(entry)
        if value is None:
            record["errors"].append("缺少非空 value/answer")
        kind = str(entry.get("kind") or "answer")
        record.update({"id": identifier, "kind": kind, "value": value,
                       "note": entry.get("note")})
        if not isinstance(identifier, str) or not identifier.strip():
            record["errors"].append("缺少非空 id/field")
        elif identifier in seen:
            record["errors"].append("重复 id：%s" % identifier)
        elif identifier in PROTECTED:
            record["errors"].append("核心字段 %s 不能由 Agent 决策覆盖" % identifier)
        if identifier:
            seen.add(identifier)
        citations = _citations(entry)
        if not citations:
            record["errors"].append("语义决策至少需要一条 citations")
        checked = []
        for citation in citations:
            if not isinstance(citation, dict):
                record["errors"].append("citations 每项必须是对象")
                continue
            text, resolved = _citation_text(citation, out_dir, work_dir,
                                            by_source, by_target)
            if text is None:
                record["errors"].append(resolved)
                continue
            line, error = _locate(text, citation)
            if error:
                record["errors"].append("%s：%s" % (resolved, error))
                continue
            line_text = text.splitlines()[line - 1]
            checked.append({"path": resolved, "line": line,
                            "text": line_text[:2000]})
        record["citations"] = checked
        if kind == "current" and not record["errors"]:
            chosen = _value_path(value)
            if chosen:
                haystack = " ".join(c["text"] for c in checked)
                if _norm(chosen) not in _norm(haystack) and \
                        _norm(os.path.basename(chosen)) not in _norm(haystack):
                    record["errors"].append("current 的 value 未出现在引用原文中")
        if record["errors"]:
            record["verified"] = False
            report["invalid"] += 1
            report["errors"].extend(["%s: %s" % (identifier or "?", item)
                                     for item in record["errors"]])
        else:
            record["verified"] = True
            report["applied"] += 1
            if identifier in contract:
                result.setdefault("output_contract", {})[identifier] = value
                result["contract_gaps"] = [
                    gap for gap in (result.get("contract_gaps") or [])
                    if gap.get("field") != identifier
                ]
            result[identifier] = value
        report["entries"].append(record)
    # Invalid decisions make a complete claim unsafe.  They never disappear.
    if report["invalid"]:
        result.setdefault("uncertainty", []).append({
            "kind": "agent_decisions_invalid",
            "message": "有 %d 条 Agent 决策未通过引用核验，未被采用" % report["invalid"],
            "items": report["errors"][:50],
        })
        if result.get("status") in ("complete", "empty"):
            result["status"] = "partial"
            result["status_reason"] = ("Agent 决策有 %d 条未通过引用核验；"
                                       % report["invalid"] + result.get("status_reason", ""))
        result.setdefault("errors", []).extend(
            {"kind": "agent_decision", "message": item} for item in report["errors"][:50])
    result["agent_decisions"] = report
    if report["applied"]:
        report["status"] = "applied"
    elif report["invalid"]:
        report["status"] = "invalid"
    else:
        report["status"] = "empty"
    if report["applied"]:
        result.setdefault("uncertainty", []).append({
            "kind": "agent_decisions",
            "message": "Agent 已提交 %d 条带引用决策，引用全部通过核验" % report["applied"],
        })
    return report


def _compact(hits, limit=3):
    out = []
    for hit in (hits or [])[:limit]:
        if isinstance(hit, dict):
            out.append({k: hit.get(k) for k in
                        ("source", "target", "path", "line", "snippet",
                         "method", "sha256") if hit.get(k) is not None})
    return out


def _contract_evidence(result, contract):
    """Per-field evidence hints; no semantic conclusion is made here."""
    gaps = {gap.get("field"): gap for gap in (result.get("contract_gaps") or [])}
    metadata = result.get("metadata") or []
    evidence = {}
    for field, spec in (contract or {}).items():
        field = str(field)
        if field not in gaps:
            continue
        lower = field.casefold()
        hints = []
        if any(word in lower for word in ("current", "当前", "现行", "生效")) or lower == "current":
            hints.append({"kind": "current_candidates",
                          "items": result.get("current_version_candidates") or [],
                          "paths": result.get("current_version_candidate_paths") or []})
            hints.append({"kind": "admin_notes",
                          "items": (result.get("admin_notes") or [])[:6]})
        if any(word in lower for word in ("alias", "别名", "entity")):
            groups = []
            for group in (result.get("alias_candidates") or [])[:6]:
                groups.append({
                    "id": group.get("id"), "basis": group.get("basis"),
                    "confidence": group.get("confidence"), "note": group.get("note"),
                    "members": [member.get("relpath") for member in
                                (group.get("members") or [])[:8]],
                })
            hints.append({"kind": "alias_candidates", "items": groups})
        if any(word in lower for word in ("search", "query", "question", "检索", "问答", "问题")):
            queries = []
            for query in (result.get("auto_queries") or [])[:6]:
                queries.append({"query": query.get("query"),
                                "count": query.get("count"),
                                "hits": _compact(query.get("hits"), 3)})
            hints.append({"kind": "auto_queries", "items": queries})
        if any(word in lower for word in ("admin", "version", "说明", "版本说明", "交接")):
            hints.append({"kind": "admin_notes",
                          "items": (result.get("admin_notes") or [])[:8]})
        rows = []
        for row in metadata:
            if str(row.get("field", "")).casefold() == lower:
                rows.append({k: row.get(k) for k in
                             ("file", "field", "value", "status", "source",
                              "locator", "method") if row.get(k) is not None})
                if len(rows) >= 8:
                    break
        if rows:
            hints.append({"kind": "metadata_rows", "field": field, "items": rows})
        if not hints:
            hints.append({"kind": "no_direct_hint",
                          "hint": "可用 library_index.py --content 检索正文，或读取源文件；"
                                  "证据必须给出 path/line/text。"})
        evidence[field] = {
            "field": field,
            "spec": spec,
            "gap": gaps.get(field),
            "evidence": hints,
        }
    return evidence


def _decision_template(result, contract):
    gaps = result.get("contract_gaps") or []
    decisions = []
    for gap in gaps:
        field = gap.get("field")
        if not field or field in PROTECTED:
            continue
        lower = str(field).casefold()
        if any(word in lower for word in ("current", "当前", "现行")):
            kind = "current"
        elif any(word in lower for word in ("alias", "别名")):
            kind = "alias"
        else:
            kind = "answer"
        decisions.append({
            "id": field,
            "kind": kind,
            "value": None,
            "citations": [],
            "note": "填入 Agent 的结论与可核验引用",
        })
    return {
        "case_id": result.get("case_id"),
        "decisions": decisions,
        "note": "这是待填模板，不能原样提交；每条必须补 value 与 citations。",
    }


def build_draft(result, contract, work_dir, out_dir):
    """Evidence-backed draft decisions; never auto-detected as decisions.json."""
    decisions = []
    current = (result.get("current_version_candidates") or [])
    if current:
        candidate = current[0]
        path = candidate.get("path")
        note = candidate.get("note")
        line = candidate.get("line")
        evidence = candidate.get("evidence")
        field = next((key for key in (contract or {})
                      if str(key).casefold() in
                      ("current_version", "current", "active_version", "current_file")),
                     "current_version")
        if path and note and line and evidence:
            decisions.append({
                "id": field, "kind": "current", "value": path,
                "citations": [{"path": note, "line": line, "text": evidence}],
                "note": "由 Skill 生成的候选，需 Agent 核对原文后确认",
            })
    alias_field = next((key for key in (contract or {})
                        if str(key).casefold() in
                        ("alias_groups", "aliases", "alias", "alias_candidates")), None)
    groups = result.get("alias_candidates") or []
    csv_path = os.path.join(out_dir, "alias-candidates.csv")
    if alias_field and groups and os.path.isfile(csv_path):
        try:
            lines = Path(csv_path).read_text(encoding="utf-8-sig").splitlines()
            citations = []
            for index in range(len(groups)):
                line_no = index + 2
                if line_no <= len(lines):
                    citations.append({"path": "alias-candidates.csv", "line": line_no,
                                      "text": lines[line_no - 1][:1000]})
            if citations:
                decisions.append({
                    "id": alias_field, "kind": "alias", "value": groups,
                    "citations": citations,
                    "note": "由 Skill 生成的别名候选，需 Agent 判断是否采纳",
                })
        except (OSError, UnicodeDecodeError):
            pass
    return {
        "case_id": result.get("case_id"),
        "decisions": decisions,
        "note": "draft：必须由 Agent 核对/修改后另存为 decisions.json，不会自动生效。",
    }


def brief(result, contract, work_dir, out_dir):
    """A compact hand-off the Agent can read before writing decisions.json."""
    template_path = os.path.join(work_dir, "decisions.template.json")
    draft_path = os.path.join(work_dir, "decisions.draft.json")
    return {
        "case_id": result.get("case_id"),
        "status": result.get("status"),
        "workflow": [
            "1. 读 task.md、case.json 与 result.json 的证据/候选。",
            "2. 判断当前稿、别名、检索/问答答案等语义问题；引用必须能在原文中核验。",
            "3. 写 work/decisions.json（可从 work/decisions.template.json 开始填写）。",
            "4. 重新运行 run_case.py（同一 out/work）；本 Skill 会自动检测决策文件。",
        ],
        "decision_file": os.path.join(work_dir, "decisions.json"),
        "decision_template": template_path,
        "decision_draft": draft_path,
        "next_action": {
            "read": os.path.join(out_dir, "agent-brief.json"),
            "template": template_path,
            "draft": draft_path,
            "write": os.path.join(work_dir, "decisions.json"),
            "then": "核对 draft/候选后写入 decisions.json，再重新运行 run_case.py；契约缺口仍存在时结果保持 partial。",
        },
        "output_contract": sorted((contract or {}).keys()),
        "contract_gaps": result.get("contract_gaps") or [],
        "contract_evidence": _contract_evidence(result, contract),
        "current_version": result.get("current_version"),
        "current_version_candidates": result.get("current_version_candidates") or [],
        "current_version_candidate_paths": result.get("current_version_candidate_paths") or [],
        "alias_candidates": result.get("alias_candidates") or [],
        "admin_notes": result.get("admin_notes") or [],
        "auto_queries": result.get("auto_queries") or [],
        "decision_schema": {
            "case_id": result.get("case_id"),
            "decisions": [{
                "id": "必须与 output_contract 字段同名；或用于记录内部判断",
                "kind": "answer | current | alias | review",
                "value": "Agent 的结论，类型按契约",
                "citations": [{"path": "源相对路径或 output/表名",
                               "line": "auto 或从 1 开始的行号",
                               "text": "原文中的连续文字"}],
                "note": "可选说明",
            }],
        },
        "citation_rules": [
            "citations 至少一条；每条 path/line/text 都会对实际文本核验。",
            "纯文本文件按源文件行号；docx/pptx/xlsx/PDF 按 work/fulltext/<sha256>.txt 的行号。",
            "也可引用 output/ 下生成的 metadata.csv、migration-table.csv 等表。",
            "current 的 value 路径必须出现在引用原文中；无法核验的决策不会进入结果。",
        ],
    }


def write_brief(result, contract, work_dir, out_dir):
    path = os.path.join(out_dir, "agent-brief.json")
    payload = brief(result, contract, work_dir, out_dir)
    Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
    template = _decision_template(result, contract)
    Path(os.path.join(work_dir, "decisions.template.json")).write_text(
        json.dumps(template, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    draft = build_draft(result, contract, work_dir, out_dir)
    Path(os.path.join(work_dir, "decisions.draft.json")).write_text(
        json.dumps(draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def check_cli(argv=None):
    """Validate a decisions file against an existing result without re-running."""
    import argparse
    parser = argparse.ArgumentParser(
        description="只校验 decisions.json 的引用，不重跑整个 Skill")
    parser.add_argument("--out", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    parser.add_argument("--decisions", default=None)
    args = parser.parse_args(argv)
    result_path = os.path.join(args.out, "result.json")
    if not os.path.isfile(result_path):
        print(json.dumps({"ok": False, "error": "result.json 不存在：%s" % result_path},
                         ensure_ascii=False))
        return 1
    try:
        result = json.loads(Path(result_path).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    decisions_path = args.decisions or os.path.join(args.work, "decisions.json")
    if not os.path.isfile(decisions_path):
        print(json.dumps({"ok": False, "error": "决策文件不存在：%s" % decisions_path},
                         ensure_ascii=False))
        return 1
    ingest_path = os.path.join(args.work, "ingest.json")
    ingested = []
    if os.path.isfile(ingest_path):
        try:
            ingested = json.loads(Path(ingest_path).read_text(encoding="utf-8-sig")).get("ingested") or []
        except (OSError, json.JSONDecodeError):
            ingested = []
    if not ingested:
        ingested = result.get("migration_table") or []
    contract = {key: None for key in (result.get("output_contract") or {})}
    report = apply(copy.deepcopy(result), decisions_path, args.out, args.work,
                   ingested, contract, result.get("case_id"))
    payload = {
        "ok": report["invalid"] == 0 and report["status"] != "invalid",
        "decisions": decisions_path,
        "status": report["status"],
        "applied": report["applied"],
        "invalid": report["invalid"],
        "entries": report["entries"],
        "errors": report["errors"],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(check_cli())
