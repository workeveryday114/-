#!/usr/bin/env python3
"""Execute a source-bound literature search from case.json and retained inputs."""

import argparse
import csv
import json
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile

from boolean_query import parse as parse_boolean, uses_syntax
from case_input import WRAPPERS, case_identifier, locate_case, settings
from contract import finalize_result, plan_contract
from graph import graph_selection, graphs_from
from import_state import imports_from, snapshot_for
from question import (EMPIRICAL_REQUEST, JOURNAL_REQUEST, METHOD_DOCUMENT_REQUEST,
                      explicit_scope, focus_requirements, question_groups, scope_clauses)
from rank import as_list, merge, retrieve, review_records, variants
from records import folded, plain, normalize, query_signature, read, source_fingerprint, walk_records
from review_report import review_focus, write_review
from study_role import requires_original_data
from snapshots import archived_responses


SUPPORTED = {".json", ".jsonl", ".csv", ".tsv", ".xml", ".html", ".htm", ".pdf"}
SOURCE_KEYS = ("sources", "source_files", "materials", "files", "artifacts", "attachments",
               "input_files", "inputs", "provided_resources", "snapshots", "database_responses",
               "reference_graph", "citations", "import_state", "import_batch", "retained_sources")


def declared_files(value, provider=""):
    if isinstance(value, list):
        for entry in value:
            yield from declared_files(entry, provider)
    elif isinstance(value, str):
        if Path(value).suffix.lower() in SUPPORTED | {".txt", ".md"}:
            yield value, provider
    elif isinstance(value, dict):
        provider = plain(value.get("provider") or value.get("database") or value.get("source")) or provider
        path = next((value[key] for key in ("path", "file", "file_path", "relative_path", "local_path")
                     if isinstance(value.get(key), str)), None)
        if path:
            yield from declared_files(path, provider)
        elif not any(key in value for key in ("title", "DOI", "doi")):
            for key, entry in value.items():
                if key in SOURCE_KEYS or isinstance(entry, (list, dict)):
                    yield from declared_files(entry, provider)


def source_declarations(case, manifest, case_path, manifest_path):
    for origin, parent in ((case, case_path.parent), (manifest, manifest_path.parent if manifest_path else case_path.parent)):
        for layer in (origin, *(origin[field] for field in WRAPPERS if isinstance(origin.get(field), dict))):
            for key in SOURCE_KEYS:
                for reference, provider in declared_files(layer.get(key)):
                    yield reference, provider, parent, origin is manifest


def read_sources(case, manifest, case_path, manifest_path, ignored_paths=()):
    root = case_path.parent.resolve()
    found = {case_path.resolve(): (case, ""), root / "<manifest>": (manifest, "")}
    inputs = set()
    faults = []
    declarations = list(source_declarations(case, manifest, case_path, manifest_path))
    for reference, provider, parent, from_manifest in declarations:
        candidate = Path(reference)
        options = [candidate.resolve()] if candidate.is_absolute() else [
            (root / candidate).resolve(), (parent / candidate).resolve()]
        roots = (root, parent.resolve())
        allowed = [path for path in options if any(path.is_relative_to(base) for base in roots)
                   or (manifest_path is not None and candidate.is_absolute() and from_manifest
                       and path.is_relative_to(Path("/app/work")))]
        path = next((path for path in allowed if path.is_file()), None)
        if path is None:
            faults.append({"kind": "missing_or_out_of_scope_source", "path": reference})
            continue
        inputs.add(path)
        if path in found:
            continue
        if path.suffix.lower() not in SUPPORTED:
            faults.append({"kind": "requires_agent_extraction", "path": str(path)})
            continue
        try:
            found[path] = (read(path), provider)
        except (ValueError, OSError, SyntaxError) as exc:
            faults.append({"kind": "unreadable_source", "path": str(path), "detail": str(exc)})
    if not inputs and not declarations:
        # Fallback to files actually present beside the original case.
        for path in sorted(root.rglob("*")):
            if path.suffix.lower() not in SUPPORTED or not path.is_file() or not path.resolve().is_relative_to(root):
                continue
            if path.resolve() in found or path.resolve() in ignored_paths or path == manifest_path or re.search(
                    r"(?:^|[-_])(?:answer|gold|rubric|score|result)(?:[-_.]|$)", path.name, re.I):
                continue
            try:
                found[path.resolve()] = (read(path), "")
            except (ValueError, OSError, SyntaxError) as exc:
                faults.append({"kind": "unreadable_source", "path": str(path), "detail": str(exc)})
    rows, documents, catalog_documents = [], [], []
    import_setting = settings(case, manifest).get("import_state")
    prior_files = {Path(reference) for reference, _ in declared_files(import_setting)}
    for path, (data, provider) in found.items():
        if path.name == "<manifest>":
            if manifest_path is None:
                continue
            path = manifest_path
        path = str(path)
        documents.append((path, data))
        if any(Path(path) == reference or (not reference.is_absolute() and path.endswith("/" + str(reference)))
               for reference in prior_files):
            continue
        catalog_documents.append((path, data))
        context = {"provider": provider} if provider else {}
        for raw, pointer, provenance in walk_records(data, context=context):
            if row := normalize(raw, path, pointer, provenance):
                rows.append(row)
    return rows, documents, catalog_documents, faults


def queries_for(case, question, documents, concepts):
    queries = []
    for entry in as_list(case.get("queries") or case.get("query_plan")):
        if isinstance(entry, str):
            entry = {"text": entry}
        if not isinstance(entry, dict):
            continue
        text = query_signature(entry.get("text") or entry.get("query") or entry.get("q"))
        groups = [variants(group) for group in as_list(entry.get("groups") or entry.get("terms") or entry.get("words"))]
        groups = [group for group in groups if group]
        forbidden = variants(entry.get("exclude_terms"))
        if text or groups:
            query = {"text": text or " AND ".join(" OR ".join(group) for group in groups),
                     "groups": groups or [[text]], "purpose": plain(entry.get("purpose")) or "case query",
                     "exclude_terms": forbidden}
            if not groups and uses_syntax(text):
                query["groups"] = []
                try:
                    query["boolean_expression"] = parse_boolean(text)
                except ValueError as exc:
                    query["local_parse_error"] = str(exc)
            queries.append(query)
    if concepts:
        queries.append({"text": " AND ".join(name for name in concepts),
                        "groups": list(concepts.values()), "purpose": "all concept groups"})
        if len(concepts) > 1:
            for name, terms in concepts.items():
                queries.append({"text": name, "groups": [terms],
                                "purpose": "coverage check for " + name})
    if case.get("terms"):
        terms = case["terms"]
        queries.append({"text": " OR ".join(terms), "groups": [terms], "purpose": "case-supplied term recall"})
    declared_scope = explicit_scope(case.get("search_scope"))
    groups = question_groups(question)
    if groups or declared_scope:
        auto_scope = not queries and not case.get("reference_search")
        clauses = declared_scope or (scope_clauses(question) if auto_scope else [])
        queries.append({"text": question, "groups": list(groups.values()), "question_labels": list(groups),
                        "purpose": "current research question", "origin": "current_question",
                        "allow_discovery": auto_scope,
                        "focus_requirements": focus_requirements(question, groups) if auto_scope and not clauses else [],
                        "scope_clauses": clauses,
                        "scope_origin": "declared" if declared_scope else "question" if clauses else None})
        if auto_scope and not clauses and not queries[-1]["focus_requirements"]:
            recovery = case.get("recovery_query")
            if recovery is not None and (not isinstance(recovery, str) or not 1 <= len(plain(recovery)) <= 240):
                raise ValueError("recovery_query must be a nonempty search phrase of up to 240 characters")
            if recovery:
                queries[-1]["recovery_query"] = plain(recovery)

    captures = sorted({row["source"]["recorded_query"] for row in documents if row["source"].get("recorded_query")})
    prepared = {query_signature(query["text"]) for query in queries if not query.get("origin")}
    queries.extend({"text": capture, "groups": [], "purpose": "recorded source query", "origin": "retained_query"}
                   for capture in captures if query_signature(capture) not in prepared)
    result = []
    keys = set()
    for query in queries:
        key = (query_signature(query["text"]), tuple(tuple(group) for group in query["groups"]), tuple(query.get("exclude_terms", [])), query.get("origin"))
        if key not in keys:
            keys.add(key)
            result.append({"query_id": f"Q{len(result) + 1:02}", **query})
    return result


def atomic_json(path, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            json.dump(result, out, ensure_ascii=False, indent=2, allow_nan=False)
            out.write("\n")
            out.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def editable_cell(value):
    text = str(value) if value is not None else ""
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\r", "\t", "\n")):
        text = "'" + text
    return text


def write_candidates_tsv(path, candidates):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            fields = ("rank", "record_id", "title", "authors", "year", "venue", "doi", "source_path", "source_pointer")
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerow(fields)
            for row in candidates:
                title_source = row["metadata_evidence"]["title"]
                values = [row.get(key) for key in fields[:7]]
                values[3] = "; ".join(row.get("authors", []))
                writer.writerow([editable_cell(value) for value in [*values, title_source["path"],
                                                                    title_source["field_pointer"]]])
            stream.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return {"format":"tsv", "role":"ranked bibliography", "row_count":len(candidates), **source_fingerprint(path)}


def contract_for(case):
    if "output_contract" in case:
        return case["output_contract"]
    return next((case[key]["output_contract"] for key in WRAPPERS
                 if isinstance(case.get(key), dict) and "output_contract" in case[key]), None)


def dry_run(case, config, case_path, manifest, manifest_path, output, mapping):
    inputs = [{"path": location, "provider": provider} for location, provider, _, _ in
              source_declarations(case, manifest, case_path, manifest_path)]
    return {"status": "dry_run", "case_id": case_identifier(case), "case_path": str(case_path),
            "planned_result_path": str(output), "research_question": config["research_question"],
            "source_mode": "retained input corpus", "declared_sources": inputs,
            "constraints": config.get("constraints", {}),
            "concepts": config["concepts"], "requested_k": config["k"], "planned_queries": queries_for(
                config, config["research_question"], [], config["concepts"]),
            "reference_search": config.get("reference_search"),
            "contract": plan_contract(contract_for(case), mapping, base_result(None).keys()),
            "retrieval_executed": False, "result_written": False}


def add_reviews(path, case_id, config):
    packet = read(path)
    if (not isinstance(packet, dict) or type(packet.get("case_id")) is not type(case_id)
            or packet["case_id"] != case_id):
        raise ValueError("review file case_id must match case.json")
    additions = packet.get("screening_reviews")
    if not isinstance(additions, list) or not additions:
        raise ValueError("review file must contain a nonempty screening_reviews list")
    config["screening_reviews"] = as_list(config.get("screening_reviews")) + additions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", type=Path, help="Default: /input/case.json, /app/input/case.json, ./case.json")
    parser.add_argument("--out", type=Path, default=Path("/app/output/result.json"))
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="Print the plan and contract mapping without reading source payloads or writing output")
    parser.add_argument("--canonical-out", type=Path, help="Optional internal evidence JSON before output-contract projection")
    parser.add_argument("--diagnostics", type=Path, help="Optional output-contract diagnostics JSON")
    parser.add_argument("--table-out", type=Path, help="Write an editable ranked bibliography as TSV when requested")
    parser.add_argument("--review-out", type=Path, help="Write an optional offline screening review HTML")
    parser.add_argument("--reviews", type=Path, help="Apply reviewed judgments after checking their source quotes")
    args = parser.parse_args()
    destinations = [path.resolve() for path in
                    (args.out, args.canonical_out, args.diagnostics, args.table_out, args.review_out) if path]
    if len(destinations) != len(set(destinations)):
        parser.error("result, review, table, canonical evidence and diagnostics must have distinct paths")
    case_id = None
    case = {}
    contract = None
    mapping = {}
    try:
        case_path = locate_case(args.case)
        manifest_path = args.manifest.resolve() if args.manifest else None
        review_path = args.reviews.resolve() if args.reviews else None
        if set(destinations) & {case_path, manifest_path, review_path}:
            parser.error("output paths must not overwrite case, manifest or review input")
        loaded = read(case_path)
        case_id = case_identifier(loaded)
        case = loaded
        contract = contract_for(case)
        manifest = read(manifest_path) if manifest_path else {}
        if not isinstance(manifest, dict):
            raise ValueError("manifest must be a JSON object")
        if any(name in manifest for name in ("case_id", "caseId", "id")) and (
                identifier := case_identifier(manifest)) != case_id:
            raise ValueError(f"manifest case_id {identifier!r} differs from original input")
        mapping = manifest.get("contract_map", {})
        if not isinstance(mapping, dict):
            raise ValueError("contract_map must be an object")
        config = settings(case, manifest)
        if review_path:
            add_reviews(review_path, case_id, config)
        for reference, _, parent, _ in source_declarations(case, manifest, case_path, manifest_path):
            candidates = {(case_path.parent / reference).resolve(), (parent / reference).resolve()}
            if candidates.intersection(destinations):
                parser.error("output paths must not overwrite a declared source")
        if args.dry_run:
            report = dry_run(case, config, case_path, manifest, manifest_path, args.out, mapping)
            if args.table_out:
                report["planned_table_path"] = str(args.table_out)
            if args.review_out:
                report["planned_review_path"] = str(args.review_out)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        result = solve(case, manifest, case_path, manifest_path, config, {*destinations, review_path})
        if args.table_out:
            result["artifacts"].append(write_candidates_tsv(args.table_out, result["candidates"]))
        if not args.review_out:
            payload, diagnostics = finalize_result(result, contract, mapping)
    except (ValueError, OSError, TypeError, AttributeError, KeyError) as exc:
        if args.dry_run:
            print(json.dumps({"status": "error", "case_id": case_id, "error": str(exc),
                              "retrieval_executed": False, "result_written": False}, ensure_ascii=False))
            return 2
        result = base_result(case_id)
        result["errors"].append({"kind": "case_execution_failed", "detail": str(exc)})
        result["uncertainty"].append("Execution did not produce a retrievable candidate set.")
        result["change_log"].append({"action": "failed"})
        try:
            payload, diagnostics = finalize_result(result, contract, mapping if isinstance(mapping, dict) else {})
        except (ValueError, OSError, TypeError, AttributeError, KeyError) as failure:
            payload = result
            diagnostics = {"case_id": case_id, "compatible": False, "issues": [{"issue": str(failure)}]}
    report_error = None
    if args.review_out:
        try:
            preview = {**result, "uncertainty": result["uncertainty"].copy()}
            _, diagnostics = finalize_result(preview, contract, mapping)
            result["artifacts"].append(write_review(args.review_out, preview, diagnostics))
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
            report_error = str(exc)
            print(f"Unable to write review report: {exc}", file=sys.stderr)
        try:
            payload, diagnostics = finalize_result(result, contract, mapping)
        except (ValueError, OSError, TypeError, AttributeError, KeyError) as exc:
            payload = result
            diagnostics = {"case_id": case_id, "compatible": False, "issues": [{"issue": str(exc)}]}
    if args.diagnostics:
        diagnostics["review_focus"] = review_focus(result)
        if report_error:
            diagnostics["review_report_error"] = report_error
    try:
        atomic_json(args.out, payload)
        if args.canonical_out:
            atomic_json(args.canonical_out, result)
        if args.diagnostics:
            atomic_json(args.diagnostics, diagnostics)
    except (OSError, ValueError) as exc:
        print(f"Unable to write requested output: {exc}", file=sys.stderr)
        return 2
    print(f"{result['status']} | {len(result['candidates'])} candidates | {args.out}")
    return 2 if report_error else int(result["status"] == "error")


def base_result(case_id):
    return {"case_id": case_id, "research_question": "", "query_plan": [], "candidates": [],
            "sources": [], "relevance": [], "coverage": {}, "status": "error", "errors": [],
            "uncertainty": [], "change_log": [], "screening_log": [], "citation_graph": {},
            "import_state": None, "quality_review": {}, "artifacts": [],
            "process": {"source_mode": "retained input corpus", "queries": 0,
                        "remote_requests": 0, "observations": 0, "unique_records": 0}}


def query_contributions(plan, candidates, edges, source_assessment=()):
    tracked, local_seen, captured_seen = set(), set(), set()
    selected = {row["record_id"] for row in candidates}
    rounds = []
    for query in plan:
        matches = set(query["matched_ids"])
        local = set(query["local_match_ids"])
        captures = set(query["recorded_response_ids"])
        prior = len(tracked)
        query_wording = query_signature(query["text"])
        snapshots = [item for item in source_assessment if item.get("query") and query_signature(item["query"]) == query_wording]
        newly_observed = matches - tracked
        tracked.update(matches)
        if query.get("origin") == "current_question":
            snapshots = []
        rounds.append({"query_id": query["query_id"], "origin": query.get("origin", "explicit_plan"),
                       "matched": len(matches),
                       "local_match_count": len(local), "retained_response_count": len(captures),
                       **({"scope_verified_ids": query["scope_verified_ids"]}
                          if "scope_verified_ids" in query else {}),
                       "new_record_ids": sorted(newly_observed),
                       "new_local_record_ids": sorted(local - local_seen),
                       "new_retained_response_ids": sorted(captures - captured_seen),
                       "selected_record_ids": sorted(matches & selected),
                       "new_selected_ids": sorted(newly_observed & selected),
                       "cumulative_unique_before": prior, "cumulative_unique_after": len(tracked),
                       "matching_archived_outcomes": snapshots})
        if "local_status" in query:
            rounds[-1]["local_status"] = query["local_status"]
            rounds[-1]["local_unconfirmed_count"] = len(query["local_unconfirmed_ids"])
        local_seen.update(local)
        captured_seen.update(captures)
    return {"rounds": rounds,
            "selected_from_graph_only": sorted(row["record_id"] for row in candidates
                                               if (row["citation_evidence"] or row.get("citation_paths"))
                                               and row["record_id"] not in tracked),
            "retained_citation_edges": len(edges)}


def screening_focus(excluded, k):
    reviewable = {"required_concepts_unconfirmed", "required_passage_unconfirmed"}
    near = [row for row in excluded if set(row["reason_codes"]) <= reviewable
            and row["query_ids"] and row["concept_matches"]]
    near.sort(key=lambda row: (len(row["unconfirmed_concepts"]) + len(row.get("unconfirmed_passages", [])),
                               -len(row["concept_matches"]),
                               -sum(hit["field"] == "title" for hit in row["concept_matches"].values()),
                               row["record_id"]))
    return {"eligible_for_review": len(near), "records": near[:min(50, max(8, 2 * k))]}


def solve(case, manifest, case_path, manifest_path, config, ignored_paths=()):
    result = base_result(case_identifier(case))
    rows, documents, catalog_documents, faults = read_sources(case, manifest, case_path, manifest_path, ignored_paths)
    constraints = config.get("constraints") or {}
    if not isinstance(constraints, dict):
        result["uncertainty"].append({"kind": "constraints_require_structured_review", "value": constraints})
        constraints = {}
    question, concepts, k = config["research_question"], config["concepts"], config["k"]
    inferred_journal_type = not constraints.get("types") and bool(JOURNAL_REQUEST.search(question))
    if inferred_journal_type:
        constraints = {**constraints, "types": ["journal-article"]}
    queries = queries_for(config, question, rows, concepts)
    source_assessment = [{"path": path, **status} for path, document in catalog_documents
                         for status in archived_responses(document)]
    failed = [item for item in source_assessment if item["status"] in ("error", "needs_extraction")]
    faults.extend({"kind": "retained_source_" + item["status"], **item} for item in failed)
    planned_texts = {query_signature(query["text"]) for query in queries} | {query_signature(question)}
    recorded_empty = any(item["status"] == "empty" and item.get("query")
                         and query_signature(item["query"]) in planned_texts for item in source_assessment)
    records, ids = merge(rows)
    graph = graphs_from(catalog_documents, ids)
    ambiguous_accessions = {accession for row in records for conflict in row["identity_conflicts"]
                            for accession in conflict["accessions"]}
    explicit_graph = graph_selection(config.get("reference_search"), graph, ids, ambiguous_accessions)
    graph["reference_search"] = explicit_graph
    edges = graph["retained_edges"]
    unresolved = explicit_graph["blocked_links"] if explicit_graph else graph["unresolved_edges"]
    screening_reviews, review_faults = review_records(records, config.get("screening_reviews"), concepts, ids)
    faults.extend(review_faults)
    query_plan, candidates, excluded, review, eligible = retrieve(
        records, queries, concepts, constraints, edges, k, screening_reviews, explicit_graph,
        graph["work_relations"], graph["editorial_statuses"],
        empirical=bool(EMPIRICAL_REQUEST.search(question)),
        seeks_method_documents=bool(METHOD_DOCUMENT_REQUEST.search(question)),
        require_new_data=requires_original_data(question),
    )
    hits = sorted({name for row in candidates for name in row["concept_matches"]})
    background_roles = {"protocol_or_review", "secondary_or_modeling"}
    background = [row for row in review if (row.get("screening_assessment") or {}).get("role") in background_roles]
    pending = [row for row in review if (row.get("screening_assessment") or {}).get("role") not in background_roles]
    def review_row(row):
        keys = ("record_id", "title", "sources", "relevance", "queries", "citation_evidence",
                "screening_assessment", "question_focus")
        return {key: row[key] for key in keys if key in row}
    passage_pending = [row["record_id"] for row in excluded if row["query_ids"] and
                       "required_passage_unconfirmed" in row["reason_codes"]
                       and set(row["reason_codes"]) <= {"required_passage_unconfirmed", "required_concepts_unconfirmed"}]
    unresolved_queries = [{"query_id": query["query_id"], "state": query["local_status"],
                           "record_ids": query["local_unconfirmed_ids"], "detail": query.get("local_parse_error")}
                          for query in query_plan if query.get("local_status") in {"unsupported", "partial"}
                          and not query["recorded_response_ids"]]
    coverage = {
        "passage_review_pending": passage_pending,
        "source_fingerprints": [source_fingerprint(path) for path, _ in documents],
        "scope": "retained input corpus",
        "source_assessment": source_assessment,
        "retained_sources_read": sorted({row["source"]["path"] for row in rows}),
        "documents_inspected": [path for path, _ in documents],
        "observations": len(rows), "unique_records": len(records), "duplicates_merged": len(rows) - len(records),
        "requested_k": k, "returned_k": len(candidates), "eligible": eligible,
        "concepts_matched": hits, "concepts_unconfirmed": sorted(set(concepts).difference(hits)),
        "identity_links": [{"record_id": row["record_id"], **link}
                           for row in records for link in row["identity_links"]],
        "identity_conflicts": [{"record_id": row["record_id"], **conflict}
                               for row in records for conflict in row["identity_conflicts"]],
        "constraints_applied": constraints,
        "inferred_constraints": {"types": {"values": ["journal-article"], "source": "research_question"}}
                                if inferred_journal_type else {},
        "reviewed_decisions": {key: review["decision"] for key, review in screening_reviews.items()},
        "screening_focus": screening_focus(excluded, k),
        "reviewed_background": [row for row in excluded if "reviewed_context" in row["reason_codes"]],
        "query_contributions": query_contributions(query_plan, candidates, edges, source_assessment),
        "years_observed": sorted({row["year"] for row in candidates if row.get("year")}),
        "providers": sorted({source["provider"] for row in candidates for source in row["sources"]}),
        "review_queue": [review_row(row) for row in pending[:min(10, max(3, k))]],
        "review_pending_count": len(pending),
        "question_focus_gaps": [{"record_id": row["record_id"], "title": row["title"],
                                 "gaps": row["question_focus"]["gaps"]}
                                for row in review if row.get("question_focus", {}).get("gaps")],
        "background_evidence": [review_row(row) for row in background],
        "screening_counts": {"selected": len(candidates), "excluded_by_constraints": len(excluded),
                             "background_role": len(background), "insufficient_support": len(pending),
                             "unmatched_records": len(records) - len(excluded) - len(review) - eligible},
    }
    sources = [{"record_id": row["record_id"], "sources": row["sources"],
                "metadata_evidence": row["metadata_evidence"]} for row in candidates]
    state_setting = config.get("import_state")
    batch_setting = config.get("import_batch")
    import_context = (case, manifest, case_path, manifest_path)
    import_spec = snapshot_for(state_setting, documents, faults, "import_state", *import_context)
    import_batch = snapshot_for(batch_setting, documents, faults, "import_batch", *import_context)
    if (state_setting is not None and import_spec is None) or (batch_setting is not None and import_batch is None):
        import_plan = None
    else:
        import_plan = imports_from(import_spec, candidates, ids, import_batch, records)
    quality = {
        "scope": "retained input corpus",
        "checks": [{"record_id": row["record_id"], "fields_with_source": sorted(row["metadata_evidence"]),
                    "missing_metadata": row["missing_metadata"], "metadata_conflicts": row["metadata_conflicts"],
                    "distinct_sources": len({source["path"] for source in row["sources"]}),
                    "unresolved_constraints": row["unresolved_constraints"],
                    "editorial_updates": row["editorial_updates"]} for row in candidates],
        "editorial_statuses": graph["editorial_statuses"],
        "doi_format_valid": sum(bool(row.get("doi")) for row in candidates),
        "external_identifier_checks_performed": 0,
    }
    result.update(
        research_question=question, query_plan=query_plan, candidates=candidates,
        sources=sources, relevance=[{"record_id": row["record_id"], **row["relevance"]} for row in candidates],
        coverage=coverage, errors=faults, screening_log=excluded,
        citation_graph=graph,
        import_state=import_plan, quality_review=quality,
        process={"source_mode": "retained input corpus", "queries": len(query_plan),
                 "remote_requests": 0, "observations": len(rows), "unique_records": len(records)},
    )
    uncertainty = result["uncertainty"]
    if inferred := next((item for item in query_plan if item.get("allow_discovery")), None):
        focus_counts = {}
        for row in review:
            for name in row.get("question_focus", {}).get("gaps", {}):
                focus_counts[name] = focus_counts.get(name, 0) + 1
        if focus_counts and len(candidates) < k:
            uncertainty.append({"kind": "unconfirmed_question_focus", "review_records_by_condition": focus_counts})
        uncertainty.append({"kind": "inferred_search_scope", "matched": inferred["matched_labels"],
                            "unmatched": inferred["unmatched_labels"],
                            "detail": "Lexical scope inferred from the question over retained materials."})
    missing_data_collection = sum((row.get("screening_assessment") or {}).get("unconfirmed_condition")
                                  == "original_data_collection" for row in pending)
    if missing_data_collection:
        uncertainty.append({"kind": "original_data_collection_unconfirmed", "records_in_review": missing_data_collection})
    role_pending = [row["record_id"] for row in candidates
                    if (row.get("screening_assessment") or {}).get("role") == "undetermined"
                    and not row.get("screening_review")]
    if role_pending:
        uncertainty.append({"kind": "study_role_unconfirmed", "record_ids": role_pending})
    uncertainty.append("Coverage is limited to the retained sources. Relevance grades use lexical evidence and any documented screening reviews.")
    if not records and recorded_empty:
        uncertainty.append("A retained database response explicitly reported zero results.")
    elif not records:
        uncertainty.append("No usable bibliographic records were found in the input.")
    scope_defined = bool(concepts or explicit_graph is not None
                         or any("boolean_expression" in query and query["local_status"] == "checked"
                                for query in query_plan))
    if not scope_defined:
        uncertainty.append({"kind": "topic_facets_not_confirmed", "detail": "Add explicit concept groups for accurate screening."})
    if not queries and explicit_graph is None:
        uncertainty.append("No executable search query was available.")
    if len(candidates) < k:
        uncertainty.append({"kind": "requested_count_underfilled", "requested": k, "returned": len(candidates)})
    import_gap = bool(import_plan and import_plan["unresolved_records"])
    if import_gap:
        uncertainty.append({"kind": "unresolved_import_records", "count": import_plan["unresolved_records"]})
    if unresolved:
        uncertainty.append({"kind": "unresolved_citation_edges", "count": len(unresolved)})
    if coverage["concepts_unconfirmed"]:
        uncertainty.append({"kind": "unconfirmed_concept_coverage", "labels": coverage["concepts_unconfirmed"]})
    conflicts = [row["record_id"] for row in candidates if row["metadata_conflicts"]]
    if unresolved_queries:
        uncertainty.append({"kind": "unresolved_local_queries", "queries": unresolved_queries})
    if passage_pending:
        uncertainty.append({"kind": "scope_passage_unconfirmed", "record_ids": passage_pending})
    if coverage["identity_conflicts"]:
        uncertainty.append({"kind": "identifier_conflict",
                            "record_ids": [entry["record_id"] for entry in coverage["identity_conflicts"]]})
    if conflicts:
        uncertainty.append({"kind": "metadata_conflicts", "record_ids": conflicts})
    unresolved_constraints = [row["record_id"] for row in candidates if row["unresolved_constraints"]]
    if unresolved_constraints:
        uncertainty.append({"kind": "unconfirmed_constraints", "record_ids": unresolved_constraints})
    missing_seeds = bool(explicit_graph and explicit_graph["unresolved_seeds"])
    window_gap = bool(explicit_graph and explicit_graph["incomplete_windows"])
    seed_metadata_gap = bool(explicit_graph and explicit_graph["seed_metadata_unavailable"])
    graph_gap = missing_seeds or window_gap or seed_metadata_gap
    if seed_metadata_gap:
        uncertainty.append({"kind": "reference_seed_metadata_unavailable",
                            "seed_ids": explicit_graph["seed_metadata_unavailable"]})
    if missing_seeds:
        uncertainty.append({"kind": "unresolved_reference_seeds", "seed_ids": explicit_graph["unresolved_seeds"]})
    if window_gap:
        uncertainty.append({"kind": "source_windows_incomplete", "windows": explicit_graph["incomplete_windows"]})
    if not records or (not queries and explicit_graph is None):
        if recorded_empty and not records and not faults and explicit_graph is None:
            status = "empty"
        else:
            status = "error" if not query_plan and faults else "partial"
    elif not candidates:
        status = "partial" if faults or review or graph_gap or passage_pending or unresolved_queries or import_gap or (explicit_graph and unresolved) else "empty"
    elif faults or unresolved_queries or len(candidates) < k or coverage["concepts_unconfirmed"] or unresolved_constraints or conflicts or graph_gap or (explicit_graph and unresolved) or (
            not scope_defined) or role_pending or import_gap or coverage["identity_conflicts"]:
        status = "partial"
    else:
        status = "complete"
    result["status"] = status
    result["change_log"] = [
        {"action": "inspect_retained_sources", "paths": coverage["documents_inspected"]},
        {"action": "normalize_merge_metadata", "observations": len(rows), "unique_records": len(records)},
        {"action": "execute_screen_and_rank", "queries": len(query_plan), "excluded": len(excluded),
         "citation_edges": len(edges), "returned": len(candidates)},
    ]
    if explicit_graph is not None:
        if not query_plan:
            result["uncertainty"].append("The case was executed through the retained citation graph.")
        result["change_log"].append({"action": "follow_retained_citations", "seed_ids": explicit_graph["seed_ids"],
                                     "reachable_works": len(explicit_graph["reachable_works"])})
    if screening_reviews:
        result["change_log"].append({"action": "apply_verified_screening_reviews", "count": len(screening_reviews)})
    if result["import_state"] is not None:
        result["change_log"].append({"action": "propose_local_import", "changes_applied": 0})
    return result


if __name__ == "__main__":
    sys.exit(main())
