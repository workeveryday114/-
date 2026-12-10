"""Normalize documented case input representations without modifying source files."""

from pathlib import Path
import re

from records import plain


WRAPPERS = ("input", "inputs", "parameters", "retrieval")
ID_FIELDS = ("case_id", "caseId", "id")
QUESTION_FIELDS = ("research_question", "question", "query", "task_instruction", "instruction",
                   "task", "prompt", "description", "title")
DEFAULT_CASE_PATHS = (Path("/input/case.json"), Path("/app/input/case.json"), Path("case.json"))


def locate_case(explicit):
    if explicit is not None:
        return explicit.resolve()
    return next((path.resolve() for path in DEFAULT_CASE_PATHS if path.is_file()), DEFAULT_CASE_PATHS[0])


def case_identifier(case):
    if not isinstance(case, dict):
        raise ValueError("case.json must contain a JSON object")
    for key in ID_FIELDS:
        if key not in case:
            continue
        value = case[key]
        if (isinstance(value, str) and value.strip()) or type(value) is int:
            return value
        if key == "case_id":
            raise ValueError("invalid explicit case_id")
    raise ValueError("case_id missing (accepted aliases: caseId, id)")


def split_terms(value):
    if isinstance(value, str):
        fields = re.split(r"[,;|，；]", value)
    elif isinstance(value, list):
        fields = [item for item in value if isinstance(item, str)]
    else:
        fields = []
    return list(dict.fromkeys(plain(term) for term in fields if plain(term)))


def concept_groups(groups):
    if not groups:
        return {}
    if isinstance(groups, list):
        items = ((entry.get("name") or entry.get("label"), entry.get("terms", entry.get("values")))
                 for entry in groups if isinstance(entry, dict))
    elif isinstance(groups, dict):
        items = groups.items()
    else:
        raise ValueError("concepts or facets must supply named groups")
    output = {}
    for label, value in items:
        if not isinstance(label, str) or not label.strip():
            continue
        if isinstance(value, dict):
            value = value.get("terms", value.get("values"))
        terms = split_terms(value)
        if terms:
            output[label] = terms
    return output


def merge_constraints(original, additions):
    if not isinstance(original, dict):
        return original if original is not None else additions
    if not isinstance(additions, dict):
        return dict(original)
    combined = {**additions, **original}
    for name in ("required_concepts", "exclude_terms"):
        if name in original and name in additions:
            combined[name] = list(dict.fromkeys(split_terms(original[name]) + split_terms(additions[name])))
    for name, boundary in (("year_from", max), ("year_to", min)):
        if original.get(name) is not None and additions.get(name) is not None:
            combined[name] = boundary(int(original[name]), int(additions[name]))
    if "evidence_requirements" in original and "evidence_requirements" in additions:
        first, second = original["evidence_requirements"], additions["evidence_requirements"]
        if not isinstance(first, list) or not isinstance(second, list):
            raise ValueError("evidence_requirements must be a list")
        protected = {item.get("name") for item in first if isinstance(item, dict)}
        combined["evidence_requirements"] = first + [
            item for item in second if not isinstance(item, dict) or item.get("name") not in protected
        ]
    return combined


def settings(case, manifest):
    configured = dict(case)
    for key in WRAPPERS:
        if isinstance(case.get(key), dict):
            configured.update(case[key])
    base_constraints = configured.get("constraints")
    base_scope = configured.get("search_scope")
    base_concepts = concept_groups(configured.get("concepts") or configured.get("facets"))
    reference = configured.get("reference_search")
    case_limit = configured.get("k", configured.get("top_k"))
    for key in ("question", "research_question", "queries", "concepts", "facets", "terms", "keywords",
                "words", "constraints", "k", "top_k", "import_state", "import_batch",
                "screening_reviews", "reference_search", "search_scope", "recovery_query"):
        if key in manifest:
            configured[key] = manifest[key]
    if "constraints" in manifest:
        configured["constraints"] = merge_constraints(base_constraints, manifest["constraints"])
    if base_scope is not None:
        configured["search_scope"] = base_scope
    if reference is not None:
        configured["reference_search"] = reference
    question = next((plain(origin[key]) for origin in (manifest, configured) for key in QUESTION_FIELDS
                     if isinstance(origin.get(key), str) and plain(origin[key])), "")
    if "concepts" in manifest or "facets" in manifest:
        concepts = {**base_concepts, **concept_groups(manifest.get("concepts") or manifest.get("facets"))}
        if isinstance(base_constraints, dict):
            for label in split_terms(base_constraints.get("required_concepts")):
                if label in base_concepts:
                    concepts[label] = base_concepts[label]
    else:
        concepts = base_concepts
    terms = split_terms(configured.get("terms") or configured.get("keywords") or configured.get("words"))
    k = int(case_limit if case_limit is not None else configured.get("k", configured.get("top_k", 10)))
    if not 1 <= k <= 500:
        raise ValueError("k must be between 1 and 500")
    config = {**configured, "research_question": question, "concepts": concepts, "terms": terms, "k": k}
    return config
