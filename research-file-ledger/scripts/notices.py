#!/usr/bin/env python3
"""Read administrative version notes and record what they actually say.

The helper is deliberately conservative: it only reports what a short clause
states (about, retired, or replaced files) and never invents a version chain.
Every finding keeps the note path, line number and original sentence.
"""

from __future__ import annotations

import re
import unicodedata

RETIRED = re.compile(
    r"撤回|撤销|撤稿|作废|停用|废弃|弃用|失效|旧稿|旧版|不再使用|已被替代|"
    r"retracted|withdrawn|obsolete|superseded|deprecated|retired|not current",
    re.I)
CURRENT = re.compile(
    r"当前|现行|生效|最新|正式|采用|使用|为准|"
    r"current|active|in use|use\s+the\s+|final version", re.I)
REPLACE = re.compile(r"取代|替代|替换|改为|更正为|supersedes?|replaces?|superseded by", re.I)
CLAUSE_SPLIT = re.compile(r"[，,。；;！？!?]")

_TITLE_HINT = re.compile(r"(?:note|notes|readme|version|change|交接|说明|备注|版本|变更|记录)", re.I)


def _normalise(text):
    return unicodedata.normalize("NFC", str(text)).casefold()


def _tokens(source):
    name = source.rsplit("/", 1)[-1]
    stem, dot, ext = name.rpartition(".")
    tokens = {name.casefold()}
    if dot and len(stem) >= 3:
        tokens.add(stem.casefold())
        for part in re.split(r"[_\-.\s]+", stem):
            if (len(part) >= 3 and not part.isdigit()) or re.fullmatch(r"v\d{1,3}", part, re.I):
                tokens.add(part.casefold())
    return {token for token in tokens if len(token) >= 3}


def _mentioned(clause, files):
    """Return known file paths whose basename/stem appears in the clause."""
    folded = _normalise(clause)
    present = []
    for source, tokens in files.items():
        for token in tokens:
            if token in folded:
                present.append((len(token), source))
    if not present:
        return []
    longest = max(length for length, _source in present)
    return sorted({source for length, source in present if length == longest})


def analyse(content_rows, ingested, limit=2000):
    """Return structured findings from note-like text files."""
    files = {}
    for item in ingested or []:
        source = item.get("source_relpath")
        if source:
            files[source] = _tokens(source)
    notes = []
    current_hits = []
    retired_hits = []
    replacements = []
    for row in content_rows or []:
        source = row.get("source") or ""
        text = row.get("text") or ""
        if row.get("status") != "extracted" or not text:
            continue
        basename = source.rsplit("/", 1)[-1]
        if not _TITLE_HINT.search(basename):
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if number > limit:
                break
            stripped = line.strip()
            if not stripped:
                continue
            for clause in CLAUSE_SPLIT.split(stripped):
                clause = clause.strip()
                if not clause:
                    continue
                mentioned = _mentioned(clause, files)
                if not mentioned:
                    continue
                current = bool(CURRENT.search(clause)) and not bool(RETIRED.search(clause))
                retired = bool(RETIRED.search(clause))
                replaced = bool(REPLACE.search(clause))
                entry = None
                if current:
                    entry = {"kind": "current", "files": mentioned}
                    current_hits.extend(mentioned)
                elif retired:
                    entry = {"kind": "retired", "files": mentioned}
                    retired_hits.extend(mentioned)
                elif replaced and len(mentioned) >= 2:
                    entry = {"kind": "replaced", "files": mentioned}
                    for old in mentioned:
                        for new in mentioned:
                            if old != new:
                                replacements.append((old, new))
                if entry:
                    entry.update({"note": source, "line": number,
                                  "text": stripped[:500],
                                  "confidence": 0.65})
                    notes.append(entry)
    current_set = sorted(set(current_hits))
    retired_set = sorted(set(retired_hits))
    conflict = len(current_set) > 1
    current = None
    if len(current_set) == 1 and not conflict:
        chosen = current_set[0]
        evidence = next((item for item in notes
                         if item["kind"] == "current" and chosen in item["files"]), None)
        if evidence:
            current = {"path": chosen, "note": evidence["note"],
                       "line": evidence["line"], "evidence": evidence["text"]}
    return {
        "notes": notes,
        "current": current,
        "current_candidates": current_set,
        "retired": retired_set,
        "replacements": [{"from": old, "to": new} for old, new in replacements],
        "conflict": conflict,
        "message": ("当前稿说明不唯一：%s" % "、".join(current_set)) if conflict else None,
    }
