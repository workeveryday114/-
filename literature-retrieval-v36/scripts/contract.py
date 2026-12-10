"""Project the canonical result onto an explicitly declared case contract."""

import re

from rank import as_list


CONTRACT_ALIASES = {
    "question": "research_question", "research_scope": "coverage", "search_scope": "coverage",
    "queries": "query_plan", "search_queries": "query_plan", "query_log": "query_plan",
    "strategy": "query_plan", "search_strategy": "query_plan",
    "papers": "candidates", "ranked_papers": "candidates", "ranked_results": "candidates",
    "candidate_set": "candidates", "results": "candidates", "bibliography": "candidates",
    "deliverable": "candidates", "main_result": "candidates",
    "source_evidence": "sources", "evidence_map": "sources", "provenance": "sources",
    "relevance_assessment": "relevance", "relevance_ranking": "relevance", "ranking": "relevance",
    "limitations": "uncertainty", "gaps": "uncertainty", "warnings": "uncertainty",
    "execution_status": "status", "run_status": "status",
    "changes": "change_log", "change_record": "change_log",
    "screening": "screening_log", "exclusions": "screening_log", "screening_decisions": "screening_log",
    "citation_edges": "citation_graph.retained_edges", "citation_expansion": "citation_graph",
    "reference_results": "candidates", "work_relations": "citation_graph.work_relations",
    "reference_search": "citation_graph.reference_search",
    "incremental_import": "import_state", "import_plan": "import_state",
    "review_queue": "coverage.review_queue", "screening_focus": "coverage.screening_focus",
    "verification": "quality_review", "metadata_review": "quality_review",
    "query_iterations": "coverage.query_contributions", "iteration_log": "coverage.query_contributions",
    "omissions": "uncertainty", "search_log": "query_plan",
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
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return [shape_value(item, schema["items"], root, depth + 1) for item in value]
    if not isinstance(value, dict):
        return value
    shaped = {}
    for key, entry in value.items():
        declared = list(field_definitions(schema, key))
        if not declared and schema.get("additionalProperties") is False:
            continue
        for rule in declared or [schema.get("additionalProperties", True)]:
            entry = shape_value(entry, rule, root, depth + 1)
        shaped[key] = entry
    return shaped


MISSING = object()
CONTRACT_ALIASES.update({"id": "case_id", "caseId": "case_id", "process_log": "process",
                         "source_manifest": "coverage.documents_inspected"})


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
    config = plan_contract(contract, mapping, canonical.keys())
    output = dict(canonical)
    missing = []
    required = required_fields(fields, schema)
    for name, definition in fields.items():
        selector = config["fields"][name]["selector"]
        value = project_value(canonical, selector)
        missing_value = value is MISSING or (
            value is None and any(schema_issues(None, definition, "$." + name, contract)))
        if missing_value:
            output.pop(name, None)
            if name in required:
                missing.append(name)
                output[name] = None
            continue
        output[name] = value
    if schema is not None:
        output = shape_value(output, schema, contract)
    else:
        for name, definition in fields.items():
            if name in output:
                output[name] = shape_value(output[name], definition, contract)
    # The platform contract requires this identifier even when a supplied schema omits it.
    output["case_id"] = canonical["case_id"]
    if schema is None:
        issues = [issue for name, definition in fields.items() if isinstance(definition, dict) and name in output
                  for issue in schema_issues(output[name], definition, "$." + name, contract)]
    else:
        issues = list(schema_issues(output, schema, "$", contract))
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
