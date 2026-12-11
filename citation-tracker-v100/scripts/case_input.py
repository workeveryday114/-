"""Locate the case, seeds, settings, contract and retained materials.

The platform may describe a case with slightly different key names.  This module
accepts the documented aliases but never invents a seed or a material: if no
seed can be identified, the caller receives an empty list and must report that
honestly.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from core import doi, plain, pmcid, pmid, arxiv_id, as_list, unique

DEFAULT_CASE_PATHS = (Path("/input/case.json"), Path("/app/input/case.json"), Path("case.json"))
SUPPORTED_SUFFIXES = {".json", ".jsonl", ".xml", ".jats", ".html", ".htm", ".pdf", ".csv", ".tsv", ".txt"}
SEED_KEYS = ("seeds", "seed", "seed_papers", "seed_paper", "seed_works", "seed_work",
             "focus_work", "focus_works", "start_work", "start", "paper", "focus_paper",
             "target_paper", "start_paper")
MATERIAL_KEYS = ("sources", "source_files", "materials", "files", "documents", "attachments",
                 "artifacts", "resources", "corpus", "retained_sources", "provider_responses",
                 "responses", "reference_graph", "citation_graph", "graph", "inputs", "input",
                 "data", "cases", "records", "works", "items", "input_files", "source_materials",
                 "retained_materials", "corpus_files", "assets", "response", "payload", "body")
CONTRACT_KEYS = ("output_contract", "outputContract", "contract", "output_schema", "result_contract")
SUSPICIOUS = re.compile(r"(?:^|[-_.])(?:answer|gold|rubric|score|scores|expected|solution|checker|"
                        r"verifier|judge)(?:[-_.]|$)", re.I)


class CaseError(ValueError):
    pass


def locate_case(explicit=None):
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise CaseError(f"case file not found: {path}")
        return path.resolve()
    for candidate in DEFAULT_CASE_PATHS:
        if candidate.is_file():
            return candidate.resolve()
    raise CaseError("case.json not found (looked in /input, /app/input and the current directory)")


def read_case(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise CaseError(f"unable to read case.json: {exc}") from exc
    if not isinstance(data, dict):
        raise CaseError("case.json must contain a JSON object")
    return data


def case_identifier(case):
    for key in ("case_id", "caseId", "id"):
        value = case.get(key)
        if isinstance(value, str) and plain(value):
            return plain(value)
        if type(value) is int:
            return value
        if key == "case_id":
            raise CaseError("case_id is present but empty")
    raise CaseError("case_id missing (accepted aliases: caseId, id)")


def unwrap(case):
    """Return the case plus documented wrapper objects merged in."""
    merged = dict(case)
    for key in ("input", "inputs", "parameters", "case", "task"):
        value = case.get(key)
        if isinstance(value, dict):
            for nested_key, nested_value in value.items():
                merged.setdefault(nested_key, nested_value)
    return merged


def _input_pointer(case, key):
    if key in case:
        return "/" + key
    for wrapper in ("input", "inputs", "parameters", "case", "task"):
        value = case.get(wrapper)
        if isinstance(value, dict) and key in value:
            return "/" + wrapper + "/" + key
    return "/" + key


def output_contract(case):
    data = unwrap(case)
    for key in CONTRACT_KEYS:
        value = data.get(key)
        if value is not None:
            if isinstance(value, str) and "," in value:
                return [item.strip() for item in value.split(",") if item.strip()]
            return value
    nested = data.get("output")
    if isinstance(nested, dict):
        for key in CONTRACT_KEYS:
            if nested.get(key) is not None:
                return nested[key]
    return {}


def contract_mapping(case, overrides=None):
    inputs = unwrap(case)
    mapping = inputs.get("contract_map") or inputs.get("output_mapping") or {}
    return {**(mapping if isinstance(mapping, dict) else {}), **(overrides or {})}


def direction(case):
    data = unwrap(case)
    spec = data.get("reference_search") or data.get("citation_search") or {}
    value = plain(data.get("direction") or (spec.get("direction") if isinstance(spec, dict) else ""))
    value = value.casefold()
    if value in ("forward", "citation", "in", "incoming"):
        return "forward"
    if value in ("backward", "reference", "out", "outgoing"):
        return "backward"
    return "both"


def max_depth(case):
    data = unwrap(case)
    spec = data.get("reference_search") or data.get("citation_search") or {}
    value = data.get("max_depth", data.get("depth", spec.get("max_depth", 2) if isinstance(spec, dict) else 2))
    try:
        value = int(value)
    except (TypeError, ValueError):
        value = 2
    return max(1, min(value, 2))


def requested_k(case):
    data = unwrap(case)
    value = data.get("k", data.get("top_k", data.get("max_candidates", data.get("limit"))))
    if value is None:
        return None
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def constraints(case):
    data = unwrap(case)
    value = data.get("constraints")
    return value if isinstance(value, dict) else {}


def _seed_from_value(value, pointer, inherited=None):
    inherited = inherited or {}
    output = []

    def make(kind, raw_value, source_object=None):
        source_object = source_object or {}
        item = {
            "kind": kind,
            "value": plain(raw_value),
            "doi": doi(source_object.get("doi") or source_object.get("DOI") or (raw_value if kind == "doi" else "")),
            "pmid": pmid(source_object.get("pmid") or source_object.get("PMID")
                         or (raw_value if kind == "pmid" else "")),
            "pmcid": pmcid(source_object.get("pmcid") or source_object.get("PMCID")
                           or (raw_value if kind == "pmcid" else "")),
            "arxiv": arxiv_id(source_object.get("arxiv") or source_object.get("arXiv")
                              or (raw_value if kind == "arxiv" else "")),
            "openalex": plain(source_object.get("openalex") or source_object.get("openalex_id")
                              or source_object.get("paperId") or (raw_value if kind == "openalex" else "")).upper(),
            "title": plain(source_object.get("title") or source_object.get("name")
                           or (raw_value if kind == "title" else "")),
            "authors": as_list(source_object.get("authors") or source_object.get("author")),
            "year": source_object.get("year") or source_object.get("publication_year"),
            "pointer": pointer,
            "raw": source_object or raw_value,
        }
        item["evidence"] = item["title"] or item["doi"] or item["pmid"] or item["pmcid"] or item["arxiv"] or item["value"]
        return item

    if isinstance(value, str) or type(value) is int:
        text = plain(value)
        if not text:
            return output
        if doi(text):
            return [make("doi", text)]
        if pmcid(text):
            return [make("pmcid", text)]
        if re.fullmatch(r"(?:pmid:)?\d{4,9}", text, re.I):
            return [make("pmid", text)]
        if arxiv_id(text):
            return [make("arxiv", text)]
        if re.fullmatch(r"(?:https?://openalex\.org/|openalex:)?W\d{6,}", text, re.I):
            return [make("openalex", text)]
        if re.search(r"\b10\.\d{4,9}/", text):
            return [make("doi", text)]
        return [make("title", text)]
    if isinstance(value, dict):
        combined = {**inherited, **value}
        if any(combined.get(key) for key in (
                "doi", "DOI", "pmid", "PMID", "pmcid", "PMCID", "arxiv", "arXiv", "openalex",
                "openalex_id", "paperId", "title", "name", "id", "record_id", "work_id")):
            if doi(combined.get("doi") or combined.get("DOI")):
                return [make("doi", combined.get("doi") or combined.get("DOI"), combined)]
            if pmcid(combined.get("pmcid") or combined.get("PMCID")):
                return [make("pmcid", combined.get("pmcid") or combined.get("PMCID"), combined)]
            if pmid(combined.get("pmid") or combined.get("PMID")):
                return [make("pmid", combined.get("pmid") or combined.get("PMID"), combined)]
            if arxiv_id(combined.get("arxiv") or combined.get("arXiv")):
                return [make("arxiv", combined.get("arxiv") or combined.get("arXiv"), combined)]
            if plain(combined.get("openalex") or combined.get("openalex_id") or combined.get("paperId")):
                return [make("openalex", combined.get("openalex") or combined.get("openalex_id")
                             or combined.get("paperId"), combined)]
            identifier = plain(combined.get("id") or combined.get("record_id") or combined.get("work_id"))
            if identifier:
                if doi(identifier):
                    return [make("doi", identifier, combined)]
                if pmcid(identifier):
                    return [make("pmcid", identifier, combined)]
                if re.fullmatch(r"(?:pmid:)?\d{4,9}", identifier, re.I):
                    return [make("pmid", identifier, combined)]
                if re.fullmatch(r"W\d{6,}", identifier, re.I) or "openalex.org/" in identifier.casefold():
                    return [make("openalex", identifier, combined)]
                return [make("id", identifier, combined)]
            if combined.get("title") or combined.get("name"):
                return [make("title", combined.get("title") or combined.get("name"), combined)]
        for key in SEED_KEYS:
            if key in value:
                output.extend(_seed_from_value(value[key], pointer + "/" + key, combined))
        return output
    if isinstance(value, list):
        for index, item in enumerate(value):
            output.extend(_seed_from_value(item, pointer + "/" + str(index), inherited))
    return output


def seeds(case):
    data = unwrap(case)
    output = []
    for key in SEED_KEYS:
        if key in data:
            output.extend(_seed_from_value(data[key], _input_pointer(case, key)))
    for wrapper in ("reference_search", "citation_search", "citation_tracking"):
        spec = data.get(wrapper)
        if isinstance(spec, dict) and spec.get("seeds") is not None:
            output.extend(_seed_from_value(spec["seeds"], _input_pointer(case, wrapper) + "/seeds"))
    for key, kind in (("seed_doi", "doi"), ("seed_pmid", "pmid"), ("seed_pmcid", "pmcid"),
                      ("seed_arxiv", "arxiv"), ("seed_openalex", "openalex")):
        if data.get(key):
            output.extend(_seed_from_value({kind: data[key]}, _input_pointer(case, key)))
    # De-duplicate by identifier/title, keeping the first pointer.
    unique_seeds = []
    seen = set()
    for seed in output:
        key = (seed["kind"], seed["value"].casefold(), seed.get("doi", ""), seed.get("title", "").casefold())
        if key in seen:
            continue
        seen.add(key)
        unique_seeds.append(seed)
    return unique_seeds


def _material_declaration(value, pointer, base_dir, root_dir):
    """Return (path-or-inline, provider) declarations; never fetch a URL."""
    output = []
    if isinstance(value, str):
        text = plain(value)
        if not text:
            return output
        if text.startswith(("http://", "https://")):
            output.append({"kind": "remote", "url": text, "pointer": pointer})
            return output
        output.append({"kind": "path", "path": text, "pointer": pointer})
        return output
    if isinstance(value, list):
        for index, item in enumerate(value):
            output.extend(_material_declaration(item, pointer + "/" + str(index), base_dir, root_dir))
        return output
    if isinstance(value, dict):
        if isinstance(value.get("content"), (dict, list)):
            output.append({"kind": "inline", "raw": value["content"], "pointer": pointer + "/content",
                           "provider": plain(value.get("provider") or value.get("source") or "case inline")})
            return output
        path = next((value.get(key) for key in ("path", "file", "file_path", "relative_path", "local_path",
                                                "filename")
                     if isinstance(value.get(key), str) and plain(value.get(key))), None)
        if not path:
            candidate = value.get("name")
            if isinstance(candidate, str) and plain(candidate):
                suffix = Path(plain(candidate)).suffix.casefold()
                if suffix in SUPPORTED_SUFFIXES or Path(plain(candidate)).exists():
                    path = candidate
        if path:
            output.append({"kind": "path", "path": plain(path), "provider": plain(value.get("provider")
                                                                                  or value.get("source")
                                                                                  or value.get("kind")),
                           "pointer": pointer})
            return output
        # Inline structured material (reference graph, provider response, record list).
        if any(key in value for key in ("edges", "works", "records", "items", "referenceList", "citationList",
                                        "message", "resultList", "reference_graph", "citation_graph",
                                        "references", "citations", "nodes", "response", "payload",
                                        "body", "content")):
            inline_value = value
            inline_pointer = pointer
            for key in ("response", "payload", "body", "content"):
                if isinstance(value.get(key), dict):
                    inline_value = value[key]
                    inline_pointer = pointer + "/" + key
                    break
            output.append({"kind": "inline", "raw": inline_value, "pointer": inline_pointer,
                           "provider": plain(value.get("provider") or value.get("source") or "case inline")})
            return output
        if value.get("url") and isinstance(value.get("url"), str):
            output.append({"kind": "remote", "url": plain(value["url"]), "pointer": pointer})
            return output
        own_metadata = {key for key in ("doi", "DOI", "pmid", "pmcid", "title", "authors") if key in value}
        if own_metadata:
            output.append({"kind": "inline", "raw": value, "pointer": pointer,
                           "provider": plain(value.get("provider") or "case inline")})
            return output
        # A mapping of names to paths is a common manifest shape.  Only known
        # material keys are followed so seed and contract fields never become
        # fake file declarations.
        for key, item in value.items():
            if key.casefold() in {name.casefold() for name in MATERIAL_KEYS} | {
                    "reference_search", "citation_search", "corpus", "citation_tracking", "paths"}:
                if isinstance(item, (str, dict, list)):
                    output.extend(_material_declaration(item, pointer + "/" + str(key), base_dir, root_dir))
            elif isinstance(item, str) and Path(item).suffix.casefold() in SUPPORTED_SUFFIXES:
                output.append({"kind": "path", "path": plain(item), "provider": plain(key),
                               "pointer": pointer + "/" + str(key)})
            elif isinstance(item, (dict, list)) and key.casefold() not in {
                    "seed", "seeds", "seed_paper", "seed_papers", "output_contract", "contract"}:
                nested = item if isinstance(item, dict) else {"items": item}
                if any(name in nested for name in ("path", "file", "file_path", "url", "edges", "works",
                                                   "records", "items", "referenceList", "citationList",
                                                   "message", "resultList", "response", "payload", "body",
                                                   "reference_graph", "citation_graph", "content")):
                    output.extend(_material_declaration(item, pointer + "/" + str(key), base_dir, root_dir))
        return output
    return output


def material_declarations(case, case_path):
    data = unwrap(case)
    output = []
    for key in MATERIAL_KEYS:
        if key in data:
            output.extend(_material_declaration(data[key], _input_pointer(case, key),
                                                case_path.parent, case_path.parent))
    # Some cases nest the corpus under reference_search or citation_search.
    for wrapper in ("reference_search", "citation_search", "citation_tracking", "corpus"):
        spec = data.get(wrapper)
        if isinstance(spec, dict):
            for key in ("sources", "materials", "files", "documents", "reference_graph", "citation_graph"):
                if key in spec:
                    output.extend(_material_declaration(spec[key], _input_pointer(case, wrapper) + "/" + key,
                                                        case_path.parent, case_path.parent))
    # Remove exact duplicate declarations.
    unique_declarations = []
    seen = set()
    for item in output:
        key = (item.get("kind"), item.get("path"), item.get("pointer"), id(item.get("raw")))
        if key in seen:
            continue
        seen.add(key)
        unique_declarations.append(item)
    return unique_declarations


def resolve_path(reference, case_path, extra_roots=()):
    reference = Path(reference).expanduser()
    candidates = [reference] if reference.is_absolute() else [
        case_path.parent / reference, Path("/input") / reference, Path("/app/work") / reference,
    ]
    for root in extra_roots:
        if root and not reference.is_absolute():
            candidates.append(Path(root) / reference)
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved.is_file():
            return resolved, None
        if resolved.is_dir():
            return resolved, None
    return None, f"declared material not found: {reference}"


def _within(path, roots):
    resolved = Path(path).resolve()
    for root in roots:
        try:
            if resolved == root or resolved.is_relative_to(root):
                return True
        except (OSError, ValueError):
            continue
    return False


def auto_materials(case_path, input_dir=None, work_dir=None, limit=80, exclude_paths=()):
    resolved_case = case_path.resolve()
    roots = [resolved_case.parent]
    if input_dir and Path(input_dir).is_dir():
        roots.append(Path(input_dir).resolve())
    if work_dir and Path(work_dir).is_dir():
        roots.append(Path(work_dir).resolve())
    roots = list(dict.fromkeys(roots))
    files = []
    for root in roots:
        for path in sorted(root.rglob("*")):
            if len(files) >= limit:
                break
            if not path.is_file() or path.suffix.casefold() not in SUPPORTED_SUFFIXES:
                continue
            resolved_path = path.resolve()
            if resolved_path in exclude_paths or resolved_path == resolved_case or path.name == "task.md":
                continue
            parts = {part.casefold() for part in path.parts}
            if parts & {"node_modules", "__pycache__", "output", "outputs", "work", ".git"}:
                continue
            if SUSPICIOUS.search(path.name):
                continue
            if not _within(path, roots):
                continue
            files.append(path)
    return [{"kind": "path", "path": str(path), "provider": "", "pointer": "auto_discovery"} for path in files]


def prepare_materials(case, case_path, input_dir=None, work_dir=None, auto_discover=True, exclude_paths=()):
    exclude_paths = {Path(path).resolve() for path in exclude_paths}
    declarations = material_declarations(case, case_path)
    if not declarations and auto_discover:
        declarations = auto_materials(case_path, input_dir, work_dir, exclude_paths=exclude_paths)
    resolved = []
    faults = []
    roots = [case_path.parent.resolve()]
    if input_dir:
        roots.append(Path(input_dir).resolve())
    if work_dir:
        roots.append(Path(work_dir).resolve())
    seen_paths = set()
    for declaration in declarations:
        if declaration["kind"] == "remote":
            faults.append({"kind": "remote_source_not_fetched", "url": declaration.get("url"),
                           "pointer": declaration.get("pointer"),
                           "detail": "The Skill is offline-first; the retained response was not fetched."})
            continue
        if declaration["kind"] == "inline":
            resolved.append({
                "inline": True,
                "raw": declaration["raw"],
                "path": str(case_path),
                "base_pointer": declaration.get("pointer", ""),
                "provider": declaration.get("provider", "case inline"),
            })
            continue
        path = Path(declaration["path"])
        resolved_path, error = resolve_path(path, case_path, [input_dir, work_dir])
        if error:
            faults.append({"kind": "missing_declared_material", "path": str(path),
                           "pointer": declaration.get("pointer"), "detail": error})
            continue
        if resolved_path.is_dir():
            for child in sorted(resolved_path.rglob("*")):
                if not child.is_file() or child.suffix.casefold() not in SUPPORTED_SUFFIXES or SUSPICIOUS.search(child.name):
                    continue
                child_path = child.resolve()
                if child_path in seen_paths or child_path in exclude_paths or not _within(child, roots + [resolved_path]):
                    continue
                seen_paths.add(child_path)
                resolved.append({"inline": False, "path": str(child),
                                 "provider": declaration.get("provider", ""), "base_pointer": ""})
            continue
        if not _within(resolved_path, roots + [resolved_path.parent]):
            faults.append({"kind": "material_outside_allowed_roots", "path": str(resolved_path),
                           "pointer": declaration.get("pointer")})
            continue
        if resolved_path in seen_paths or resolved_path in exclude_paths:
            continue
        seen_paths.add(resolved_path)
        resolved.append({"inline": False, "path": str(resolved_path),
                         "provider": declaration.get("provider", ""), "base_pointer": ""})
    return resolved, faults, declarations


def task_text(case_path):
    for name in ("task.md", "TASK.md", "README.md"):
        path = case_path.parent / name
        if path.is_file():
            try:
                return path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return ""
    return ""
