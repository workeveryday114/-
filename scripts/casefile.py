"""Case discovery for the source-linked KB QA Skill.

The organizer's cases are not guaranteed to use one fixed JSON shape.  This
module accepts the documented names plus common aliases, and it never invents a
question, a file, a version relation or a metadata value.  Anything it cannot
resolve is reported as a gap.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from common import (
    as_list,
    collapse_ws,
    first_nonempty,
    normalize_text,
    read_json,
    relpath,
    unique,
    write_json,
)

CASE_NAMES = ("case.json", "input.json", "task.json")
QUESTION_KEYS = (
    "questions", "question", "queries", "query", "asks", "qas", "qa",
    "search_questions", "information_needs", "research_questions", "prompts",
    "user_questions", "answer_requests", "tasks", "information_requests",
)
CONTRACT_KEYS = (
    "output_contract", "outputContract", "contract", "output_schema",
    "result_schema", "result_contract", "required_output", "output",
    "result_format", "expected_fields", "output_fields",
)
MATERIAL_KEYS = (
    "materials", "material", "files", "file_list", "documents", "document",
    "library", "corpus", "sources", "source_files", "input_files", "inputs",
    "attachments", "resources", "records", "items", "paths", "data_files",
    "library_files", "corpus_files", "documents_list", "assets",
    "file_entries", "document_files", "library_entries",
)
ROOT_KEYS = (
    "library_root", "libraryRoot", "corpus_root", "corpusRoot", "root_dir",
    "rootDir", "input_dir", "inputDir", "data_dir", "dataDir", "materials_root",
    "library_path", "libraryPath", "base_dir", "baseDir", "corpus_dir",
)
ALIAS_KEYS = ("aliases", "alias", "alias_map", "aliasMap", "name_map", "nameMap",
              "renames", "renaming", "alternate_names", "alternateNames")
VERSION_NOTE_KEYS = ("version_notes", "versionNotes", "version_history", "versionHistory",
                     "revisions", "revision_history", "changelog", "change_log",
                     "history", "supersedes", "version_note")
METADATA_KEYS = ("catalog", "manifest", "metadata", "metadata_table", "document_metadata",
                 "documents", "records", "items", "library_index", "inventory")
PERMISSION_KEYS = ("permissions", "permission", "access", "access_control", "restricted",
                   "unreadable", "sensitivity", "confidential", "roles")
SUSPICIOUS = re.compile(
    r"(?:^|[-_. ])(?:answer|answers|gold|rubric|score|scores|expected|solution|"
    r"checker|verifier|judge|reference_answer|groundtruth|ground_truth)(?:[-_. ]|$)",
    re.I,
)
CONTROL_NAMES = {"case.json", "input.json", "task.json", "task.md", "config.json",
                 "challenge.json", "resources.yaml", "environment.yaml", "rubric.md",
                 "output_contract.json"}
SKIP_DIRS = {".git", "__pycache__", ".ipynb_checkpoints", "node_modules", ".venv",
             "venv", "__MACOSX", ".cache", ".pytest_cache"}
TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".csv", ".tsv", ".json", ".jsonl",
                 ".xml", ".html", ".htm", ".yaml", ".yml", ".rst", ".log", ".tex",
                 ".bib", ".ris", ".eml", ".srt", ".vtt"}
KNOWN_SUFFIXES = TEXT_SUFFIXES | {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx",
                                  ".ppt", ".odt", ".ods", ".png", ".jpg", ".jpeg",
                                  ".tif", ".tiff", ".bmp", ".gif", ".webp"}


class CaseError(ValueError):
    pass


def _norm_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


class Case:
    def __init__(self, path: str | os.PathLike):
        self.path = Path(path).expanduser().resolve()
        if not self.path.is_file():
            raise CaseError(f"case file not found: {self.path}")
        data = read_json(self.path)
        if not isinstance(data, dict):
            raise CaseError("case.json must contain a JSON object")
        self.raw = data
        self.root = self.path.parent
        self.data = self._unwrap(data)
        self.warnings: list[dict] = []
        self.case_id = self._case_id()
        self.contract = self._contract()
        self.library_root = self._library_root()
        self.questions = self._questions()
        self.aliases = self._aliases()
        self.metadata_records = self._metadata_records()
        self.permission_records = self._permission_records()
        self.declared_paths, self.declared_missing = self._declared_paths()
        self.scan_root = self.library_root
        self.scanned_files, self.directory_errors = self._scan(self.scan_root)
        self.files = self._merge_files()
        for item in self.files:
            item["policy_denied"] = self.policy_denied(item["rel_path"])
        self.version_notes = self._version_notes()
        self.excluded = [item for item in self.files if item.get("role") == "excluded"]
        self.documents = [item for item in self.files if item.get("role") != "excluded"]

    # ------------------------------------------------------------------
    # Loading and unwrapping

    @staticmethod
    def _unwrap(data: dict) -> dict:
        merged = dict(data)
        for key in ("input", "inputs", "case", "task", "parameters", "payload", "request"):
            value = data.get(key)
            if isinstance(value, dict):
                for nested_key, nested_value in value.items():
                    merged.setdefault(nested_key, nested_value)
        return merged

    def _case_id(self) -> str:
        for key in ("case_id", "caseId", "task_id", "taskId", "id", "uid"):
            value = self.data.get(key)
            if isinstance(value, (str, int)) and str(value).strip():
                return str(value).strip()
        return self.path.parent.name or "case"

    def _contract(self) -> Any:
        for key in CONTRACT_KEYS:
            if key in self.data and self.data[key] is not None:
                return self.data[key]
        for key in ("output", "result", "expected_output"):
            value = self.data.get(key)
            if isinstance(value, dict):
                for contract_key in CONTRACT_KEYS:
                    if contract_key in value:
                        return value[contract_key]
        return {}

    def _library_root(self) -> Path:
        for key in ROOT_KEYS:
            value = self.data.get(key)
            if isinstance(value, str) and value.strip():
                candidate = (self.root / value).resolve()
                if candidate.is_file():
                    candidate = candidate.parent
                if candidate.exists():
                    return candidate
                self.warnings.append({
                    "kind": "missing_library_root",
                    "detail": f"{key}={value!r} does not exist; scanning case directory",
                })
        for name in ("library", "corpus", "files", "documents", "data", "materials"):
            candidate = self.root / name
            if candidate.is_dir():
                return candidate.resolve()
        return self.root

    # ------------------------------------------------------------------
    # Questions

    def _questions(self) -> list[dict]:
        found: list[dict] = []
        seen: set[str] = set()

        def add(item: Any, pointer: str, parent_id: str = "") -> None:
            if item is None:
                return
            if isinstance(item, str):
                text = collapse_ws(item)
                if text:
                    found.append(self._question_record(text, pointer, parent_id))
                return
            if isinstance(item, dict):
                text = first_nonempty(
                    item.get("question"), item.get("question_text"), item.get("text"),
                    item.get("query"), item.get("q"), item.get("prompt"),
                    item.get("content"), item.get("description"), item.get("ask"),
                )
                if isinstance(text, str) and text.strip():
                    found.append(self._question_record(collapse_ws(text), pointer, parent_id, item))
                    return
                for key in QUESTION_KEYS:
                    if key in item and isinstance(item[key], (list, dict, str)):
                        add(item[key], f"{pointer}/{key}", parent_id)
                        return
                # A mapping of question ids to question text.
                for key, value in item.items():
                    if isinstance(value, (str, dict)) and not str(key).casefold().startswith("output"):
                        add(value, f"{pointer}/{key}", str(key))
                return
            if isinstance(item, list):
                for index, value in enumerate(item):
                    add(value, f"{pointer}/{index}", parent_id)

        for key in QUESTION_KEYS:
            if key in self.data and key not in CONTRACT_KEYS:
                add(self.data[key], f"/{key}")
        for wrapper_key in ("qa", "questions", "search", "information_need", "input"):
            wrapper = self.data.get(wrapper_key)
            if isinstance(wrapper, dict):
                for key in QUESTION_KEYS:
                    if key in wrapper:
                        add(wrapper[key], f"/{wrapper_key}/{key}")

        if not found:
            found.extend(self._questions_from_task())

        # Deterministic ids, de-duplicate identical question text.
        output: list[dict] = []
        for index, question in enumerate(found, start=1):
            text_key = question["question"].casefold()
            if text_key in seen:
                continue
            seen.add(text_key)
            if not question.get("question_id"):
                question["question_id"] = f"Q{index}"
            output.append(question)
        return output

    def _question_record(self, text: str, pointer: str, parent_id: str = "",
                         raw: dict | None = None) -> dict:
        raw = raw or {}
        qid = first_nonempty(
            raw.get("question_id"), raw.get("qid"), raw.get("id"), raw.get("key"),
            raw.get("name"), parent_id,
        )
        qid = str(qid).strip() if qid is not None else ""
        if not qid:
            qid = ""
        scope = first_nonempty(raw.get("scope"), raw.get("files"), raw.get("documents"),
                               raw.get("file_filter"), raw.get("version"))
        return {
            "question_id": qid,
            "question": text,
            "answer_type": collapse_ws(str(first_nonempty(
                raw.get("answer_type"), raw.get("type"), raw.get("format"),
                raw.get("expected"), raw.get("task_type"), "",
            ))).lower(),
            "scope": scope,
            "must_cite": bool(raw.get("must_cite", raw.get("require_citations", True))),
            "pointer": pointer,
            "raw": {key: value for key, value in raw.items()
                    if key not in ("raw", "content")} if raw else {},
        }

    def _questions_from_task(self) -> list[dict]:
        path = self.root / "task.md"
        if not path.is_file():
            path = self.root / "TASK.md"
        if not path.is_file():
            return []
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        questions: list[dict] = []
        # Prefer an explicit question section.
        sections = re.split(r"(?im)^(#{1,6})\s+", text)
        blocks = []
        if len(sections) > 1:
            for index in range(1, len(sections) - 1, 2):
                title = sections[index + 1].split("\n", 1)[0]
                body = sections[index + 1]
                blocks.append((title, body))
        for title, body in blocks:
            if not re.search(r"(?i)question|问题|查询|检索问题|information need", title):
                continue
            for line in body.splitlines():
                line = line.strip()
                if not line or line.startswith(("|", "#", "```")):
                    continue
                line = re.sub(r"^(?:[-*+]|\d+[.)])\s*", "", line).strip()
                if len(line) >= 6 and (line.endswith(("?", "？")) or re.search(
                        r"(?i)^(what|which|who|when|where|why|how|is|are|does|do|did|can|could|"
                        r"请|哪|什么|如何|是否|谁|何时|哪里)", line)):
                    questions.append(self._question_record(line, "/task.md"))
        if not questions:
            # Last resort: direct question marks outside boilerplate.
            for line in text.splitlines():
                line = line.strip()
                if len(line) < 8 or line.startswith(("|", "#", "```", "`")):
                    continue
                if line.endswith(("?", "？")) and not re.search(r"(?i)评分|score|rubric|示例|example", line):
                    questions.append(self._question_record(line, "/task.md"))
        # Only keep a handful of plausible questions; task boilerplate often has many.
        return questions[:12]

    # ------------------------------------------------------------------
    # Aliases / version notes / metadata / permissions

    def _aliases(self) -> dict[str, str]:
        value = None
        for key in ALIAS_KEYS:
            if key in self.data:
                value = self.data[key]
                break
        if value is None:
            for key in ("library", "corpus"):
                if isinstance(self.data.get(key), dict):
                    for alias_key in ALIAS_KEYS:
                        if alias_key in self.data[key]:
                            value = self.data[key][alias_key]
                            break
        output: dict[str, str] = {}
        if isinstance(value, dict):
            for alias, canonical in value.items():
                if isinstance(canonical, dict):
                    canonical = first_nonempty(canonical.get("canonical"), canonical.get("id"),
                                               canonical.get("path"), canonical.get("target"))
                if isinstance(canonical, (str, int)):
                    output[self._alias_key(str(alias))] = str(canonical)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    alias = first_nonempty(item.get("alias"), item.get("name"), item.get("from"),
                                           item.get("source"), item.get("label"))
                    canonical = first_nonempty(item.get("canonical"), item.get("target"),
                                               item.get("to"), item.get("doc_id"),
                                               item.get("path"), item.get("id"))
                    if alias is not None and canonical is not None:
                        output[self._alias_key(str(alias))] = str(canonical)
                elif isinstance(item, str):
                    for separator in ("=>", "->", "→", "=", "|"):
                        if separator in item:
                            alias, canonical = item.split(separator, 1)
                            output[self._alias_key(alias.strip())] = canonical.strip()
                            break
        return output

    @staticmethod
    def _alias_key(value: str) -> str:
        name = Path(value).name
        name = re.sub(r"\.[A-Za-z0-9]{1,6}$", "", name)
        return re.sub(r"[\s_\-]+", "", name.casefold())

    def _version_notes(self) -> list[dict]:
        notes: list[dict] = []
        # Structured version declarations are common in organizer manifests.
        structured = self.data.get("versions")
        if isinstance(structured, list):
            for index, item in enumerate(structured):
                if not isinstance(item, dict):
                    continue
                pieces = []
                for key in ("id", "chain_id", "family", "current", "latest", "status"):
                    if item.get(key) not in (None, ""):
                        pieces.append(f"{key}={item[key]}")
                members = item.get("members") or item.get("files") or item.get("documents")
                if members:
                    pieces.append("members=" + ", ".join(str(value) for value in as_list(members)))
                relations = item.get("relations") or item.get("supersedes") or item.get("replaces")
                if relations:
                    for relation in as_list(relations):
                        if isinstance(relation, dict):
                            newer = first_nonempty(relation.get("from"), relation.get("newer"),
                                                   relation.get("target"), relation.get("path"))
                            older = first_nonempty(relation.get("to"), relation.get("older"),
                                                   relation.get("source"), relation.get("supersedes"))
                            if newer and older:
                                pieces.append(f"{newer} supersedes {older}")
                        elif isinstance(relation, str):
                            pieces.append(relation)
                if pieces:
                    notes.append({"text": "\n".join(pieces), "source": f"/versions/{index}",
                                  "path": None, "raw": item})
        for key in VERSION_NOTE_KEYS:
            value = self.data.get(key)
            if value is None:
                continue
            if isinstance(value, str):
                notes.append({"text": value, "source": f"/{key}", "path": None})
            elif isinstance(value, list):
                for index, item in enumerate(value):
                    if isinstance(item, str):
                        notes.append({"text": item, "source": f"/{key}/{index}", "path": None})
                    elif isinstance(item, dict):
                        text = first_nonempty(item.get("text"), item.get("note"), item.get("description"),
                                              item.get("content"), item.get("summary"))
                        if text:
                            notes.append({"text": str(text), "source": f"/{key}/{index}", "path": None,
                                          "raw": item})
                        elif any(item.get(field) for field in ("file", "path", "filename")):
                            file_value = first_nonempty(item.get("file"), item.get("path"),
                                                        item.get("filename"))
                            version_value = first_nonempty(item.get("version"), item.get("revision"))
                            replaces = first_nonempty(item.get("replaces"), item.get("supersedes"))
                            pieces = [f"{file_value} version={version_value}"]
                            if replaces:
                                pieces.append(f"{file_value} supersedes {replaces}")
                            notes.append({"text": "\n".join(pieces), "source": f"/{key}/{index}",
                                          "path": None, "raw": item})
            elif isinstance(value, dict):
                text = first_nonempty(value.get("text"), value.get("note"), value.get("content"),
                                      value.get("summary"), value.get("description"))
                if text:
                    notes.append({"text": str(text), "source": f"/{key}", "path": None,
                                  "raw": value})
                else:
                    for sub_key, sub_value in value.items():
                        if isinstance(sub_value, str):
                            notes.append({"text": sub_value, "source": f"/{key}/{sub_key}",
                                          "path": None})
        # Read admin note files, but never guess their semantics.
        for item in self.files:
            if item.get("role") != "admin" or item.get("policy_denied") or item.get("symlink"):
                continue
            if not re.search(r"(?i)version|revision|history|change|alias|manifest|catalog|"
                             r"readme|notes?|索引|版本|说明|目录", item["name"]):
                continue
            if Path(item["name"]).suffix.lower() not in TEXT_SUFFIXES:
                continue
            try:
                if item["size"] > 200_000:
                    continue
                text = Path(item["abs_path"]).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            notes.append({"text": text, "source": item["rel_path"],
                          "path": item["rel_path"], "abs_path": item["abs_path"]})
        return notes

    def _metadata_records(self) -> list[dict]:
        records: list[dict] = []
        for key in METADATA_KEYS:
            value = self.data.get(key)
            if value is None:
                continue
            if isinstance(value, dict):
                # A single document record or a mapping of ids to records.
                if any(field in value for field in ("path", "file", "filename", "title", "doi", "authors")):
                    record = dict(value)
                    record["_source"] = f"/{key}"
                    records.append(record)
                else:
                    for sub_key, sub_value in value.items():
                        if isinstance(sub_value, dict):
                            record = dict(sub_value)
                            record.setdefault("id", str(sub_key))
                            record["_source"] = f"/{key}/"+str(sub_key).replace("~","~0").replace("/","~1")
                            records.append(record)
            elif isinstance(value, list):
                for index, item in enumerate(value):
                    if isinstance(item, dict):
                        record = dict(item)
                        record["_source"] = f"/{key}/{index}"
                        records.append(record)
        # De-duplicate by path/id/title.
        output = []
        seen = set()
        for record in records:
            key = (
                str(first_nonempty(record.get("path"), record.get("file"), record.get("filename"), "")),
                str(first_nonempty(record.get("id"), record.get("doc_id"), "")),
                str(first_nonempty(record.get("title"), "")).casefold(),
            )
            if key in seen:
                continue
            seen.add(key)
            output.append(record)
        return output

    def _permission_records(self) -> list[dict]:
        records: list[dict] = []
        for key in PERMISSION_KEYS:
            value = self.data.get(key)
            if value is None:
                continue
            if isinstance(value, dict):
                for sub_key, sub_value in value.items():
                    if isinstance(sub_value, dict):
                        record = dict(sub_value)
                        record.setdefault("path", sub_key)
                        records.append(record)
                    elif isinstance(sub_value, str):
                        records.append({"path": sub_key, "access": sub_value})
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, dict):
                        records.append(dict(item))
                    elif isinstance(item, str):
                        records.append({"path": item, "access": "restricted"})
        return records

    # ------------------------------------------------------------------
    # Material discovery and scanning

    def _declared_paths(self) -> tuple[list[dict], list[dict]]:
        output: list[dict] = []
        missing: list[dict] = []
        seen: set[str] = set()

        def add(value: Any, pointer: str, inherited: dict | None = None) -> None:
            inherited = inherited or {}
            if value is None:
                return
            if isinstance(value, str):
                text = value.strip()
                if not text or text.startswith(("http://", "https://", "data:")):
                    return
                candidate = Path(text)
                if not candidate.is_absolute():
                    candidate = self.root / candidate
                    if not candidate.exists():
                        # Organizer manifests often give paths relative to the
                        # library root rather than the case directory.
                        alternate = self.library_root / text
                        if alternate.exists():
                            candidate = alternate
                resolved = candidate.resolve()
                if resolved in seen:
                    return
                seen.add(resolved)
                if resolved.exists():
                    output.append({
                        "path": str(resolved),
                        "declared": True,
                        "pointer": pointer,
                        **{key: inherited[key] for key in ("id", "title", "version", "project", "role")
                           if key in inherited},
                    })
                else:
                    missing.append({"path": text, "pointer": pointer, "reason": "declared_path_missing",
                                    "expected_hash": inherited.get("sha256")})
                return
            if isinstance(value, list):
                for index, item in enumerate(value):
                    add(item, f"{pointer}/{index}", inherited)
                return
            if isinstance(value, dict):
                # A document record with a path: use the path and keep the record.
                path = first_nonempty(
                    value.get("path"), value.get("file"), value.get("file_path"),
                    value.get("relative_path"), value.get("local_path"), value.get("filename"),
                    value.get("name") if isinstance(value.get("name"), str) and
                    Path(str(value.get("name"))).suffix else None,
                )
                merged = {**inherited, **{key: value.get(key) for key in
                                          ("id", "title", "version", "project", "role", "sha256") if value.get(key)}}
                if isinstance(path, str) and path.strip():
                    add(path, pointer, merged)
                    return
                # A mapping of names to paths, or nested material lists.
                for sub_key, sub_value in value.items():
                    if sub_key in MATERIAL_KEYS or sub_key in ("library", "corpus", "files",
                                                               "documents", "materials", "paths"):
                        add(sub_value, f"{pointer}/{sub_key}", merged)
                return

        for key in MATERIAL_KEYS:
            if key in self.data:
                add(self.data[key], f"/{key}")
        for wrapper_key in ("input", "library", "corpus", "materials"):
            wrapper = self.data.get(wrapper_key)
            if isinstance(wrapper, dict):
                for key in MATERIAL_KEYS:
                    if key in wrapper:
                        add(wrapper[key], f"/{wrapper_key}/{key}")
        return output, missing

    def _scan(self, root: Path) -> tuple[list[dict], list[dict]]:
        files: list[dict] = []
        errors: list[dict] = []
        if not root.exists():
            return files, [{"path": str(root), "reason": "scan_root_missing"}]
        for current, dirnames, filenames in os.walk(root, topdown=True, followlinks=False,
                                                     onerror=lambda exc: errors.append({
                                                         "path": getattr(exc, "filename", str(root)),
                                                         "reason": f"walk_error:{exc}",
                                                     })):
            dirnames[:] = sorted(name for name in dirnames
                                 if name not in SKIP_DIRS and not name.startswith("."))
            for name in sorted(filenames):
                path = Path(current) / name
                try:
                    stat = path.lstat()
                except OSError as exc:
                    errors.append({"path": str(path), "reason": f"stat_error:{exc}"})
                    continue
                if path.is_symlink():
                    try:
                        target = os.readlink(path)
                    except OSError:
                        target = ""
                else:
                    target = ""
                files.append({
                    "abs_path": str(path if path.is_symlink() else path.resolve()),
                    "rel_path": relpath(path, self.root),
                    "name": name,
                    "size": stat.st_size,
                    "mtime": stat.st_mtime,
                    "mode": stat.st_mode,
                    "symlink": path.is_symlink(),
                    "symlink_target": target,
                })
        return files, errors

    def _merge_files(self) -> list[dict]:
        merged: dict[str, dict] = {}
        for item in self.scanned_files:
            merged[item["abs_path"]] = dict(item)
        for declaration in self.declared_paths:
            path = Path(declaration["path"])
            if path.is_dir():
                for current, dirnames, filenames in os.walk(path, followlinks=False):
                    dirnames[:] = sorted(name for name in dirnames
                                         if name not in SKIP_DIRS and not name.startswith("."))
                    for name in sorted(filenames):
                        child = Path(current) / name
                        if str(child.resolve()) in merged:
                            continue
                        try:
                            stat = child.lstat()
                        except OSError:
                            continue
                        merged[str(child if child.is_symlink() else child.resolve())] = {
                            "abs_path": str(child if child.is_symlink() else child.resolve()),
                            "rel_path": relpath(child, self.root),
                            "name": name,
                            "size": stat.st_size,
                            "mtime": stat.st_mtime,
                            "mode": stat.st_mode,
                            "symlink": child.is_symlink(),
                            "symlink_target": os.readlink(child) if child.is_symlink() else "",
                        }
                continue
            if not path.is_file():
                continue
            if str(path) not in merged:
                try:
                    stat = path.stat()
                except OSError:
                    continue
                merged[str(path)] = {
                    "abs_path": str(path),
                    "rel_path": relpath(path, self.root),
                    "name": path.name,
                    "size": stat.st_size,
                    "mtime": stat.st_mtime,
                    "mode": stat.st_mode,
                    "symlink": path.is_symlink(),
                    "symlink_target": os.readlink(path) if path.is_symlink() else "",
                }
            merged[str(path)].update({
                "declared": True,
                "declared_pointer": declaration.get("pointer"),
                "declared_id": declaration.get("id"),
                "declared_title": declaration.get("title"),
                "declared_version": declaration.get("version"),
            })
        output = []
        for item in sorted(merged.values(), key=lambda row: row["rel_path"].casefold()):
            item["role"] = self._role(item)
            item["excluded"] = item["role"] == "excluded"
            item["exclusion_reason"] = None
            if item["excluded"]:
                item["exclusion_reason"] = "suspicious_answer_or_grading_file"
            elif item["role"] == "control":
                item["exclusion_reason"] = "case_control_file"
            output.append(item)
        return output

    def _role(self, item: dict) -> str:
        name = item["name"]
        lowered = name.casefold()
        if name in CONTROL_NAMES or lowered in {"task.md", "rubric.md"}:
            return "control"
        if SUSPICIOUS.search(name):
            return "excluded"
        if re.search(r"(?i)alias|version[-_ ]?notes?|version[-_ ]?history|release[-_ ]?notes?|"
                     r"changelog|change[-_]?log|manifest|catalog|metadata|readme|"
                     r"permission|access|index|版本说明|版本记录|别名|权限|清单|目录|索引",
                     lowered):
            return "admin"
        return "document"

    # ------------------------------------------------------------------
    # Convenience

    def question_list(self) -> list[dict]:
        return self.questions

    def policy_denied(self, path):
        def norm(value):
            return str(value).replace(chr(92), "/").casefold().removeprefix("./").removeprefix("/input/").strip("/")
        path = "/" + norm(path) + "/"
        for rule in self.permission_records:
            key = next((rule[k] for k in ("path", "file", "name", "document") if rule.get(k)), "")
            if not key or "/" + norm(key) + "/" not in path:
                continue
            access = " ".join(str(rule.get(k, "")) for k in
                              ("access", "permission", "status", "scope", "sensitivity"))
            if rule.get("readable") is False or rule.get("restricted") is True or re.search(
                    r"(?i)\b(restricted|denied|embargo|confidential|private|forbidden)\b|受限|禁止|保密|机密", access):
                return True
        return False

    def material_files(self) -> list[dict]:
        return [item for item in self.files if item["role"] != "excluded" and not item["policy_denied"]]

    def included_files(self) -> list[dict]:
        return [item for item in self.files if item["role"] in ("document", "admin")]

    def summary(self) -> dict:
        return {
            "case_id": self.case_id,
            "case_path": str(self.path),
            "root": str(self.root),
            "library_root": str(self.library_root),
            "questions": len(self.questions),
            "files": len(self.files),
            "documents": len(self.documents),
            "excluded": len(self.excluded),
            "declared_missing": len(self.declared_missing),
            "directory_errors": len(self.directory_errors),
            "warnings": self.warnings,
        }

    def dump_debug(self, path: str | os.PathLike) -> None:
        write_json(path, {
            "summary": self.summary(),
            "questions": self.questions,
            "aliases": self.aliases,
            "version_notes": [{key: value for key, value in note.items() if key != "text"}
                              | {"chars": len(note.get("text", ""))}
                              for note in self.version_notes],
            "metadata_records": self.metadata_records,
            "permission_records": self.permission_records,
            "declared_missing": self.declared_missing,
            "directory_errors": self.directory_errors,
            "files": self.files,
        })


def locate_case(explicit: str | None = None) -> Path:
    if explicit:
        path = Path(explicit).expanduser()
        if path.is_file():
            return path.resolve()
        if path.is_dir():
            for name in CASE_NAMES:
                candidate = path / name
                if candidate.is_file():
                    return candidate.resolve()
        raise CaseError(f"case file not found: {explicit}")
    for candidate in (Path("/input/case.json"), Path("/app/input/case.json"),
                      Path("case.json"), Path("input/case.json")):
        if candidate.is_file():
            return candidate.resolve()
    raise CaseError("case.json not found (looked in /input, /app/input and the current directory)")


def load_case(path: str | None = None) -> Case:
    return Case(locate_case(path))
