#!/usr/bin/env python3
"""Metadata extraction with mandatory provenance.

Every field value carries the place it came from:

* ``filename``   — only through a pattern/keyword rule **declared in the policy**;
* ``companion``  — a sidecar CSV/TSV/XLSX table, located at row/column level;
* ``embedded``   — docx/pptx/xlsx ``docProps/core.xml`` or PDF ``/Info``;
* ``manual``     — an explicit override file, always marked as human input.

A field is never inferred from a bare filename when the field dictionary did
not declare a rule for it, and an unfound field is written as ``null`` with a
reason instead of a guessed value.
"""

from __future__ import annotations

import csv
import io
import os
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from lib_core import (
    as_list,
    deep_get,
    errno_name,
    ext_of,
    json_read,
    read_text_tolerant,
    safe_relpath,
)
from policy import allowed_sources, field_specs, priority_of

NS_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
NS_DC = "{http://purl.org/dc/elements/1.1/}"
NS_DCTERMS = "{http://purl.org/dc/terms/}"
NS_CP = "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}"


# ---------------------------------------------------------------------------
# Value normalisation


def normalise_value(field, value, spec):
    """Return (normalised, raw, note) or (None, raw, reason)."""
    if value is None:
        return None, None, "空值"
    raw = str(value).strip()
    if not raw:
        return None, raw, "空值"
    kind = spec.get("type", "string")
    if kind == "integer":
        if re.fullmatch(r"-?\d+", raw):
            number = int(raw)
        else:
            match = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", raw)
            if not match:
                return None, raw, "无法解析为整数"
            number = int(match.group(1))
        low, high = spec.get("range") or [None, None]
        if low is not None and number < low or high is not None and number > high:
            return None, raw, "超出允许范围 %s" % (spec.get("range"),)
        return number, raw, None
    if kind == "enum":
        allowed = spec.get("enum") or []
        folded = raw.casefold()
        for item in allowed:
            if folded == str(item).casefold():
                return item, raw, None
        keyword_map = spec.get("keyword_map") or {}
        for canonical, keywords in keyword_map.items():
            if canonical not in allowed:
                continue
            for keyword in keywords:
                if str(keyword).casefold() in folded:
                    return canonical, raw, "由关键词 %r 归一" % keyword
        return None, raw, "不在枚举取值内：%s" % ", ".join(map(str, allowed))
    text = re.sub(r"\s+", " ", raw).strip()
    max_len = spec.get("max_len")
    if max_len and len(text) > max_len:
        return text[:max_len], raw, "已按 max_len=%d 截断" % max_len
    return text, raw, None


# ---------------------------------------------------------------------------
# Filename rules (only declared ones)


def extract_from_filename(rel, policy):
    """Apply only the rules declared under metadata.filename_rules."""
    basename = rel.rsplit("/", 1)[-1]
    sources = []
    for rule in deep_get(policy, "metadata.filename_rules") or []:
        if not isinstance(rule, dict):
            continue
        field = rule.get("field")
        if field not in field_specs(policy):
            continue
        if "filename" not in allowed_sources(policy, field):
            continue
        spec = field_specs(policy)[field]
        if rule.get("keyword_map"):
            folded = basename.casefold()
            best = None
            for canonical, keywords in (spec.get("keyword_map") or {}).items():
                for keyword in keywords:
                    index = folded.find(str(keyword).casefold())
                    if index < 0:
                        continue
                    candidate = (index, -len(str(keyword)), canonical, keyword)
                    if best is None or candidate < best:
                        best = candidate
            if best is not None:
                sources.append({
                    "field": field, "value": best[2], "source": "filename",
                    "locator": "%s#filename:keyword=%s" % (rel, best[3]),
                    "method": "filename_keyword",
                    "rule_id": rule.get("id"),
                    "confidence": 0.6,
                })
            continue
        pattern_id = rule.get("pattern")
        pattern = next((item for item in spec.get("patterns") or []
                        if item.get("id") == pattern_id), None)
        if not pattern:
            continue
        try:
            match = re.search(pattern["regex"], basename)
        except (re.error, KeyError):
            continue
        if not match:
            continue
        group = pattern.get("group", 1)
        try:
            value = match.group(group)
        except (IndexError, re.error):
            continue
        if not value:
            continue
        sources.append({
            "field": field, "value": value, "source": "filename",
            "locator": "%s#filename:pattern=%s" % (rel, pattern_id),
            "method": "filename_pattern", "rule_id": rule.get("id"),
            "confidence": 0.7,
        })
    return sources


# ---------------------------------------------------------------------------
# Embedded properties


def extract_from_docx_core(abspath, rel, policy):
    if ext_of(rel) not in (".docx", ".pptx", ".xlsx"):
        return []
    if "docx_core" not in (deep_get(policy, "metadata.embedded") or []):
        return []
    try:
        with zipfile.ZipFile(abspath) as archive:
            try:
                raw = archive.read("docProps/core.xml")
            except KeyError:
                return []
    except (OSError, zipfile.BadZipFile):
        return []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    found = {}
    for element in root:
        tag = element.tag
        text = (element.text or "").strip()
        if not text:
            continue
        if tag == NS_DC + "creator":
            found.setdefault("authors", text)
        elif tag == NS_DC + "title":
            found.setdefault("title", text)
        elif tag == NS_CP + "lastModifiedBy":
            found.setdefault("last_modified_by", text)
        elif tag == NS_DCTERMS + "created":
            found.setdefault("created", text)
            found.setdefault("year", text)
    sources = []
    mapping = {"authors": ("dc:creator", 0.9), "title": ("dc:title", 0.9),
               "created": ("dcterms:created", 0.9),
               "last_modified_by": ("cp:lastModifiedBy", 0.9),
               "year": ("dcterms:created", 0.8)}
    for field, (pointer, confidence) in mapping.items():
        if field not in found:
            continue
        if field not in field_specs(policy):
            continue
        if "embedded" not in allowed_sources(policy, field):
            continue
        value = found[field]
        if field == "year":
            match = re.match(r"(\d{4})", value)
            if not match:
                continue
            value = match.group(1)
        sources.append({
            "field": field, "value": value, "source": "embedded",
            "locator": "%s#zip:docProps/core.xml#%s" % (rel, pointer),
            "method": "docx_core", "confidence": confidence,
        })
    return sources


PDF_INFO_KEYS = ("Title", "Author", "Subject", "CreationDate", "ModDate",
                 "Producer", "Creator")
PDF_FIELD_MAP = {"author": "authors", "title": "title", "createdate": "year",
                 "creatordate": "year"}


def extract_from_pdf_info(abspath, rel, policy):
    if ext_of(rel) != ".pdf":
        return []
    if "pdf_info" not in (deep_get(policy, "metadata.embedded") or []):
        return []
    try:
        size = os.path.getsize(abspath)
        with open(abspath, "rb") as handle:
            if size > 512 * 1024:
                handle.seek(size - 256 * 1024)
                tail = handle.read()
                handle.seek(0)
                head = handle.read(256 * 1024)
                blob = head + b"\n" + tail
            else:
                blob = handle.read()
    except OSError:
        return []
    values = {}
    for key in PDF_INFO_KEYS:
        match = re.search(rb"/" + key.encode() + rb"\s*(\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]+>)", blob)
        if not match:
            continue
        token = match.group(1)
        text = decode_pdf_string(token)
        if text:
            values[key.lower()] = text
    sources = []
    for key, text in values.items():
        field = PDF_FIELD_MAP.get(key)
        if not field or field not in field_specs(policy):
            continue
        if "embedded" not in allowed_sources(policy, field):
            continue
        value = text
        confidence = 0.55
        if field == "year":
            match = re.search(r"(?:D:)?((?:19|20)\d{2})", text)
            if not match:
                continue
            value = match.group(1)
        sources.append({
            "field": field, "value": value, "source": "embedded",
            "locator": "%s#pdf:/Info/%s" % (rel, key),
            "method": "pdf_info", "confidence": confidence,
        })
    return sources


def decode_pdf_string(token):
    if token.startswith(b"<"):
        hex_body = re.sub(rb"[^0-9A-Fa-f]", b"", token)
        if len(hex_body) % 2:
            hex_body += b"0"
        try:
            raw = bytes.fromhex(hex_body.decode("ascii"))
        except ValueError:
            return None
        for encoding in ("utf-16", "utf-8", "latin-1"):
            try:
                return raw.decode(encoding).strip("\x00").strip()
            except UnicodeDecodeError:
                continue
        return None
    body = token[1:-1]
    body = re.sub(rb"\\([nrtbf()\\])", lambda m: {
        b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f",
        b"(": b"(", b")": b")", b"\\": b"\\"}.get(m.group(1), m.group(1)), body)
    body = re.sub(rb"\\([0-7]{1,3})", lambda m: bytes([int(m.group(1), 8) & 0xFF]), body)
    for encoding in ("utf-8", "gb18030", "latin-1"):
        try:
            return body.decode(encoding).strip()
        except UnicodeDecodeError:
            continue
    return None


# ---------------------------------------------------------------------------
# Companion tables


def _column_index(cell_ref):
    letters = re.match(r"([A-Z]+)", cell_ref or "")
    if not letters:
        return 0
    index = 0
    for char in letters.group(1):
        index = index * 26 + (ord(char) - 64)
    return index - 1


class TableRow(list):
    def __init__(self, cells, number):
        super().__init__(cells)
        self.number = number


def read_xlsx_table(abspath):
    with zipfile.ZipFile(abspath) as archive:
        names = archive.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            for item in root.findall(NS_MAIN + "si"):
                shared.append("".join(node.text or "" for node in item.iter(NS_MAIN + "t")))
        sheets = sorted(name for name in names
                        if name.startswith("xl/worksheets/sheet") and name.endswith(".xml"))
        if not sheets:
            return []
        root = ET.fromstring(archive.read(sheets[0]))
        rows = []
        for ordinal,row in enumerate(root.iter(NS_MAIN + "row"),1):
            cells = {}
            for cell in row.findall(NS_MAIN + "c"):
                index = _column_index(cell.get("r"))
                kind = cell.get("t")
                node = cell.find(NS_MAIN + "v")
                inline = cell.find(NS_MAIN + "is")
                if kind == "s" and node is not None and node.text is not None:
                    position = int(node.text)
                    value = shared[position] if position < len(shared) else ""
                elif kind == "inlineStr" and inline is not None:
                    value = "".join(part.text or "" for part in inline.iter(NS_MAIN + "t"))
                elif node is not None:
                    value = node.text
                else:
                    value = ""
                cells[index] = value
            if cells:
                width = max(cells) + 1
                rows.append(TableRow([cells.get(index, "") for index in range(width)], int(row.get("r",ordinal))))
        return rows


def read_csv_table(abspath):
    text = read_text_tolerant(abspath)
    lines = text.splitlines()
    sample = "\n".join(lines[:20])
    delimiter = ","
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        if sample.count("\t") > sample.count(","):
            delimiter = "\t"
    reader = csv.reader(io.StringIO(text,newline=""), delimiter=delimiter)
    result = []
    start = 1
    for row in reader:
        result.append(TableRow(row,start))
        start = reader.line_num + 1
    return result


def read_table(abspath):
    suffix = ext_of(abspath)
    if suffix == ".xlsx":
        return read_xlsx_table(abspath)
    if suffix in (".csv", ".tsv"):
        return read_csv_table(abspath)
    return []


def _table_dicts(rows):
    """Turn a raw table into dicts using the first non-empty row as header."""
    cleaned = [(getattr(row,"number",i),row) for i,row in enumerate(rows,1) if any(str(cell).strip() for cell in row)]
    if len(cleaned) < 2:
        return []
    header = [str(cell).strip() for cell in cleaned[0][1]]
    result = []
    for number, row in cleaned[1:]:
        record = {"__row__": number}
        for index, name in enumerate(header):
            if not name:
                continue
            record[name] = str(row[index]).strip() if index < len(row) else ""
        result.append(record)
    return result


class CompanionIndex:
    """Lazy index over sidecar tables declared in the policy."""

    def __init__(self, policy, input_root):
        self.policy = policy
        self.input_root = os.path.abspath(input_root)
        self.specs = [item for item in (deep_get(policy, "metadata.companion_tables") or [])
                      if isinstance(item, dict)]
        self._dir_cache = {}
        self._table_cache = {}
        self._dir_tables = {}
        self._by_key = {}
        self.warnings = []

    def index_files(self, records):
        self.lookup = {}
        self.ambiguous = set()
        self.file_paths = set()
        self.hashes = {}
        for r in records:
            if r.get("kind") != "file" or "!/" in r["relpath"]:
                continue
            path = r["relpath"]
            name = os.path.basename(path)
            self.file_paths.add(path)
            self.hashes[path] = r.get("sha256")
            scopes = {os.path.dirname(path), ""}
            if any(str(spec.get("scope","")).startswith("ancestors:") for spec in self.specs):
                scopes.update(str(p) for p in Path(path).parents if str(p) != ".")
            for scope in scopes:
                for key in (name, os.path.splitext(name)[0]):
                    self.lookup.setdefault((scope, key.casefold()), set()).add(path)

    def tables_for(self, relpath):
        if "!/" in relpath or os.path.isabs(relpath) or ".." in Path(relpath).parts:
            return []
        directory = os.path.dirname(os.path.join(self.input_root, relpath))
        if directory in self._dir_tables:
            return self._dir_tables[directory]
        if os.path.commonpath([os.path.realpath(directory), os.path.realpath(self.input_root)]) != os.path.realpath(self.input_root):
            return []
        found = []
        for spec in self.specs:
            scope = spec.get("scope") or "same_dir"
            candidate_dirs = []
            if scope == "same_dir":
                candidate_dirs = [directory]
            elif scope == "input_root":
                candidate_dirs = [self.input_root]
            elif isinstance(scope,str) and scope.startswith("ancestors:"):
                try:
                    limit = int(scope.split(":", 1)[1] or 1)
                except ValueError:
                    self.warnings.append({"kind":"invalid_companion_scope","scope":scope})
                    continue
                current = directory
                for _ in range(limit):
                    parent = os.path.dirname(current)
                    if parent == current or current == self.input_root:
                        break
                    current = parent
                    candidate_dirs.append(current)
            for folder in candidate_dirs:
                for name in self._list_dir(folder):
                    if not any(self._glob_match(name, pattern)
                               for pattern in as_list(spec.get("glob"))):
                        continue
                    path = os.path.join(folder, name)
                    found.append((spec, path))
        if not found and directory != self.input_root:
            # fall back to a library-wide sidecar table (one metadata.csv at the
            # input root is the most common real-world layout)
            for spec in self.specs:
                if spec.get("scope","same_dir") != "same_dir" or not spec.get("allow_fallback",True):
                    continue
                for name in self._list_dir(self.input_root):
                    if not any(self._glob_match(name, pattern)
                               for pattern in as_list(spec.get("glob"))):
                        continue
                    found.append((spec, os.path.join(self.input_root, name)))
        self._dir_tables[directory] = found
        return found

    def _list_dir(self, folder):
        if folder in self._dir_cache:
            return self._dir_cache[folder]
        try:
            names = sorted(os.listdir(folder))
        except OSError as exc:
            self.warnings.append({"kind": "companion_dir_unreadable", "path": folder,
                                  "detail": errno_name(exc)})
            names = []
        self._dir_cache[folder] = names
        return names

    @staticmethod
    def _glob_match(name, pattern):
        import fnmatch
        return fnmatch.fnmatchcase(name, str(pattern))

    def rows_for(self, abspath):
        if abspath in self._table_cache:
            return self._table_cache[abspath]
        try:
            rows = _table_dicts(read_table(abspath))
        except (OSError, zipfile.BadZipFile, ET.ParseError, ValueError, csv.Error) as exc:
            self.warnings.append({"kind": "companion_read_error", "path": abspath,
                                  "detail": errno_name(exc)})
            rows = []
        self._table_cache[abspath] = rows
        return rows


def extract_from_companions(relpath, policy, index):
    sources = []
    basename = os.path.basename(relpath)
    stem = os.path.splitext(basename)[0]
    candidates = {basename.casefold(), stem.casefold()}
    for spec, table_path in index.tables_for(relpath):
        if os.path.islink(table_path) or not os.path.isfile(table_path):
            continue
        table_rel = safe_relpath(table_path, index.input_root)
        if table_rel == relpath:
            continue
        mapping = spec.get("map") or {}
        scope = os.path.dirname(table_rel)
        columns = [str(c) for c in as_list(spec.get("key_columns"))]
        cache_key = (table_path, tuple(columns))
        if cache_key not in index._by_key:
            bucket = {}
            for row in index.rows_for(table_path):
                entries = [(c, str(_lookup(row, c)).strip().replace(chr(92), "/"))
                           for c in columns if _lookup(row, c)]
                if not entries:
                    continue
                # A path in any key column outranks a basename; never fall back
                # to a short name on a different row's explicit path.
                path_keys = [(c,k) for c,k in entries if "/" in k and
                             (c.casefold() in ("path","filepath","路径","相对路径") or
                              k.removeprefix("./") in index.file_paths)]
                key_column, key = next(iter(path_keys), entries[0])
                lookup_key = ("path", key.removeprefix("./")) if "/" in key else ("name",key.casefold())
                bucket.setdefault(lookup_key,[]).append((row,key_column,key))
            index._by_key[cache_key] = bucket
        bucket = index._by_key[cache_key]
        matches = list(bucket.get(("path",relpath),[]))
        for candidate in candidates:
            matches.extend(bucket.get(("name",candidate),[]))
        for row,key_column,key in sorted(matches,key=lambda m:m[0]["__row__"]):
            if "/" in key:
                if key.removeprefix("./") != relpath:
                    continue
            else:
                if key.casefold() not in candidates:
                    continue
                paths = index.lookup.get((scope, key.casefold()), set())
                if len(paths) != 1 or relpath not in paths:
                    # Identical-content copies are the same file for metadata
                    # purposes; only genuinely different files are ambiguous.
                    digests = {index.hashes.get(item) for item in paths}
                    if not (relpath in paths and len(digests) == 1
                            and None not in digests):
                        marker = (table_rel, row.get("__row__"))
                        if marker not in index.ambiguous:
                            index.ambiguous.add(marker)
                            index.warnings.append(dict(kind="ambiguous_companion", table=table_rel,
                                row=row.get("__row__"), key=key, candidates=sorted(paths)))
                        continue
            for field, aliases in mapping.items():
                if field not in field_specs(policy):
                    continue
                if "companion" not in allowed_sources(policy, field):
                    continue
                raw = None
                column_used = None
                for alias in as_list(aliases):
                    raw = _lookup(row, alias)
                    if raw not in (None, ""):
                        column_used = alias
                        break
                if raw in (None, ""):
                    continue
                sources.append({
                    "field": field, "value": raw, "source": "companion",
                    "locator": "%s#%s:row=%s,col=%s" % (relpath, table_rel,
                                                        row.get("__row__"), column_used),
                    "method": "companion_table:%s" % spec.get("id"),
                    "confidence": 0.95, "table": table_rel,
                    "key": key, "key_column": key_column,
                })

    return sources


def _lookup(row, column):
    target = str(column).strip().casefold()
    for name, value in row.items():
        if str(name).strip().casefold() == target:
            return value
    return None


# ---------------------------------------------------------------------------
# Manual overrides


def load_overrides(policy, case_dir, input_root):
    name = deep_get(policy, "metadata.overrides") or "overrides.json"
    candidates = []
    if case_dir:
        candidates.append(os.path.join(case_dir, name))
    if input_root:
        candidates.append(os.path.join(input_root, name))
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(input_root)), name))
    for path in candidates:
        if os.path.isfile(path):
            data = json_read(path, default=None)
            entries = data.get("entries") if isinstance(data, dict) else data
            if isinstance(entries, list):
                return entries, path
    return [], None


def extract_from_overrides(record, overrides, overrides_path, specs):
    if not overrides:
        return []
    sources = []
    for index, entry in enumerate(overrides):
        if not isinstance(entry, dict):
            continue
        match = entry.get("match") or {}
        hit = False
        if match.get("sha256") and record.get("sha256") == match["sha256"]:
            hit = True
        if not hit and match.get("relpath"):
            import fnmatch
            if fnmatch.fnmatchcase(record["relpath"], str(match["relpath"])):
                hit = True
        if not hit:
            continue
        fields = entry.get("fields") or {}
        for field, payload in fields.items():
            if field not in specs:
                continue
            if isinstance(payload, dict):
                value = payload.get("value")
                note = payload.get("note")
            else:
                value = payload
                note = None
            if value in (None, ""):
                continue
            sources.append({
                "field": field, "value": value, "source": "manual",
                "locator": "%s#entry=%d,field=%s" % (
                    os.path.basename(overrides_path or "overrides.json"), index, field),
                "method": "manual_override", "confidence": 1.0,
                "note": note, "by": entry.get("by"),
            })
    return sources


# ---------------------------------------------------------------------------
# Main extraction


def extract(records, policy, input_root, case_dir=None):
    specs = field_specs(policy)
    priority = priority_of(policy)
    overrides, overrides_path = load_overrides(policy, case_dir, input_root)
    index = CompanionIndex(policy, input_root)
    rows = []
    conflicts = []
    by_file = {}
    index.index_files(records)
    warnings = index.warnings

    for record in records:
        if record.get("kind") != "file" or not record.get("accepted"):
            continue
        rel = record["relpath"]
        candidates = []
        candidates.extend(extract_from_filename(rel, policy))
        candidates.extend(extract_from_docx_core(record["abspath"], rel, policy))
        candidates.extend(extract_from_pdf_info(record["abspath"], rel, policy))
        candidates.extend(extract_from_companions(rel, policy, index))
        candidates.extend(extract_from_overrides(record, overrides, overrides_path, specs))

        grouped = {}
        for candidate in candidates:
            grouped.setdefault(candidate["field"], []).append(candidate)

        file_fields = {}
        for field, spec in specs.items():
            entries = grouped.get(field, [])
            normalised = []
            for entry in entries:
                value, raw, note = normalise_value(field, entry["value"], spec)
                if value is None:
                    warnings.append({
                        "kind": "metadata_value_rejected", "file": rel,
                        "field": field, "locator": entry["locator"],
                        "raw": raw, "reason": note})
                    continue
                item = dict(entry)
                item["value"] = value
                item["raw_value"] = raw if raw != str(value) else None
                if note:
                    item["normalisation"] = note
                normalised.append(item)
            if not normalised:
                file_fields[field] = {
                    "value": None, "source": None, "locator": None,
                    "status": "missing",
                    "missing_reason": "所有允许来源均未找到该字段",
                    "allowed_sources": allowed_sources(policy, field),
                }
                rows.append({
                    "file": rel, "field": field, "value": "", "source": "",
                    "locator": "", "method": "", "confidence": "",
                    "status": "missing",
                    "note": "允许来源：%s；未找到，留空不猜" % ", ".join(
                        allowed_sources(policy, field)),
                })
                continue
            normalised.sort(key=lambda item: (
                priority.index(item["source"]) if item["source"] in priority else 99,
                -float(item.get("confidence") or 0)))
            chosen = normalised[0]
            distinct = []
            for item in normalised:
                if str(item["value"]) not in [str(other["value"]) for other in distinct]:
                    distinct.append(item)
            status = "filled"
            conflict_entry = None
            if len(distinct) > 1:
                status = "conflict"
                conflict_entry = {
                    "file": rel, "field": field,
                    "values": [{"value": item["value"], "source": item["source"],
                                "locator": item["locator"]} for item in normalised],
                    "chosen": chosen["value"], "chosen_source": chosen["source"],
                    "rule": "priority:%s" % chosen["source"],
                }
                conflicts.append(conflict_entry)
            file_fields[field] = {
                "value": chosen["value"], "source": chosen["source"],
                "locator": chosen["locator"], "method": chosen.get("method"),
                "confidence": chosen.get("confidence"),
                "status": status,
                "manual": chosen["source"] == "manual",
                "candidates": [{"value": item["value"], "source": item["source"],
                                "locator": item["locator"]} for item in normalised],
            }
            rows.append({
                "file": rel, "field": field, "value": chosen["value"],
                "source": chosen["source"], "locator": chosen["locator"],
                "method": chosen.get("method", ""),
                "confidence": chosen.get("confidence", ""),
                "status": status,
                "note": chosen.get("normalisation") or chosen.get("note") or "",
            })
        by_file[rel] = file_fields

    filled = sum(1 for row in rows if row["status"] in ("filled", "conflict"))
    missing = sum(1 for row in rows if row["status"] == "missing")
    manual = sum(1 for row in rows if row["source"] == "manual")
    per_field = {}
    for row in rows:
        bucket = per_field.setdefault(row["field"], {"filled": 0, "missing": 0,
                                                     "conflict": 0, "manual": 0})
        bucket[row["status"]] = bucket.get(row["status"], 0) + 1
        if row["source"] == "manual":
            bucket["manual"] += 1
    stats = {
        "files": len(by_file),
        "fields_declared": len(specs),
        "rows": len(rows),
        "filled": filled,
        "missing": missing,
        "conflicts": len(conflicts),
        "manual": manual,
        "per_field": per_field,
        "overrides_file": overrides_path,
        "overrides_applied": sum(1 for row in rows if row["source"] == "manual"),
        "companion_tables_scanned": len(index._table_cache),
        "priority": priority,
    }
    return {"rows": rows, "by_file": by_file, "conflicts": conflicts,
            "stats": stats, "warnings": warnings}
