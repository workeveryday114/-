#!/usr/bin/env python3
"""Check replayable evidence in an existing result without rerunning retrieval."""

import argparse
import json
from pathlib import Path
import sys

from abbreviations import definitions, phrase_terms
from boolean_query import parse as parse_boolean
from case_input import case_identifier, locate_case
from graph import declared_edges, native_edges, native_editorial_statuses
from rank import distinct_query_evidence, sentence_ends
from records import (METADATA, biomedical_accession, doi, metadata_fields, metadata_pointer, normalize,
                     plain, query_signature, read, source_fingerprint)
from snapshots import archived_responses


def scoped_path(path, input_dir, work_dir):
    candidate = Path(path)
    for original, provided in ((Path("/input"), input_dir), (Path("/app/work"), work_dir)):
        if candidate.is_relative_to(original):
            candidate = provided / candidate.relative_to(original)
            break
    candidate = candidate.resolve()
    if not any(candidate.is_relative_to(directory) for directory in (input_dir, work_dir)):
        raise ValueError("evidence path outside allowed input and work directories")
    return candidate


def pointer_value(document, pointer):
    if pointer == "/":
        return document
    if not pointer.startswith("/"):
        raise ValueError("invalid evidence pointer")
    for key in pointer[1:].split("/"):
        key = key.replace("~1", "/").replace("~0", "~")
        if isinstance(document, list):
            if not key.isdigit():
                raise ValueError("invalid array pointer")
            document = document[int(key)]
        else:
            document = document[key]
    return document


def metadata_anchors(row):
    evidence = row.get("metadata_evidence", {})
    for field in sorted(METADATA.keys() | evidence.keys()):
        if field in row or field in evidence:
            source = evidence.get(field) or {}
            yield field, row.get(field), source.get("path"), source.get("field_pointer"), source.get("pointer"), False
    for field, observations in row.get("metadata_conflicts", {}).items():
        for source in observations:
            yield field, source["value"], source["path"], source["pointer"], source.get("record_pointer"), True


def anchored_items(node):
    if isinstance(node, list):
        for item in node:
            yield from anchored_items(item)
    elif isinstance(node, dict):
        if "source" in node and "span" in node and "match" in node and isinstance(node["source"], dict):
            yield node["source"], node
        elif "path" in node and "pointer" in node and ("source_ids" in node or "editorial_status" in node):
            yield node, None
        for key, value in node.items():
            if key not in ("metadata_evidence", "field_pointers"):
                yield from anchored_items(value)


def verify_route(route, record_id):
    steps = route["path"]
    direction = route["direction"]
    node = route["seed_id"]
    if route["depth"] != len(steps) or len(steps) > 2:
        raise ValueError("citation path length differs from reported depth")
    if direction == "seed":
        if node != record_id or steps:
            raise ValueError("invalid seed citation path")
        return
    if direction not in ("backward", "forward") or not steps:
        raise ValueError("invalid direction or empty citation path")
    origin, destination = ("from", "to") if direction == "backward" else ("to", "from")
    missing = []
    for index, edge in enumerate(steps):
        if edge[origin] != node or edge["kind"] != "citation":
            raise ValueError("citation path is disconnected in its reported direction")
        for side, original in zip(("from", "to"), edge["evidence"]["source_ids"], strict=True):
            if doi(original) and doi(original) != edge[side]:
                raise ValueError("citation path replaces a source DOI")
        node = edge[destination]
        if index < len(steps) - 1 and destination in edge.get("missing_metadata_endpoints", []):
            missing.append(node)
    if node != record_id or missing != route.get("intermediate_metadata_unavailable", []):
        raise ValueError("citation path endpoint or missing intermediate metadata differs")


def import_metadata_anchors(plan):
    for event in plan.get("events", []):
        for field, change in event.get("changes", {}).items():
            for source in change.get("prior_evidence", []):
                yield event["record_id"], field, change["before"], source, True
            yield event["record_id"], field, change["after"], change["new_source"], False
        for field, versions in event.get("prior_conflicts", {}).items():
            for version in versions:
                for source in version["sources"]:
                    yield event["record_id"], field, version["value"], source, True


def audit_result(result, case, input_dir, work_dir):
    candidate_ids = [row["record_id"] for row in result["candidates"]]
    if len(candidate_ids) != len(set(candidate_ids)):
        raise ValueError("duplicate candidate record_id")
    if result["case_id"] != case_identifier(case):
        raise ValueError("result case_id differs from source case")
    if [row["rank"] for row in result["candidates"]] != list(range(1, len(candidate_ids) + 1)):
        raise ValueError("candidate ranks are not consecutive")
    documents, edge_index, status_index = {}, {}, {}
    checks = {"text_spans": 0, "metadata_locations": 0, "metadata_conflict_locations": 0, "graph_locations": 0,
              "publisher_locations": 0, "snapshot_outcomes": 0, "source_fingerprints": 0, "identity_links": 0, "query_bindings": 0, "pdf_locations": 0, "citation_paths": 0, "editorial_status_locations": 0, "boolean_query_plans": 0, "import_metadata_locations": 0, "query_ranking_evidence": 0, "screening_review_bindings": 0, "abbreviation_bindings": 0}
    issues = []
    normalized_records = {}
    for row in result["candidates"]:
        quality = row.get("relevance", {})
        if "distinct_query_evidence_count" in quality:
            if distinct_query_evidence(row.get("queries", [])) == quality["distinct_query_evidence_count"]:
                checks["query_ranking_evidence"] += 1
            else:
                issues.append({"check": "query_ranking_evidence", "record_id": row["record_id"],
                               "detail": "ranking count differs from the recorded distinct query passages"})
        for route in row.get("citation_paths", []):
            try:
                verify_route(route, row["record_id"])
                checks["citation_paths"] += 1
            except (ValueError, TypeError, KeyError) as exc:
                issues.append({"check": "citation_paths", "record_id": row["record_id"], "detail": str(exc)})
        for field, expected, location, pointer, record_pointer, conflict in metadata_anchors(row):
            check = "metadata_conflict_locations" if conflict else "metadata_locations"
            try:
                if not location or not pointer or expected is None:
                    raise ValueError("metadata value and source pointer are both required")
                path = scoped_path(location, input_dir, work_dir)
                if path not in documents:
                    documents[path] = read(path)
                parent, raw_key = pointer.rsplit("/", 1)
                if record_pointer:
                    parent = "" if record_pointer == "/" else record_pointer
                key = (path, parent)
                if key not in normalized_records:
                    raw = pointer_value(documents[path], parent or "/")
                    normalized_records[key] = normalize(raw, str(path), parent, {}) if isinstance(raw, dict) else None
                observed = normalized_records[key]
                if not observed or observed["source"]["field_pointers"].get(field) != pointer:
                    raise ValueError("pointer does not supply this bibliographic field")
                if observed.get("doi") and observed["doi"] != row.get("doi"):
                    raise ValueError("bibliographic source belongs to a different DOI")
                if type(observed[field]) is not type(expected) or observed[field] != expected:
                    raise ValueError("bibliographic value differs from retained source")
                for marker, check_name in (("publisher_locators", "publisher_locations"),
                                           ("pdf_locators", "pdf_locations")):
                    original = observed["source"].get(marker, {}).get(raw_key)
                    if original is None:
                        continue
                    if not conflict and row["metadata_evidence"][field].get(marker, {}).get(raw_key) != original:
                        raise ValueError("bibliographic anchor differs from retained document")
                    checks[check_name] += 1
                checks[check] += 1
            except (OSError, ValueError, IndexError, TypeError, KeyError) as exc:
                issues.append({"check": check, "record_id": row["record_id"], "field": field,
                               "path": location, "pointer": pointer, "detail": str(exc)})

    for record_id, field, expected, source, prior in import_metadata_anchors(result.get("import_state") or {}):
        pointer = source.get("pointer") if prior else source.get("field_pointer")
        try:
            path = scoped_path(source["path"], input_dir, work_dir)
            if path not in documents:
                documents[path] = read(path)
            parent = source["record_pointer"] if prior else source["pointer"]
            raw = pointer_value(documents[path], parent or "/")
            observed, raw_field = metadata_fields(raw)[field]
            if metadata_pointer("" if parent == "/" else parent, raw_field) != pointer:
                raise ValueError("import evidence does not resolve to the claimed field")
            if type(observed) is not type(expected) or observed != expected:
                raise ValueError("import change differs from the prior or current source")
            if not prior and doi(record_id) and doi(raw.get("doi") or raw.get("DOI")) not in ("", record_id):
                raise ValueError("import metadata belongs to a different DOI")
            checks["import_metadata_locations"] += 1
        except (OSError, ValueError, IndexError, AttributeError, TypeError, KeyError) as exc:
            issues.append({"check": "import_metadata_locations", "record_id": record_id, "field": field,
                           "path": source.get("path"), "pointer": pointer, "detail": str(exc)})

    decisions = result.get("coverage", {}).get("reviewed_decisions", {})
    for row in (*result["candidates"], *result.get("screening_log", [])):
        if not (review := row.get("screening_review")):
            continue
        record_id = row["record_id"]
        try:
            if decisions.get(record_id) != review["decision"] or not review["evidence"]:
                raise ValueError("screening decision differs from the decision log or lacks evidence")
            if "reason_codes" in row and review["decision"] in {"context", "exclude"}:
                if "reviewed_" + review["decision"] not in row["reason_codes"]:
                    raise ValueError("screening decision differs from the exclusion reason")
            for hit in review["evidence"]:
                source = hit["source"]
                if not any((entry["path"], entry["pointer"], entry["field_pointers"].get(hit["field"]))
                           == (source["path"], source["pointer"], source["field_pointer"])
                           for entry in row["sources"]):
                    raise ValueError("review quote is not bound to this record and field")
            checks["screening_review_bindings"] += 1
        except (ValueError, TypeError, KeyError) as exc:
            issues.append({"check": "screening_review_bindings", "record_id": record_id, "detail": str(exc)})

    abbreviation_plans = {}
    for query in result.get("query_plan", []):
        if not query.get("corpus_abbreviations"):
            continue
        checked_plans = set()
        for plan in query["corpus_abbreviations"]:
            try:
                pairs = {(short, phrase_terms(long)) for short, long, _, _ in definitions(plan["definition"]["match"])}
                key = (plan["short_form"], phrase_terms(plan["long_form"]))
                form = plan["query_form"]
                if key not in pairs or form not in {"abbreviation", "long_form"}:
                    raise ValueError("expanded names differ from the retained definition")
                checked_plans.add((*key, form))
                checks["abbreviation_bindings"] += 1
            except (ValueError, TypeError, KeyError) as exc:
                issues.append({"check": "abbreviation_bindings", "query_id": query.get("query_id"), "detail": str(exc)})
        abbreviation_plans[query.get("query_id")] = checked_plans
    for row in result["candidates"]:
        for observation in row.get("queries", []):
            for anchor in observation.get("match_evidence", []):
                if anchor.get("match_kind") != "corpus_defined_abbreviation":
                    continue
                try:
                    short = anchor["short_form"]
                    long = phrase_terms(anchor["long_form"])
                    pairs = abbreviation_plans.get(observation.get("query_id"), set())
                    match = anchor["match"]
                    if not ((short, long, "abbreviation") in pairs and phrase_terms(match) == long
                            or (short, long, "long_form") in pairs and match == short):
                        raise ValueError("candidate match has no corresponding definition")
                    checks["abbreviation_bindings"] += 1
                except (ValueError, TypeError, KeyError) as exc:
                    issues.append({"check": "abbreviation_bindings", "record_id": row["record_id"], "detail": str(exc)})

    checked = set()
    for source, annotation in anchored_items(result):
        pointer = source.get("field_pointer") or source.get("pointer")
        if annotation:
            check = "text_spans"
        else:
            check = "editorial_status_locations" if "editorial_status" in source else "graph_locations"
        key = (source.get("path"), pointer, check,
               tuple(annotation.get("span", [])) if annotation else (),
               annotation.get("match") if annotation else None,
               tuple(annotation.get("excerpt_span", [])) if annotation else (),
               annotation.get("excerpt") if annotation else None,
               annotation.get("sentence_bound") if annotation else None,
               tuple(source.get("source_ids", [])), source.get("relationship"),
               source.get("source_id"), source.get("editorial_status"), source.get("value"),
               (source.get("method_locator") or {}).get("url"), (source.get("method_locator") or {}).get("section"))
        if key in checked:
            continue
        checked.add(key)
        try:
            path = scoped_path(source["path"], input_dir, work_dir)
            if path not in documents:
                documents[path] = read(path)
            value = pointer_value(documents[path], pointer)
            if check == "text_spans":
                if annotation.get("field") == "method_evidence":
                    raw_locator = pointer_value(documents[path], pointer.rsplit("/", 1)[0])
                    recorded = {"url": raw_locator["url"].strip(), "section": plain(raw_locator["section"])}
                    if source.get("method_locator") != recorded or not pointer.endswith("/method_evidence/text"):
                        raise ValueError("method section or URL differs from the retained source")
                start, end = annotation["span"]
                retrieved = plain(value)
                if retrieved[start:end] != annotation["match"] or not 0 <= start < end <= len(retrieved):
                    raise ValueError("matched span differs from retained text")
                if annotation.get("sentence_bound") and any(start < stop < end for stop in sentence_ends(retrieved)):
                    raise ValueError("reported same-sentence evidence crosses a sentence boundary")
                start, end = annotation["excerpt_span"]
                if retrieved[start:end] != annotation["excerpt"] or not 0 <= start < end <= len(retrieved):
                    raise ValueError("excerpt span differs from retained text")
            elif check == "editorial_status_locations":
                if path not in status_index:
                    status_index[path] = set(native_editorial_statuses(documents[path]))
                status = (source["source_id"], pointer, source["editorial_status"], source["value"])
                if status not in status_index[path]:
                    raise ValueError("editorial status differs from the retained publication type")
            else:
                if path not in edge_index:
                    document = documents[path]
                    edge_index[path] = {(location, left, right, relationship)
                                        for generator in (declared_edges, native_edges)
                                        for left, right, location, _, relationship in generator(document)}
                edge = (pointer, *source["source_ids"], source["relationship"])
                if edge not in edge_index[path]:
                    raise ValueError("citation or relation endpoints differ from retained evidence")
            if source.get("publisher_locators"):
                record_pointer, key = pointer.rsplit("/", 1)
                bibliographic_record = pointer_value(documents[path], record_pointer)
                retained = bibliographic_record.get("publisher_fields", {}).get(key)
                if retained != source["publisher_locators"].get(key) or not retained:
                    raise ValueError("publisher line or tag differs from retained HTML")
                checks["publisher_locations"] += 1
            if source.get("pdf_locators"):
                record_pointer, key = pointer.rsplit("/", 1)
                row = pointer_value(documents[path], record_pointer)
                actual_locator = row.get("pdf_fields", {}).get(key)
                if not actual_locator or actual_locator != source["pdf_locators"].get(key):
                    raise ValueError("PDF bibliographic anchor differs from the retained first page or metadata")
                checks["pdf_locations"] += 1
            checks[check] += 1
        except (OSError, ValueError, IndexError, TypeError, KeyError) as exc:
            issues.append({"check": check, "path": source.get("path"), "pointer": pointer, "detail": str(exc)})
    plan = {entry["query_id"]: entry["text"] for entry in result.get("query_plan", [])}
    for query in result.get("query_plan", []):
        if "boolean_expression" not in query:
            continue
        try:
            if parse_boolean(query["text"]) != query["boolean_expression"]:
                raise ValueError("Boolean query tree differs from reported query text")
            checks["boolean_query_plans"] += 1
        except (ValueError, TypeError, KeyError) as exc:
            issues.append({"check": "boolean_query_plans", "query_id": query.get("query_id"), "detail": str(exc)})
    bindings = set()
    for row in result["candidates"]:
        for observation in row.get("queries", []):
            for source in observation.get("recorded_response", []):
                pointer = source.get("recorded_query_pointer")
                if pointer:
                    bindings.add((source["path"], pointer, source["recorded_query"], observation["query_id"]))
    for source_path, pointer, statement, query_id in sorted(bindings):
        try:
            path = scoped_path(source_path, input_dir, work_dir)
            if path not in documents:
                documents[path] = read(path)
            original = query_signature(pointer_value(documents[path], pointer))
            if not original or original != query_signature(statement) or original != query_signature(plan[query_id]):
                raise ValueError("retained query string differs from attributed query")
            checks["query_bindings"] += 1
        except (OSError, ValueError, IndexError, TypeError, KeyError) as exc:
            issues.append({"check": "query_bindings", "path": source_path, "pointer": pointer, "detail": str(exc)})
    for link in result.get("coverage", {}).get("identity_links", []):
        try:
            with_doi, without_doi = 0, 0
            for anchor in link["anchors"]:
                path = scoped_path(anchor["path"], input_dir, work_dir)
                if path not in documents:
                    documents[path] = read(path)
                raw = pointer_value(documents[path], anchor["id_field_pointer"])
                namespace = (plain(pointer_value(documents[path], anchor["namespace_field_pointer"]))
                             if "namespace_field_pointer" in anchor else anchor.get("namespace", ""))
                observed = biomedical_accession(f"{namespace}:{plain(raw)}" if namespace else raw)
                if not observed or observed != link["identifier"]:
                    raise ValueError("accession differs from the original field")
                if doi_pointer := anchor.get("doi_field_pointer"):
                    if doi(pointer_value(documents[path], doi_pointer)) != link["doi"]:
                        raise ValueError("linked DOI differs from the original field")
                    with_doi += 1
                else:
                    without_doi += 1
            if not (with_doi and without_doi):
                raise ValueError("accession bridge needs both source observations")
            checks["identity_links"] += 1
        except (OSError, ValueError, IndexError, TypeError, KeyError) as exc:
            issues.append({"check": "identity_links", "identifier": link.get("identifier"), "detail": str(exc)})
    for item in result.get("coverage", {}).get("source_fingerprints", []):
        try:
            path = scoped_path(item["path"], input_dir, work_dir)
            live = source_fingerprint(path)
            if any(item[field] != live[field] for field in ("sha256", "bytes")):
                raise ValueError("source bytes differ from the executed run")
            checks["source_fingerprints"] += 1
        except (OSError, ValueError, TypeError, KeyError) as exc:
            issues.append({"check": "source_fingerprints", "path": item.get("path"), "detail": str(exc)})
    for item in result.get("coverage", {}).get("source_assessment", []):
        try:
            path = scoped_path(item["path"], input_dir, work_dir)
            if path not in documents:
                documents[path] = read(path)
            supplied = {key: value for key, value in item.items() if key != "path"}
            if supplied not in archived_responses(documents[path]):
                raise ValueError("snapshot outcome differs from the retained response")
            checks["snapshot_outcomes"] += 1
        except (OSError, ValueError, IndexError, TypeError, KeyError) as exc:
            issues.append({"check": "snapshot_outcomes", "path": item.get("path"),
                           "pointer": item.get("pointer"), "detail": str(exc)})
    return {"case_id": result["case_id"], "verified": not issues, "checks": checks,
            "unique_evidence_files": len(documents), "issues": issues,
            "scope": "local source locations, citation and work-relation anchors, text spans and normalized candidate metadata and conflict values"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", type=Path)
    parser.add_argument("--result", type=Path, default=Path("/app/output/result.json"))
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        case_path = locate_case(args.case)
        report = audit_result(read(args.result), read(case_path), case_path.parent, args.work_dir.resolve())
    except (OSError, ValueError, IndexError, TypeError, KeyError) as exc:
        report = {"verified": False, "issues": [{"check": "result_structure", "detail": str(exc)}]}
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0 if report["verified"] else 1


if __name__ == "__main__":
    sys.exit(main())
