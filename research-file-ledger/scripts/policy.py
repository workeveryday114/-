#!/usr/bin/env python3
"""Policy loading, validation and defaults.

The policy file is the "约定" side of the task: directory layout, naming rule,
field dictionary, limits, retention and access scope.  A case may ship its own
policy; when it does not, the built-in default below is used and the run is
explicitly marked as "default policy" in the uncertainty block — the Skill
never pretends that a case supplied rules it never supplied.
"""

from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path

from lib_core import as_list, deep_get, json_read

LEVEL_TOKENS = ("category", "ext_class", "year", "doc_type", "project", "hash4")
FIELD_TYPES = ("string", "integer", "enum", "date")
SOURCE_KINDS = ("filename", "companion", "embedded", "manual", "system")

DEFAULT_POLICY = {
    "policy_version": "1.0",
    "policy_name": "builtin-default",
    "library": {
        "root": "library",
        "levels": ["category", "ext_class"],
        "defaults": {
            "category": "other",
            "ext_class": "noext",
            "year": "unknown",
            "doc_type": "unknown",
            "project": "unknown",
        },
    },
    "categories": {
        "documents": [".pdf", ".docx", ".doc", ".odt", ".rtf", ".md", ".txt",
                      ".tex", ".epub"],
        "spreadsheets": [".xlsx", ".xls", ".csv", ".tsv", ".ods"],
        "data": [".json", ".jsonl", ".xml", ".yaml", ".yml", ".parquet", ".h5",
                 ".hdf5", ".nc", ".dat", ".pkl", ".npy", ".npz", ".sqlite", ".db"],
        "images": [".png", ".jpg", ".jpeg", ".gif", ".tif", ".tiff", ".bmp",
                   ".svg", ".webp"],
        "raw_instrument": [".raw", ".wiff", ".d", ".mzml", ".fcs", ".bdf",
                           ".edf", ".tia", ".spc", ".jdx"],
        "archives": [".zip", ".tar", ".tar.gz", ".tgz", ".gz", ".7z", ".rar",
                     ".bz2", ".xz"],
        "code": [".py", ".ipynb", ".r", ".m", ".sh", ".jl", ".c", ".cpp"],
        "slides": [".pptx", ".ppt", ".key", ".odp"],
        "media": [".mp4", ".mov", ".avi", ".wav", ".mp3", ".flac", ".m4a"],
    },
    "naming": {
        "pattern": "{stem}{ext}",
        "max_component_bytes": 180,
        "collision": "suffix",
        "suffix_format": "__c{index}",
    },
    "limits": {
        "max_file_bytes": 5 * 1024 ** 3,
        "max_depth": 16,
        "deep_action": "ingest",
        "max_scan_depth": 48,
        "max_path_bytes": 240,
        "hash_oversize_max_bytes": 8 * 1024 ** 3,
        "max_archive_members": 10000,
        "max_archive_uncompressed": 2 * 1024 ** 3,
    },
    "scan": {
        "exclude_names": [".DS_Store", "Thumbs.db", "desktop.ini"],
        "exclude_globs": ["~$*", ".~lock.*"],
        "exclude_dirs": [".git", "__pycache__", ".ipynb_checkpoints"],
        "record_excluded": True,
        "follow_symlinks": False,
    },
    "archives": {
        "mode": "as_is",
        "expand": False,
        "expand_max_files": 2000,
        "expand_max_bytes": 512 * 1024 ** 2,
        "expand_max_depth": 6,
    },
    "metadata": {
        "priority": ["manual", "companion", "embedded", "filename"],
        "allowed_sources": ["filename", "companion", "embedded", "manual"],
        "embedded": ["docx_core", "pdf_info"],
        "overrides": "overrides.json",
        "missing_policy": "leave_empty_with_reason",
        "companion_tables": [
            {
                "id": "sidecar-metadata",
                "glob": ["metadata.csv", "*_metadata.csv", "元数据.csv",
                         "*元数据*.csv"],
                "key_columns": ["文件名", "file", "filename", "文件", "path"],
                "scope": "same_dir",
                "map": {
                    "project_id": ["项目编号", "project_id", "项目号"],
                    "year": ["年份", "year"],
                    "instrument": ["仪器型号", "instrument", "仪器"],
                    "data_type": ["数据类型", "data_type", "类型"],
                    "authors": ["作者", "authors", "负责人"],
                    "doi": ["DOI", "doi"],
                    "sample_id": ["样品编号", "sample_id", "样品号"],
                },
            }
        ],
        "fields": {
            "project_id": {
                "type": "string",
                "description": "项目/课题编号，用于跨目录聚合同一课题的材料",
                "sources": ["filename", "companion", "manual"],
                "patterns": [
                    {"id": "project-P", "regex": r"(?:^|[_\-.\s])(P\d{3,6})(?:[_\-.\s]|$)",
                     "group": 1},
                ],
                "max_len": 40,
            },
            "year": {
                "type": "integer",
                "description": "材料所属年份（实验年/发表年），不做发布日期推断",
                "sources": ["filename", "companion", "manual"],
                "patterns": [
                    {"id": "year-4digit", "regex": r"(?<![Pp\d])((?:19|20)\d{2})(?!\d)",
                     "group": 1},
                ],
                "range": [1900, 2100],
            },
            "doc_type": {
                "type": "enum",
                "description": "文档类型，只能来自声明的关键词表或伴随表",
                "sources": ["filename", "companion", "manual"],
                "enum": ["report", "data", "paper", "protocol", "slides", "manual",
                         "figure", "supplement", "note", "other"],
                "keyword_map": {
                    "report": ["报告", "report", "结题", "总结"],
                    "data": ["数据", "data", "测量", "measurement"],
                    "paper": ["论文", "paper", "manuscript", "投稿"],
                    "protocol": ["方案", "protocol", "SOP", "流程"],
                    "slides": ["幻灯片", "slides", "汇报", "ppt"],
                    "manual": ["手册", "manual", "说明书"],
                    "figure": ["图", "figure", "fig"],
                    "supplement": ["补充", "supplement", "附录"],
                    "note": ["笔记", "note", "记录"],
                },
            },
            "instrument": {
                "type": "string",
                "description": "仪器型号，仅从伴随表或内嵌属性取，不从文件名猜",
                "sources": ["companion", "embedded", "manual"],
                "patterns": [],
                "max_len": 80,
            },
            "data_type": {
                "type": "string",
                "description": "数据类型（光谱/色谱/问卷/测序等），来自伴随表",
                "sources": ["companion", "manual"],
                "max_len": 60,
            },
            "authors": {
                "type": "string",
                "description": "作者/负责人，来自伴随表或 docx/pdf 内嵌属性",
                "sources": ["companion", "embedded", "manual"],
                "max_len": 200,
            },
            "title": {
                "type": "string",
                "description": "标题，来自伴随表或文档内嵌属性",
                "sources": ["companion", "embedded", "manual"],
                "max_len": 300,
            },
            "doi": {
                "type": "string",
                "description": "DOI，来自伴随表或正文/属性，用于跨版本身份判定",
                "sources": ["companion", "embedded", "manual"],
                "patterns": [
                    {"id": "doi-10", "regex": r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)",
                     "group": 1},
                ],
                "max_len": 120,
            },
            "sample_id": {
                "type": "string",
                "description": "样品编号，来自伴随表",
                "sources": ["companion", "manual"],
                "max_len": 60,
            },
        },
        "filename_rules": [
            {"id": "rule-project", "field": "project_id", "pattern": "project-P",
             "priority": 10},
            {"id": "rule-year", "field": "year", "pattern": "year-4digit",
             "priority": 20},
            {"id": "rule-doctype", "field": "doc_type", "keyword_map": True,
             "priority": 30},
        ],
    },
    "content": {
        "enabled": True,
        "max_chars": 2_000_000,
        "max_file_bytes": 200 * 1024 ** 2,
        "pdf_timeout": 90,
        "search_limit": 50,
    },
    "dedup": {
        "canonical": "original_then_shallowest_then_oldest",
    },
    "versions": {
        "identity_fields": ["doi"],
        "order": ["version_token", "mtime", "sha256"],
        "diff_text_max_bytes": 4 * 1024 ** 2,
        "token_patterns": [
            r"(?i)(?:^|[_\-\s])v(?:er)?\.?\s*(\d{1,3})(?:$|[_\-\s])",
            r"(?i)(?:^|[_\-\s])rev(?:ision)?\.?\s*(\d{1,3})(?:$|[_\-\s])",
            r"第\s*(\d{1,3})\s*版",
            r"(?i)(?:^|[_\-\s])final\s*(\d{1,3})?(?:$|[_\-\s])",
            r"(?i)(?:^|[_\-\s])draft\s*(\d{1,3})?(?:$|[_\-\s])",
        ],
        "min_confidence": 0.5,
    },
    "archive": {
        "format": "tar.gz",
        "name_pattern": "library-snapshot-{fingerprint8}.tar.gz",
        "compresslevel": 9,
    },
    "retention": {
        "default_years": 10,
        "by_category": {
            "raw_instrument": 15, "data": 15, "documents": 10,
            "spreadsheets": 10, "archives": 10, "images": 5,
            "slides": 5, "code": 5, "media": 5, "other": 5,
        },
    },
    "access": {
        "default_scope": "project-members",
        "scopes": {
            "public": "可公开（已发表材料的非敏感部分）",
            "project-members": "项目组成员可读",
            "pi-only": "仅 PI 可读",
            "restricted-raw": "原始数据，仅授权分析人员可读",
        },
        "by_category": {
            "raw_instrument": "restricted-raw",
            "data": "project-members",
            "documents": "project-members",
            "spreadsheets": "project-members",
            "archives": "pi-only",
            "images": "project-members",
            "slides": "project-members",
            "code": "project-members",
            "media": "project-members",
            "other": "project-members",
        },
    },
    "permissions": {
        "apply": True,
        "file_mode": "0444",
        "dir_mode": "0755",
        "preserve_mtime": True,
    },
}


def deep_merge(base, override):
    """Merge override into a copy of base; lists are replaced, not appended."""
    if not isinstance(base, dict) or not isinstance(override, dict):
        return copy.deepcopy(override)
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


FRAGMENT_ALIASES = {
    "directory": "library", "layout": "library", "organization": "library",
    "directories": "library", "tree": "library",
    "naming_rules": "naming", "file_naming": "naming",
    "field_dictionary": "metadata", "metadata_schema": "metadata",
    "metadata_rules": "metadata", "fields": "metadata",
    "retention_policy": "retention", "keep_years": "retention",
    "access_control": "access", "acl": "access",
    "size_limits": "limits", "scan_rules": "scan",
}


def normalise_fragment(value):
    """Map commonly used key names onto the policy schema (shallow)."""
    if not isinstance(value, dict):
        return value
    out = {}
    for key, item in value.items():
        target = FRAGMENT_ALIASES.get(str(key).lower(), key)
        if target == "metadata" and isinstance(item, dict) and "fields" in item:
            out.setdefault("metadata", {}).update(item)
        elif target == "metadata" and isinstance(item, dict) and "fields" not in item:
            out.setdefault("metadata", {}).setdefault("fields", {}).update(item)
        else:
            out[target] = item
    return out


def _policy_fragments(case):
    """Collect policy-like objects from the many shapes case.json may take."""
    fragments = []
    for key in ("policy", "rules", "conventions", "spec", "constraints",
                "directory_spec", "organization_spec", "library_rules"):
        value = case.get(key)
        if isinstance(value, dict) and value:
            fragments.append(("case.%s" % key, value))
    for parent in ("input", "case", "task", "submission"):
        block = case.get(parent)
        if not isinstance(block, dict):
            continue
        for key in ("policy", "rules", "conventions", "constraints", "spec"):
            value = block.get(key)
            if isinstance(value, dict) and value:
                fragments.append(("case.%s.%s" % (parent, key), value))
    return fragments


def _load_policy_file(path, case_dir, info):
    candidate = Path(path)
    if not candidate.is_absolute() and case_dir:
        candidate = Path(case_dir) / candidate
    if not candidate.is_file():
        return None
    try:
        loaded = json_read(candidate)
    except (OSError, json.JSONDecodeError) as exc:
        info["issues"].append({"level": "error", "key": "policy",
                               "message": "policy 读取失败：%s (%s)" % (candidate, exc)})
        return None
    if not isinstance(loaded, dict):
        info["issues"].append({"level": "error", "key": "policy",
                               "message": "policy 文件不是 JSON 对象：%s" % candidate})
        return None
    info["source"] = "case.policy_path"
    info["path"] = str(candidate)
    return normalise_fragment(loaded)


def load_policy(case=None, case_dir=None, planned_levels=None):
    """Resolve the policy for a case.

    Precedence (low to high): builtin default < case constraints/rules/spec <
    inline ``policy`` < ``policy_path`` file.  A string-valued ``policy`` is
    treated as a path too.  Returns ``(policy, info)``.
    """
    case = case or {}
    info = {"source": "builtin_default", "path": None, "issues": [], "warnings": []}
    policy = copy.deepcopy(DEFAULT_POLICY)
    if planned_levels:
        policy["library"]["levels"] = list(planned_levels)
        info["source"] = "agent_plan"
    for source, fragment in _policy_fragments(case):
        policy = deep_merge(policy, normalise_fragment(fragment))
        info["source"] = source
        info["path"] = "<case.json:%s>" % source
    inline = case.get("policy")
    if isinstance(inline, str) and inline.strip():
        loaded = _load_policy_file(inline, case_dir, info)
        if loaded:
            policy = deep_merge(policy, loaded)
    elif isinstance(inline, dict) and inline:
        policy = deep_merge(policy, normalise_fragment(inline))
        info["source"] = "case.inline_policy"
        info["path"] = "<case.json:policy>"
    else:
        path_value = (case.get("policy_path") or case.get("policy_file")
                      or case.get("rules_path"))
        if path_value:
            path = Path(path_value)
            if not path.is_absolute() and case_dir:
                path = Path(case_dir) / path
            if path.is_file():
                try:
                    loaded = json_read(path)
                    if isinstance(loaded, dict):
                        policy = deep_merge(policy, loaded)
                        info["source"] = "case.policy_path"
                        info["path"] = str(path)
                    else:
                        info["issues"].append({
                            "level": "error", "key": "policy",
                            "message": "policy 文件不是 JSON 对象：%s" % path})
                except (OSError, json.JSONDecodeError) as exc:
                    info["issues"].append({
                        "level": "error", "key": "policy",
                        "message": "policy 读取失败：%s (%s)" % (path, exc)})
            else:
                info["issues"].append({
                    "level": "warning", "key": "policy",
                    "message": "policy_path 不存在，改用内置默认：%s" % path})
    policy, issues, warnings = validate(policy, info["source"])
    info["issues"].extend(issues)
    info["warnings"].extend(warnings)
    return policy, info


def _issue(issues, level, key, message):
    issues.append({"level": level, "key": key, "message": message})


def validate(policy, source="inline"):
    """Validate and normalise a policy; return (policy, issues, warnings)."""
    issues = []
    warnings = []
    if not isinstance(policy, dict):
        return copy.deepcopy(DEFAULT_POLICY), [{
            "level": "error", "key": "policy", "message": "policy 必须是 JSON 对象"}], []

    for section in ("library", "metadata", "naming", "limits", "scan"):
        if not isinstance(policy.get(section), dict):
            policy[section] = copy.deepcopy(DEFAULT_POLICY[section])
            _issue(warnings, "warning", section, "无效配置，恢复默认对象")
    suffix = policy["naming"].get("suffix_format")
    if (not isinstance(suffix, str) or suffix.count("{index}") != 1
            or any(c in suffix.replace("{index}", "") for c in ("{", "}", "/", chr(92), chr(0)))):
        policy["naming"]["suffix_format"] = "__c{index}"
        _issue(warnings, "warning", "naming.suffix_format", "重名模板须包含一个 {index}，恢复默认")
    levels = deep_get(policy, "library.levels")
    if not isinstance(levels, list) or not levels:
        _issue(warnings, "warning", "library.levels", "未声明目录层级，回退为 category/ext_class")
        policy.setdefault("library", {})["levels"] = ["category", "ext_class"]
    else:
        cleaned = []
        for token in levels:
            if token not in LEVEL_TOKENS:
                _issue(warnings, "warning", "library.levels",
                       "未知层级 token %r，已忽略（允许：%s）" % (token, ", ".join(LEVEL_TOKENS)))
                continue
            cleaned.append(token)
        policy["library"]["levels"] = cleaned or ["category", "ext_class"]

    if not isinstance(deep_get(policy, "naming.pattern"), str) or not deep_get(policy, "naming.pattern"):
        _issue(warnings, "warning", "naming.pattern", "命名模板缺失，回退为 {stem}{ext}")
        policy["naming"]["pattern"] = "{stem}{ext}"
    if deep_get(policy, "naming.collision") not in ("suffix", "error"):
        _issue(warnings, "warning", "naming.collision",
               "collision 只能是 suffix/error，回退为 suffix")
        policy["naming"]["collision"] = "suffix"

    categories = policy.get("categories")
    if not isinstance(categories, dict) or not categories:
        _issue(warnings, "warning", "categories", "分类表缺失，回退为内置分类")
        policy["categories"] = copy.deepcopy(DEFAULT_POLICY["categories"])
    seen_ext = {}
    for name, exts in list(policy["categories"].items()):
        if not isinstance(exts, list):
            _issue(warnings, "warning", "categories.%s" % name, "扩展名列表非法，已清空")
            policy["categories"][name] = []
            continue
        normalised = []
        for ext in exts:
            text = str(ext).lower().strip()
            if not text:
                continue
            if not text.startswith("."):
                text = "." + text
            if text in seen_ext and seen_ext[text] != name:
                _issue(warnings, "warning", "categories.%s" % name,
                       "扩展名 %s 已归属 %s，按首个声明处理" % (text, seen_ext[text]))
                continue
            seen_ext.setdefault(text, name)
            normalised.append(text)
        policy["categories"][name] = normalised

    limits = policy.setdefault("limits", {})
    for key in ("max_file_bytes", "max_depth", "max_scan_depth", "max_path_bytes"):
        value = limits.get(key)
        if not isinstance(value, int) or value <= 0:
            _issue(warnings, "warning", "limits.%s" % key,
                   "非法限制值 %r，回退为默认 %s" % (value, DEFAULT_POLICY["limits"][key]))
            limits[key] = DEFAULT_POLICY["limits"][key]

    fields = deep_get(policy, "metadata.fields")
    if not isinstance(fields, dict) or not fields:
        _issue(warnings, "warning", "metadata.fields",
               "字段字典缺失，回退为内置字段字典")
        policy["metadata"]["fields"] = copy.deepcopy(DEFAULT_POLICY["metadata"]["fields"])
        fields = policy["metadata"]["fields"]

    for name, spec in list(fields.items()):
        if not isinstance(spec, dict):
            _issue(warnings, "warning", "metadata.fields.%s" % name, "字段定义必须是对象，已移除")
            del fields[name]
            continue
        kind = spec.get("type", "string")
        if kind not in FIELD_TYPES:
            _issue(warnings, "warning", "metadata.fields.%s.type" % name,
                   "未知类型 %r，按 string 处理" % kind)
            spec["type"] = "string"
        sources = spec.get("sources")
        if not isinstance(sources, list) or not sources:
            spec["sources"] = ["companion", "manual"]
            _issue(warnings, "warning", "metadata.fields.%s.sources" % name,
                   "未声明允许来源，回退为 companion/manual")
        else:
            bad = [item for item in sources if item not in SOURCE_KINDS]
            if bad:
                _issue(warnings, "warning", "metadata.fields.%s.sources" % name,
                       "未知来源 %s，已移除" % bad)
            spec["sources"] = [item for item in sources if item in SOURCE_KINDS]
        patterns = spec.get("patterns") or []
        kept = []
        for pattern in patterns:
            regex = pattern.get("regex") if isinstance(pattern, dict) else None
            if not regex:
                continue
            try:
                re.compile(regex)
            except re.error as exc:
                _issue(warnings, "warning", "metadata.fields.%s.patterns" % name,
                       "正则无法编译，已忽略：%r (%s)" % (regex, exc))
                continue
            kept.append(pattern)
        spec["patterns"] = kept
        if spec.get("type") == "enum" and not spec.get("enum"):
            _issue(warnings, "warning", "metadata.fields.%s.enum" % name, "枚举字段未给取值，已移除")
            del fields[name]

    for rule in deep_get(policy, "metadata.filename_rules") or []:
        if not isinstance(rule, dict):
            _issue(warnings, "warning", "metadata.filename_rules", "规则必须是对象，已忽略")
            continue
        field = rule.get("field")
        if field not in fields:
            _issue(warnings, "warning", "metadata.filename_rules",
                   "规则 %s 指向未声明字段 %r，已忽略" % (rule.get("id"), field))
            continue
        if rule.get("keyword_map"):
            if not fields[field].get("keyword_map"):
                _issue(warnings, "warning", "metadata.filename_rules",
                       "字段 %s 没有 keyword_map，关键词规则无效" % field)
            continue
        pattern_id = rule.get("pattern")
        if not any(item.get("id") == pattern_id for item in fields[field].get("patterns", [])):
            _issue(warnings, "warning", "metadata.filename_rules",
                   "规则 %s 引用了字段 %s 未声明的 pattern %r，已忽略"
                   % (rule.get("id"), field, pattern_id))

    priority = deep_get(policy, "metadata.priority") or []
    bad_priority = [item for item in priority if item not in SOURCE_KINDS]
    if bad_priority:
        _issue(warnings, "warning", "metadata.priority", "未知来源 %s，已移除" % bad_priority)
    policy["metadata"]["priority"] = [item for item in priority if item in SOURCE_KINDS] \
        or ["manual", "companion", "embedded", "filename"]

    if source == "builtin_default":
        warnings.append({"level": "info", "key": "policy",
                         "message": "案例未提供目录规范/字段字典，使用内置默认约定"})
    return policy, issues, warnings


# ---------------------------------------------------------------------------
# Policy queries


def categories_for(policy):
    return policy.get("categories") or {}


def category_for_ext(ext, policy):
    ext = (ext or "").lower()
    for name, exts in categories_for(policy).items():
        if ext in exts:
            return name
    return deep_get(policy, "library.defaults.category") or "other"


def ext_class(ext):
    return (ext or "").lstrip(".").lower() or "noext"


def retention_for(policy, category):
    block = deep_get(policy, "retention.by_category") or {}
    return int(block.get(category, deep_get(policy, "retention.default_years") or 10))


def access_for(policy, category):
    block = deep_get(policy, "access.by_category") or {}
    return block.get(category, deep_get(policy, "access.default_scope") or "unspecified")


def access_description(policy, scope):
    return deep_get(policy, "access.scopes.%s" % scope) or scope


def priority_of(policy):
    return deep_get(policy, "metadata.priority") or ["manual", "companion", "embedded", "filename"]


def field_specs(policy):
    return deep_get(policy, "metadata.fields") or {}


def allowed_sources(policy, field):
    spec = field_specs(policy).get(field) or {}
    return spec.get("sources") or ["companion", "manual"]


def level_tokens(policy):
    return deep_get(policy, "library.levels") or ["category", "ext_class"]


def defaults(policy):
    return deep_get(policy, "library.defaults") or {}


def policy_fingerprint(policy):
    import hashlib
    payload = json.dumps(policy, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8", "replace")).hexdigest()[:16]
