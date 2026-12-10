"""Project the canonical result onto an explicitly declared case contract.

Adapted from the V21 literature Skill; the mapping aliases are retargeted to
the citation-tracking canonical result (seeds, edges, version_clusters, paths).
"""

import re

from core import as_list


CONTRACT_ALIASES = {
    "question": "research_question", "research_scope": "coverage", "search_scope": "coverage",
    "scope": "coverage", "coverage_summary": "coverage", "search_report": "coverage",
    "seed": "seeds", "seed_paper": "seeds", "seed_papers": "seeds", "seed_works": "seeds",
    "seed_ids": {"from": "seeds", "items": "id"},
    "seed_dois": {"from": "seeds", "items": "doi"},
    "focus_works": "seeds",
    "citation_edges": "citation_graph.retained_edges", "reference_edges": "citation_graph.reference_edges",
    "forward_edges": "citation_graph.forward_edges", "backward_edges": "citation_graph.reference_edges",
    "edge_table": "edges",
    "edge_list": "edges", "citation_network": "citation_graph", "network": "citation_graph",
    "citations": "citation_graph.forward_edges", "references": "citation_graph.reference_edges",
    "links": "edges", "graph_edges": "edges",
    "papers": "candidates", "works": "candidates", "ranked_papers": "candidates",
    "candidate_papers": "candidates", "ranked_candidates": "candidates",
    "ranked_works": "candidates", "candidate_set": "candidates", "results": "candidates",
    "bibliography": "candidates", "related_works": "candidates", "reading_list": "candidates",
    "main_result": "candidates", "deliverable": "candidates", "related": "related_edges",
    "related_links": "related_edges", "associations": "related_edges",
    "versions": "version_clusters", "version_merges": "version_clusters",
    "metadata_conflicts": "metadata_conflict_clusters", "conflict_clusters": "metadata_conflict_clusters",
    "merged_versions": "version_clusters", "identity_clusters": "version_clusters",
    "dedup_clusters": "version_clusters",
    "citation_paths": "paths", "routes": "paths", "chains": "paths", "path_explanations": "paths",
    "citation_chains": "paths",
    "sources": "coverage.source_assessment", "source": "coverage.source_assessment",
    "evidence": "coverage.source_assessment",
    "source_evidence": "coverage.source_assessment", "evidence_map": "coverage.source_assessment",
    "provenance": "coverage.source_assessment", "source_manifest": "coverage.documents_inspected",
    "source_assessment": "coverage.source_assessment", "unresolved_edges": "citation_graph.unresolved_edges",
    "gaps": "coverage.gaps", "limitations": "uncertainty", "warnings": "uncertainty",
    "omissions": "uncertainty",
    "execution_status": "status", "run_status": "status", "result_status": "status",
    "overall_status": "status",
    "failure": "errors", "failures": "errors", "exceptions": "errors",
    "citation_graph": "citation_graph", "graph": "citation_graph",
    "changes": "change_log", "change_record": "change_log",
    "process_log": "process", "run_log": "process", "execution": "process",
    "verification": "quality_review", "audit": "quality_review", "self_check": "quality_review",
    "id": "case_id", "caseId": "case_id", "task_id": "case_id",
}

ROW_ALIASES = {
    "paper_id": "id", "document_id": "id", "from_id": "from", "to_id": "to",
    "citing_id": "from", "cited_id": "to", "publication_year": "year",
    "publication_venue": "venue", "source_file": "source_path", "file_path": "path",
    "reference_locator": "locator", "evidence_text": "evidence", "citation_context": "context",
    "citation_direction": "direction", "path_length": "depth", "hop_count": "depth",
    "is_direct": "direct", "reason": "relation_reason", "bibliographic_metadata": "metadata",
}


SCHEMA_TYPES = {"object": dict, "array": list, "string": str, "integer": int,
                "number": (int, float), "boolean": bool, "null": type(None)}


def schema_issues(value, schema, path, root, depth=0):
    if depth > 64:
        yield {"path": path, "issue": "schema_depth_limit"}
        return
    if schema is False:
        yield {"path": path, "issue": "value_not_allowed"}
        return
    if not isinstance(schema, dict):
        return
    schema = local_ref(schema, root)
    if schema is None:
        yield {"path": path, "issue": "unresolved_schema_ref"}
        return
    for kind in ("allOf", "anyOf", "oneOf"):
        options = schema.get(kind)
        if not isinstance(options, list):
            continue
        evaluations = [list(schema_issues(value, item, path, root, depth + 1)) for item in options]
        passed = sum(not group for group in evaluations)
        if kind == "allOf":
            for group in evaluations:
                yield from group
        elif not (passed > 0 if kind == "anyOf" else passed == 1):
            yield {"path": path, "issue": "schema_branches_mismatch", "keyword": kind, "matched": passed}
    expected = [name for name in as_list(schema.get("type")) if isinstance(name, str) and name in SCHEMA_TYPES]
    if expected and not any(isinstance(value, SCHEMA_TYPES[name])
                            and (name not in ("integer", "number") or type(value) != bool) for name in expected):
        yield {"path": path, "issue": "wrong_type", "expected": expected, "actual": type(value).__name__}
        return
    if isinstance(schema.get("enum"), list) and value not in schema["enum"]:
        yield {"path": path, "issue": "unlisted_value"}
    if "const" in schema and value != schema["const"]:
        yield {"path": path, "issue": "constant_mismatch"}
    if isinstance(value, dict):
        for key in as_list(schema.get("required")):
            if isinstance(key, str) and key not in value:
                yield {"path": path + "." + key, "issue": "missing_required_field"}
        for key, entry in value.items():
            definitions = list(field_definitions(schema, key))
            if not definitions and schema.get("additionalProperties") is False:
                yield {"path": path + "." + key, "issue": "undeclared_field"}
                continue
            for definition in definitions or [schema.get("additionalProperties", True)]:
                yield from schema_issues(entry, definition, path + "." + key, root, depth + 1)
    if isinstance(value, list):
        if isinstance(schema.get("minItems"), int) and len(value) < schema["minItems"]:
            yield {"path": path, "issue": "too_few_items", "count": len(value), "minimum": schema["minItems"]}
        if isinstance(schema.get("maxItems"), int) and len(value) > schema["maxItems"]:
            yield {"path": path, "issue": "too_many_items", "count": len(value), "maximum": schema["maxItems"]}
        if isinstance(schema.get("items"), (dict, bool)):
            for index, entry in enumerate(value):
                yield from schema_issues(entry, schema["items"], f"{path}[{index}]", root, depth + 1)


def field_definitions(schema, key):
    properties = schema.get("properties", {})
    if key in properties:
        yield properties[key]
    for pattern, definition in schema.get("patternProperties", {}).items():
        try:
            matches = re.search(pattern, key)
        except re.error as exc:
            raise ValueError(f"invalid patternProperties expression: {pattern}") from exc
        if matches:
            yield definition


def shape_value(value, definition, root, depth=0):
    """Project retained values into explicit object properties without inventing values."""
    schema = local_ref(definition, root)
    if not isinstance(schema, dict) or depth > 64:
        return value
    if isinstance(value, list) and schema.get("type") == "object" and len(value) == 1:
        value = value[0]
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return [shape_value(item, schema["items"], root, depth + 1) for item in value]
    if not isinstance(value, dict):
        return value
    entries = dict(value)
    for key in schema.get("properties", {}):
        alias = ROW_ALIASES.get(key)
        if key not in entries and alias in value:
            entries[key] = value[alias]
    shaped = {}
    for key, entry in entries.items():
        declared = list(field_definitions(schema, key))
        if not declared and schema.get("additionalProperties") is False:
            continue
        for rule in declared or [schema.get("additionalProperties", True)]:
            entry = shape_value(entry, rule, root, depth + 1)
        shaped[key] = entry
    return shaped


MISSING = object()


def pointer(root, path):
    if not path.startswith("#/"):
        return None
    branch = root
    for part in path[2:].split("/"):
        key = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(branch, dict) or key not in branch:
            return None
        branch = branch[key]
    return branch


def local_ref(schema, root):
    seen = set()
    while isinstance(schema, dict) and "$ref" in schema:
        ref = schema["$ref"]
        if not isinstance(ref, str) or ref in seen:
            return None
        seen.add(ref)
        target = pointer(root, ref)
        if not isinstance(target, dict):
            return None
        schema = {**target, **{key: value for key, value in schema.items() if key != "$ref"}}
    return schema


def fields_of(contract):
    if not contract:
        return {}, None
    if isinstance(contract, list):
        raw = contract
    elif not isinstance(contract, dict):
        raise ValueError("output_contract must be an object or a field list")
    elif isinstance(contract.get("schema"), dict) or isinstance(contract.get("json_schema"), dict):
        return fields_of(contract.get("schema") or contract.get("json_schema"))
    elif ({"properties", "patternProperties", "$ref", "$schema"} & contract.keys()
          or contract.get("type") == "object"):
        schema = local_ref(contract, contract)
        if not isinstance(schema, dict):
            return {}, contract
        names = dict(schema.get("properties", {}))
        for name in as_list(schema.get("required")):
            if isinstance(name, str):
                names.setdefault(name, {})
        return names, schema
    elif any(key in contract for key in ("required_fields", "fields", "required")):
        raw = contract.get("fields", [])
        required = [*as_list(contract.get("required_fields")), *as_list(contract.get("required"))]
        if isinstance(raw, dict):
            raw = [{"name": name, **definition} if isinstance(definition, dict) else name
                   for name, definition in raw.items()]
        raw = as_list(raw) + required
    else:
        return contract, None
    fields = {}
    for entry in raw:
        if isinstance(entry, str):
            fields.setdefault(entry, {})
        elif isinstance(entry, dict):
            name = entry.get("name", entry.get("field"))
            if isinstance(name, str):
                fields[name] = {key: value for key, value in entry.items() if key not in ("name", "field")}
    return fields, None


def nested_path(data, path):
    if not path or not isinstance(path, str):
        return MISSING
    if path == ".":
        return data
    for key in path.split("."):
        if not isinstance(data, dict) or key not in data:
            return MISSING
        data = data[key]
    return data


def project_value(data, spec):
    if isinstance(spec, str):
        return nested_path(data, spec)
    if not isinstance(spec, dict):
        return MISSING
    if set(spec) == {"from", "items"}:
        rows = nested_path(data, spec["from"])
        if not isinstance(rows, list):
            return MISSING
        items = [project_value(row, spec["items"]) for row in rows]
        return items if all(item is not MISSING for item in items) else MISSING
    result = {}
    for key, selector in spec.items():
        value = project_value(data, selector)
        if value is not MISSING:
            result[key] = value
    return result if result else MISSING


def invalid_selectors(selector, roots, location=""):
    if isinstance(selector, str):
        if selector != "." and (not selector or (roots is not None and selector.split(".", 1)[0] not in roots)):
            yield {"path": location, "selector": selector, "issue": "unknown_result_root"}
    elif isinstance(selector, dict) and selector:
        if set(selector) == {"from", "items"}:
            yield from invalid_selectors(selector["from"], roots, location + ".from")
            yield from invalid_selectors(selector["items"], None, location + ".items")
        else:
            for key, definition in selector.items():
                yield from invalid_selectors(definition, roots, location + "." + key)
    else:
        yield {"path": location, "issue": "unsupported_selector"}


def required_fields(fields, schema):
    if schema is None:
        return set(fields)
    return {name for name in as_list(schema.get("required")) if isinstance(name, str)}


def plan_contract(contract, mapping, roots):
    fields, schema = fields_of(contract)
    projected = {}
    required = required_fields(fields, schema)
    for name in fields:
        selector = "case_id" if name == "case_id" else mapping.get(name, name if name in roots else CONTRACT_ALIASES.get(name))
        issues = list(invalid_selectors(selector, roots, "$." + name)) if selector is not None else []
        if selector is None:
            state = "needs_mapping" if name in required else "optional_unmapped"
        else:
            state = "invalid_mapping" if issues else "mapped"
        projected[name] = {"selector": selector, "status": state, "issues": issues}
    unknown_mapping_keys = sorted(set(mapping) - set(fields))
    return {"fields": projected, "strict_top_level": bool(schema and schema.get("additionalProperties") is False),
            "unused_mapping_keys": unknown_mapping_keys}


def render(canonical, contract, mapping):
    fields, schema = fields_of(contract)
    root_schema = (contract.get("schema") or contract.get("json_schema") or contract
                   if isinstance(contract, dict) else contract)
    config = plan_contract(contract, mapping, canonical.keys())
    output = dict(canonical)
    missing = []
    required = required_fields(fields, schema)
    for name, definition in fields.items():
        selector = config["fields"][name]["selector"]
        value = project_value(canonical, selector)
        missing_value = value is MISSING or (
            value is None and any(schema_issues(None, definition, "$." + name, root_schema)))
        if missing_value:
            output.pop(name, None)
            if name in required:
                missing.append(name)
                output[name] = None
            continue
        output[name] = value
    if schema is not None:
        output = shape_value(output, schema, root_schema)
    else:
        for name, definition in fields.items():
            if name in output:
                output[name] = shape_value(output[name], definition, root_schema)
    # The platform contract requires this identifier even when a supplied schema omits it.
    output["case_id"] = canonical["case_id"]
    if schema is None:
        issues = [issue for name, definition in fields.items() if isinstance(definition, dict) and name in output
                  for issue in schema_issues(output[name], definition, "$." + name, root_schema)]
    else:
        issues = list(schema_issues(output, schema, "$", root_schema))
    return output, missing, issues


def finalize_result(canonical, contract, mapping):
    payload, missing, issues = render(canonical, contract, mapping)
    found = {"unresolved_fields": missing, "issues": issues}
    if missing or issues:
        if missing:
            canonical["uncertainty"].append({"kind": "unresolved_contract_fields", "fields": missing})
        if issues:
            canonical["uncertainty"].append({"kind": "output_schema_issues", "issues": issues})
        if canonical["status"] == "complete":
            canonical["status"] = "partial"
        payload, missing, issues = render(canonical, contract, mapping)
    return payload, {"case_id": canonical["case_id"], "run_status": canonical["status"],
                     "compatible": not (missing or issues), "unresolved_fields": missing,
                     "issues": issues, "initial_projection": found,
                     "mapping": plan_contract(contract, mapping, canonical.keys())}
