"""Ground Agent instructions in source text. No executable expressions in plans."""
import csv
import library_index
import hashlib
import re
import json
from pathlib import Path

from policy import LEVEL_TOKENS, ext_class
from lib_core import ext_of, sanitize_component

OPS = {"alias": {"value"}, "index": set(), "query": {"field", "value"}, "search": {"value"}, "review": {"verdict", "conclusion", "citations"}, "layout": {"levels"}, "inventory": set(), "missing": {"field"},
       "require": {"field"}, "find": {"field", "value"}, "pending": {"reason"},
       "lookup": {"path"}, "current": {"path", "note", "evidence"}}


def ensure(ok, message):
    if not ok:
        raise ValueError(message)


def read_plan(filename, case_path, case):
    if not filename:
        return None
    plan = json.loads(Path(filename).read_text(encoding="utf-8-sig"))
    ensure(isinstance(plan, dict) and set(plan) == {"case_id", "tasks"}, "需要 case_id 和 tasks")
    ensure(str(plan["case_id"]) == str(case.get("case_id") or case.get("id")
                                      or case.get("task_id") or "unknown-case"), "案例标识不符")
    tasks = plan["tasks"]
    ensure(isinstance(tasks, list) and tasks, "任务列表为空")
    seen = set()
    sources = {}
    for t in tasks:
        ensure(isinstance(t, dict) and isinstance(t.get("op"), str) and t["op"] in OPS,
               "未知操作，请使用 pending 标注未支持的要求")
        op = t["op"]
        ensure(set(t) == {"id", "op", "source", "quote"} | OPS[op], "任务字段不完整或多余")
        for k, v in t.items():
            if k not in ("levels", "citations"):
                ensure(isinstance(v, str) and v.strip(), k + " 应为非空字符串")
        ensure(t["id"] not in seen, "重复任务编号")
        seen.add(t["id"])
        if op == "review":
            ensure(t["verdict"] in ("supported", "insufficient", "conflicting"), "未知核查结论")
            refs = t["citations"]
            ensure(isinstance(refs, list) and refs, "至少一处核查证据")
            for ref in refs:
                ensure(isinstance(ref, dict) and set(ref) == {"path", "line", "text"}
                       and (ref["line"] == "auto" or (type(ref["line"]) is int and ref["line"] > 0))
                       and all(isinstance(ref[k], str) and ref[k].strip() for k in ("path", "text")),
                       "引文应包含 path、正整数或 auto 的 line 和 text")
        if op == "layout":
            if isinstance(t["levels"], list) and "project_id" in t["levels"]:
                t["levels"] = ["project" if v == "project_id" else v for v in t["levels"]]
            levels = t["levels"]
            ensure(isinstance(levels, list) and levels and all(x in LEVEL_TOKENS for x in levels)
                   and len(set(levels)) == len(levels), "目录层级非法")
        source = t["source"]
        ensure(source in ("task.md", "case.json"), "来源必须是题面或案例")
        if source not in sources:
            src = Path(case_path) if source == "case.json" else Path(case_path).with_name(source)
            sources[source] = src.read_text(encoding="utf-8-sig")
        text = sources[source]
        pos = text.find(t["quote"])
        ensure(pos >= 0, t["id"] + " 引文未在 " + source + " 找到，检查 source 与原文，题面指令通常引用 task.md")
        t["line"] = text.count("\n", 0, pos) + 1
    ensure(sum(t["op"] == "layout" for t in tasks) <= 1, "只能指定一套目录规则")
    if Path(case_path).with_name("task.md").is_file():
        ensure("task.md" in sources, "存在 task.md，计划须引用其中的要求")
    plan["sources"] = {k: hashlib.sha256(v.encode()).hexdigest() for k, v in sources.items()}
    return plan


def levels(plan):
    return next((t["levels"] for t in (plan or {}).get("tasks", []) if t["op"] == "layout"), None)


def current_reference(text, path, quote):
    """Reject negative or ambiguous clauses even when the quote omits a negation."""
    if path not in quote or text.count(quote) != 1 or "\n" in quote:
        return None
    start = text.index(quote)
    line = text.count("\n", 0, start) + 1
    sentence = text.split("\n")[line-1]
    # Mask the path before splitting, so a punctuation mark in a filename is harmless.
    clauses = [x for x in re.split(r"[，,。；;！？!?]",sentence.replace(path,"<FILE>")) if "<FILE>" in x]
    if len(clauses) != 1:
        return None
    negative = r"撤回|撤销|撤稿|作废|停用|废弃|弃用|失效|已被替代|不要|不得|禁止|勿用|不用|不再|不是|并非|误传|旧稿|旧版|待确认|尚未|未核准|暂缓|\b(?:not|never|retracted|withdrawn|obsolete|superseded|deprecated|revoked|invalid)\b"
    if re.search(negative,clauses[0],re.I):
        return None
    return line


def evaluate(plan, out, policy):
    """Replay against the delivered tables, including rows omitted from result.json."""
    def rows(name):
        with (Path(out) / name).open(encoding="utf-8-sig", newline="") as fp:
            return list(csv.DictReader(fp))
    files = {r["source_relpath"]: r for r in rows("migration-table.csv")}
    fields = {(r["file"], r["field"]): r for r in rows("metadata.csv")}
    results = {}
    for t in plan["tasks"]:
        op = t["op"]
        ok, detail, hits = True, "", []
        if op == "pending":
            ok, detail = False, t["reason"]
        elif op == "review":
            root = (Path(out) / "library").resolve()
            checked = []
            hint = ""
            for ref in t["citations"]:
                row = files.get(ref["path"])
                if not row:
                    ok = False
                    break
                path = (root / row["target_relpath"]).resolve()
                try:
                    ensure(root in path.parents and path.is_file()
                           and path.stat().st_size <= 2_000_000, "证据范围")
                    data = path.read_bytes()
                    digest = hashlib.sha256(data).hexdigest()
                    lines = data.decode("utf-8-sig").splitlines()
                    ensure(digest == row["source_sha256"] == row["target_sha256"], "摘要不符")
                    if ref["line"] == "auto":
                        positions = [i for i,line in enumerate(lines,1) if ref["text"] in line]
                        if len(positions)!=1:
                            hint = "；多行含该引文，请明确指定行号" if positions else "；原文件无此连续引文"
                            ok = False
                            break
                        checked.append(dict(ref, line=positions[0], method="unique_line", sha256=digest))
                        continue
                    if ref["line"] > len(lines) or ref["text"] not in lines[ref["line"]-1]:
                        positions = [i for i,line in enumerate(lines,1) if ref["text"] in line]
                        if len(positions)==1:
                            hint = "；引文唯一命中第 %d 行，请复核 line" % positions[0]
                        elif positions:
                            hint = "；引文在多行出现，请核对上下文 " + str(positions[:8])
                        else:
                            hint = "；原文件无此连续引文"
                        ok = False
                        break
                except (OSError, ValueError, IndexError):
                    ok = False
                    break
                checked.append(dict(ref, sha256=digest))
            if ok:
                detail = "已核对来源哈希、行号和原文，语义由 Agent 判读"
                hits.append(dict(verdict=t["verdict"], conclusion=t["conclusion"], citations=checked))
            else:
                detail = "核查依据无法验证：" + ref["path"] + "#" + str(ref["line"]) + hint
        elif op == "index":
            ok = bool(files) and library_index.verify(out, files)
            hits = [{"path":"library.sqlite", "files":len(files)}]
            detail = "按每条原始路径查回目标及内容摘要"
        elif op == "search":
            hits = library_index.search_content(out, t["value"])
            ok = bool(files) and (Path(out) / "library.sqlite").is_file()
            detail = ("全文检索命中 %d 处（含原文行号与片段）" % len(hits)
                      if hits else "全文检索未命中；已记录检索范围，不能据此断言资料不存在")
        elif op in ("alias", "query"):
            hits = library_index.search(out, t["value"], t.get("field"))
            if op == "alias":
                ok = len(hits) == 1
                detail = "唯一命中" if ok else "未命中或存在多个候选，禁止自动选取"
            else:
                ok = t["field"] in policy["metadata"]["fields"] and all(h["state"] == "filled" for h in hits)
                detail = "检索已入库字段的规范化精确值，冲突项需复核"
        elif op == "inventory":
            ok = bool(files) and all(r["source_sha256"] == r["target_sha256"]
                                     and r["source_sha256"] for r in files.values())
            detail = "迁移表中 %d 条记录，未处理项另见 unprocessed.csv" % len(files)
        elif op == "layout":
            ok = policy["library"]["levels"] == t["levels"] and bool(files)
            for path, row in files.items():
                parts = row["target_relpath"].split("/")[:-1]
                if len(parts) != len(t["levels"]):
                    ok = False
                    continue
                for key, part in zip(t["levels"], parts):
                    field = "project_id" if key == "project" else key
                    expected = {"category": row["category"], "ext_class": ext_class(ext_of(path)),
                                "hash4": row["source_sha256"][:4]}.get(key)
                    if key in ("year", "project", "doc_type"):
                        meta = fields.get((path, field), {})
                        if meta.get("status") != "filled":
                            hits.append({"file": path, "unconfirmed": field, "folder": part})
                        expected = meta.get("value")
                    if expected and sanitize_component(expected) != part:
                        hits.append({"file": path, "expected": expected, "folder": part})
            ok = ok and not hits
            detail = "实际规则 " + "/".join(policy["library"]["levels"])
        elif op in ("lookup", "current"):
            row = files.get(t["path"])
            ok = bool(row)
            if row:
                hits.append({"file": t["path"], "target": row["target_relpath"],
                             "sha256": row["target_sha256"]})
            else:
                detail = "未找到精确来源路径"
            if op == "current" and ok:
                note = files.get(t["note"])
                ok = False
                detail = "引用须唯一且明确肯定，检查否定词、目标路径和说明原文"
                if note:
                    root = (Path(out) / "library").resolve()
                    p = (root / note["target_relpath"]).resolve()
                    if root in p.parents and p.is_file() and p.stat().st_size <= 2_000_000:
                        try:
                            text = p.read_text(encoding="utf-8-sig")
                        except (UnicodeError, OSError):
                            text = ""
                        line = current_reference(text,t["path"],t["evidence"])
                        if line is not None and t["note"] != t["path"]:
                            hits[0].update(note=t["note"], line=line,
                                           evidence=t["evidence"])
                            ok, detail = True, "Agent 判读，程序仅核对原文和文件，未改写推断版本链"
        else:
            field = t["field"]
            ok = field in policy["metadata"]["fields"] and bool(files)
            if not ok:
                detail = "字段未声明或没有入库文件"
            for path in files:
                r = fields.get((path, field), {})
                state = r.get("status", "unknown")
                if op == "find":
                    if state == "conflict":
                        ok, detail = False, "存在字段冲突，需复核"
                    if state != "filled" or r["value"].casefold() != t["value"].casefold():
                        continue
                elif state == "filled":
                    continue
                elif op == "require" or state != "missing":
                    ok = False
                hits.append({"file": path, "status": state, "value": r.get("value"),
                             "locator": r.get("locator")})
        results[t["id"]] = {"ok": ok, "detail": detail, "matches": hits}
    return results
