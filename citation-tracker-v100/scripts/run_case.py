#!/usr/bin/env python3
"""Citation tracking and related-work discovery Skill entry point.

Reads ``/input/case.json`` (or ``--case``), reads the retained materials, builds
a directional citation graph, resolves identities and versions, expands at most
two hops, computes evidence paths and related-work edges, audits the result, and
writes ``/app/output/result.json`` (or ``--out``).

The script is offline: it never calls Crossref, Europe PMC, OpenAlex or a
publisher.  If the case only provides a URL, that is recorded as a gap.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

from core import (
    arxiv_id,
    extract_year,
    openalex_id,
    clamp,
    doi,
    json_dumps,
    json_pointer,
    normalized_title,
    plain,
    pmcid,
    pmid,
    sha1_short,
    source_fingerprint,
    stable_key,
    unique,
    utc_now,
)
import audit
import case_input
import contract as contract_module
import expand as expand_module
import graph as graph_module
import identity
import rank
import sources

DEFAULT_OUT = Path("/app/output/result.json")
DEFAULT_WORK = Path("/app/work")
DEFAULT_INPUT = Path("/input")


# ---------------------------------------------------------------------------
# Base result


def base_result(case_id):
    return {
        "case_id": case_id,
        "task": "citation_tracking",
        "research_question": None,
        "seeds": [],
        "edges": [],
        "candidates": [],
        "version_clusters": [],
        "metadata_conflict_clusters": [],
        "paths": [],
        "related_edges": [],
        "coverage": {},
        "errors": [],
        "uncertainty": [],
        "status": "error",
        "process": {"source_mode": "retained input corpus", "remote_requests": 0,
                    "model_requests": 0, "runtime_seconds": 0},
        "change_log": [],
        "quality_review": {},
        "citation_graph": {"seeds": [], "retained_edges": [], "reference_edges": [], "forward_edges": [],
                           "related_edges": [], "unresolved_edges": [], "paths": []},
    }


# ---------------------------------------------------------------------------
# Record preparation


def _record_completeness(record):
    if record.get("metadata_completeness"):
        return record["metadata_completeness"]
    if record.get("role") == "reference_stub" or record.get("extra", {}).get("role") == "reference_stub":
        return "reference_only"
    title = plain(record.get("title"))
    authors = record.get("authors") or []
    year = record.get("year")
    venue = plain(record.get("venue"))
    has_id = bool(record.get("doi") or record.get("pmid") or record.get("pmcid") or record.get("arxiv"))
    if title and authors and year:
        return "full" if venue and has_id else "partial"
    if title or has_id:
        # A document-level record with a title or persistent identifier is
        # enough to traverse its reference list; it is partial metadata, not a
        # reference-only stub.  Explicit stubs are caught above.
        return "partial"
    return "minimal"


def _assign_global_records(materials):
    records = []
    local_map = {}
    for material in materials:
        for local_index, record in enumerate(material["records"]):
            record["global_index"] = len(records)
            record["metadata_completeness"] = _record_completeness(record)
            record["material_path"] = material["path"]
            local_map[(material["path"], material.get("base_pointer", ""), local_index)] = len(records)
            records.append(record)
    return records, local_map


def _source_from_case(case_path, pointer, evidence):
    return {"path": str(case_path), "locator": pointer or "/", "pointer": pointer or "/",
            "locator_kind": "json_pointer", "provider": "case.json",
            "field_pointers": {}}


def _seed_record(seed, case_path):
    doi_value = seed.get("doi") or (seed["value"] if seed.get("kind") == "doi" else "")
    title = plain(seed.get("title"))
    authors = seed.get("authors") or []
    year = seed.get("year")
    source = _source_from_case(case_path, seed.get("pointer"), seed.get("evidence") or title or doi_value)
    record = {
        "title": title,
        "authors": sources._author_names(authors) if authors else [],
        "year": extract_year(year),
        "venue": "",
        "volume": "", "issue": "", "pages": "", "type": "",
        "abstract": "",
        "doi": doi(doi_value),
        "pmid": pmid(seed.get("pmid", "")),
        "pmcid": pmcid(seed.get("pmcid", "")),
        "arxiv": arxiv_id(seed.get("arxiv", "")),
        "openalex": openalex_id(seed.get("openalex", "")),
        "version_status": sources.classify_version({"doi": doi(doi_value), "title": title, "venue": "",
                                                    "type": "", "source": {"provider": "case.json"}}),
        "affiliations": [], "keywords": [], "datasets": [], "methods": [],
        "source": source,
        "evidence": seed.get("evidence", ""),
        "role": "seed",
        "extra": {},
        "global_index": None,
        "metadata_completeness": "partial" if title and authors and year else (
            "reference_only" if title or doi_value else "minimal"),
    }
    return record


def _find_record(records, identifier="", title="", authors=None, year=None):
    identifier = plain(identifier)
    year = extract_year(year)
    identifier_field = ""
    target = ""
    if identifier:
        if doi(identifier):
            identifier_field = "doi"
            target = doi(identifier)
            matches = [record for record in records if record.get("doi") == target]
        elif pmcid(identifier):
            identifier_field = "pmcid"
            target = pmcid(identifier)
            matches = [record for record in records if record.get("pmcid") == target]
        elif pmid(identifier):
            identifier_field = "pmid"
            target = pmid(identifier)
            matches = [record for record in records if record.get("pmid") == target]
        elif arxiv_id(identifier):
            identifier_field = "arxiv"
            target = arxiv_id(identifier)
            matches = [record for record in records if record.get("arxiv") == target]
        elif openalex_id(identifier):
            identifier_field = "openalex"
            target = openalex_id(identifier)
            matches = [record for record in records if plain(record.get("openalex")).upper() == target]
        else:
            matches = []
        if matches:
            # Multiple observations of the same identifier describe one work;
            # prefer the most complete observation and let identity merging keep
            # the rest as provenance.
            return max(matches, key=lambda record: (
                {"full": 3, "partial": 2, "reference_only": 1, "minimal": 0}.get(
                    record.get("metadata_completeness"), 0),
                bool(record.get("title")), bool(record.get("authors")), bool(record.get("year")),
                -int(record.get("global_index") or 0)))
    if title:
        normalized = normalized_title(title)
        candidates = [record for record in records if normalized_title(record.get("title")) == normalized
                      and (not identifier_field or record.get(identifier_field) in (None, "", target))
                      and (not year or not record.get("year")
                           or abs(year - record["year"]) <= 1)]
        if candidates and authors:
            first = identity._first_author_key({"authors": sources._author_names(authors)})
            candidates = [record for record in candidates if not record.get("authors")
                          or identity._first_author_key(record) == first]
        document_candidates = [record for record in candidates
                               if record.get("metadata_completeness") in ("full", "partial")]
        candidates = document_candidates or candidates
        if len(candidates) == 1 and (not identifier_field or authors):
            return candidates[0]
    return None


def _ensure_stub(records, raw, hint, source, evidence, role="endpoint_stub", title=""):
    raw = plain(raw)
    hint = hint or {}
    if (raw and not (doi(raw) or pmid(raw) or pmcid(raw) or arxiv_id(raw)
                     or openalex_id(raw))
            and not any(plain(hint.get(key)) for key in ("doi", "pmid", "pmcid", "arxiv", "title",
                                                         "authors", "year"))
            and (raw.startswith("#") or raw.startswith("record:") or raw.isdigit())):
        return None
    identifier = raw or hint.get("doi") or hint.get("pmid") or hint.get("pmcid") or hint.get("arxiv") or ""
    found = _find_record(records, identifier=identifier, title=title or hint.get("title"),
                         authors=hint.get("authors"), year=hint.get("year"))
    if found is not None:
        return found["global_index"]
    record = {
        "title": plain(title or hint.get("title")),
        "authors": sources._author_names(hint.get("authors") or ""),
        "year": hint.get("year"),
        "venue": plain(hint.get("venue")),
        "volume": plain(hint.get("volume")), "issue": plain(hint.get("issue")),
        "pages": plain(hint.get("pages")), "type": plain(hint.get("type")),
        "abstract": "",
        "doi": doi(hint.get("doi") or raw),
        "pmid": pmid(hint.get("pmid")),
        "pmcid": pmcid(hint.get("pmcid")),
        "arxiv": arxiv_id(hint.get("arxiv")),
        "openalex": openalex_id(hint.get("openalex") or hint.get("paperId")),
        "version_status": sources.classify_version({"doi": doi(hint.get("doi") or raw),
                                                    "title": hint.get("title"), "venue": hint.get("venue"),
                                                    "type": hint.get("type"),
                                                    "source": {"provider": (source or {}).get("provider", "")}}),
        "affiliations": [], "keywords": [], "datasets": [], "methods": [],
        "source": source or {"path": "", "locator": "", "pointer": "", "provider": ""},
        "evidence": evidence,
        "role": role,
        "extra": {},
        "metadata_completeness": "reference_only" if (hint.get("title") or hint.get("doi") or raw) else "minimal",
    }
    record["global_index"] = len(records)
    records.append(record)
    return record["global_index"]


def _resolve_endpoints(records, local_map, materials):
    """Map parser-local record indices to global indices and create missing stubs."""
    unresolved_edges = []
    for material in materials:
        path = material["path"]
        for edge in material["edges"]:
            material_key = (path, material.get("base_pointer", ""))
            edge["from_record"] = (local_map.get((*material_key, edge.get("from_ref")))
                                   if edge.get("from_ref") is not None else None)
            edge["to_record"] = (local_map.get((*material_key, edge.get("to_ref")))
                                 if edge.get("to_ref") is not None else None)
            from_hint = edge.get("from_hint") or {}
            if edge["from_record"] is None and any(plain(value) for value in (
                    edge.get("from_raw"), from_hint.get("doi"), from_hint.get("pmid"),
                    from_hint.get("pmcid"), from_hint.get("title"), from_hint.get("year"))):
                edge["from_record"] = _ensure_stub(records, edge.get("from_raw"), from_hint,
                                                   edge.get("source"), edge.get("evidence"),
                                                   role="citing_stub")
            to_hint = edge.get("target_hint") or {}
            if edge["to_record"] is None and any(plain(value) for value in (
                    edge.get("to_raw"), to_hint.get("doi"), to_hint.get("pmid"),
                    to_hint.get("pmcid"), to_hint.get("title"), to_hint.get("year"))):
                edge["to_record"] = _ensure_stub(records, edge.get("to_raw"), to_hint,
                                                 edge.get("source"), edge.get("evidence"),
                                                 role="reference_stub")
        for relation in material["relations"]:
            material_key = (path, material.get("base_pointer", ""))
            relation["from_record"] = (local_map.get((*material_key, relation.get("from_ref")))
                                       if relation.get("from_ref") is not None else None)
            relation["to_record"] = (local_map.get((*material_key, relation.get("to_ref")))
                                     if relation.get("to_ref") is not None else None)
            if relation["from_record"] is None and relation.get("from_raw"):
                relation["from_record"] = _ensure_stub(records, relation.get("from_raw"),
                                                       relation.get("target_hint") or {}, relation.get("source"),
                                                       relation.get("evidence"), role="relation_stub")
            if relation["to_record"] is None and relation.get("to_raw"):
                relation["to_record"] = _ensure_stub(records, relation.get("to_raw"),
                                                     relation.get("target_hint") or {}, relation.get("source"),
                                                     relation.get("evidence"), role="relation_stub")
    return unresolved_edges


def _seed_work_ids(seeds, records, record_to_work, case_path):
    resolved = []
    unresolved = []
    for seed in seeds:
        record = _find_record(records, identifier=seed.get("value") or seed.get("doi") or seed.get("pmid")
                              or seed.get("pmcid") or seed.get("arxiv"),
                              title=seed.get("title"), authors=seed.get("authors"), year=seed.get("year"))
        if record is None:
            record = _seed_record(seed, case_path)
            record["global_index"] = len(records)
            records.append(record)
            # Re-run is not possible here; the caller rebuilds identity after this function.
        resolved.append({"seed": seed, "record": record})
    return resolved, unresolved


# ---------------------------------------------------------------------------
# Result assembly


def _seed_payload(seed, record, work, case_path):
    retained_source = next((source for source in work.get("sources", []) if isinstance(source, dict)
                            and source.get("provider") != "case.json"), None)
    in_material = retained_source is not None
    if seed.get("kind") == "auto":
        in_material = True
    return {
        "id": work["work_id"],
        "work_id": work["work_id"],
        "doi": work.get("doi", ""),
        "pmid": work.get("pmid", ""),
        "pmcid": work.get("pmcid", ""),
        "arxiv": work.get("arxiv", ""),
        "openalex": work.get("openalex", ""),
        "title": work.get("title", ""),
        "authors": work.get("authors", []),
        "year": work.get("year"),
        "venue": work.get("venue", ""),
        "version_status": work.get("version_status", "unknown"),
        "identity_cluster": work.get("identity_cluster", ""),
        "in_material": in_material,
        "requested": {"kind": seed.get("kind"), "value": seed.get("value"), "pointer": seed.get("pointer")},
        "source": (record.get("source") if seed.get("kind") == "auto"
                   else {"path": str(case_path), "locator": seed.get("pointer", "/"),
                         "pointer": seed.get("pointer", "/"), "locator_kind": "json_pointer",
                         "provider": "case.json"}),
        "record_source": retained_source or record.get("source"),
        "metadata_sources": work.get("field_evidence", {}),
        "evidence": seed.get("evidence", ""),
        "resolution": "resolved" if in_material else "seed_declared_in_case",
        "versions": work.get("versions", []),
        "conflicts": work.get("conflicts", []),
        "flags": work.get("flags", []),
        "validity": work.get("validity", "valid"),
    }


def _coverage(result, case, materials, material_faults, declarations, records, works,
              graph, expansion, paths, related, seeds, seed_resolution, editorial, duplicates,
              direction, max_depth, wanted):
    seed_ids = [item["id"] for item in result["seeds"]]
    unresolved_edges = graph["unresolved_edges"]
    windows = [window for material in materials for window in material["windows"]]
    faults = [fault for material in materials for fault in material["faults"]]
    notes = [note for material in materials for note in material["notes"]]
    # A provider may expose only a count while another provider exposes the
    # complete list for the same work.  Reconcile per work and direction so a
    # superseded count window does not force a false "partial" status.
    work_alias = {}
    for work in works:
        for key, plural in (("doi", "dois"), ("pmid", "pmids"), ("pmcid", "pmcids"),
                            ("arxiv", "arxiv_ids"), ("openalex", "openalex_ids")):
            values = [work.get(key), *(work.get(plural) or [])]
            for value in values:
                text = plain(value).casefold()
                if text:
                    work_alias[text] = work["work_id"]
                    work_alias[text.split(":", 1)[-1]] = work["work_id"]

    def work_for_window(value):
        text = plain(value).casefold()
        if not text:
            return ""
        return work_alias.get(text) or work_alias.get(text.split(":", 1)[-1], "")

    complete_windows = {}
    for window in windows:
        if window.get("status") == "complete":
            work_id = work_for_window(window.get("requested_id"))
            if work_id:
                complete_windows[(work_id, window.get("direction"))] = window
    superseded_windows = []
    incomplete = []
    for window in windows:
        if window.get("status") != "partial":
            continue
        work_id = work_for_window(window.get("requested_id"))
        if work_id and (work_id, window.get("direction")) in complete_windows:
            superseded_windows.append({
                "direction": window.get("direction"), "requested_id": window.get("requested_id"),
                "reported_total": window.get("reported_total"), "captured": window.get("captured"),
                "superseded_by": (complete_windows[(work_id, window.get("direction"))].get("source") or {}),
            })
            continue
        incomplete.append(window)
    suppressed_notes = set()
    for note in notes:
        kind = note.get("kind")
        if kind not in ("forward_citations_not_retained", "references_not_retained"):
            continue
        direction = "forward" if kind == "forward_citations_not_retained" else "backward"
        work_id = work_for_window(note.get("work"))
        if work_id and (work_id, direction) in complete_windows:
            suppressed_notes.add(id(note))
    gaps = []
    for fault in material_faults:
        gaps.append({"kind": fault.get("kind", "material_fault"), "detail": fault.get("detail", ""),
                     "path": fault.get("path"), "pointer": fault.get("pointer")})
    for fault in faults:
        gaps.append({"kind": fault.get("kind", "material_fault"), "detail": fault.get("detail", ""),
                     "path": fault.get("path"), "locator": fault.get("locator")})
    for note in notes:
        if id(note) in suppressed_notes:
            continue
        kind = note.get("kind")
        if kind in ("references_not_retained", "forward_citations_not_retained", "no_reference_list",
                    "no_reference_section", "text_without_reference_section", "no_reference_entries"):
            gaps.append({"kind": kind, **{key: value for key, value in note.items() if key != "kind"}})
    if not graph["citation_edges"] and not graph["related_edges"]:
        gaps.append({"kind": "no_citation_edges",
                     "detail": "Materials were read but no usable citation or related edge was found."})
    if unresolved_edges:
        gaps.append({"kind": "unresolved_citation_edges", "count": len(unresolved_edges),
                     "detail": "Reference entries without enough metadata to identify a target; kept outside the graph."})
    if seeds:
        for item in result["seeds"]:
            if not item.get("in_material"):
                gaps.append({"kind": "seed_not_in_materials", "seed": item["id"],
                             "detail": "Seed was declared in case.json but no retained material record was found."})
    else:
        gaps.append({"kind": "no_seed", "detail": "No seed could be identified or selected."})
    if not materials:
        gaps.append({"kind": "no_materials",
                     "detail": "No readable retained material was found; seeds alone cannot support citation tracking."})
    seed_coverage = []
    for seed in seed_ids:
        item = {"seed": seed}
        for side, adjacency in (("backward", graph["outgoing"]), ("forward", graph["incoming"])):
            edges = adjacency.get(seed, ())
            matched = [window for window in windows if window.get("direction") == side
                       and work_for_window(window.get("requested_id")) == seed]
            complete = complete_windows.get((seed, side))
            state = ("complete_window" if complete and edges else
                     "explicit_zero" if complete and complete.get("reported_total") == 0 else
                     "partial_window" if matched else "observed" if edges else "unknown")
            item[side] = {"status": state, "direct_edges": len(edges), "windows": matched}
            if direction in ("both", side) and state == "unknown":
                gaps.append({"kind": side + "_direction_unavailable", "seed": seed,
                             "detail": f"No retained {side} edges or list for this seed. Coverage is unknown."})
        seed_coverage.append(item)
    availability = {side: any(item[side]["status"] != "unknown" for item in seed_coverage)
                    for side in ("backward", "forward")}
    for window in incomplete:
        gaps.append({"kind": "incomplete_window", "direction": window.get("direction"),
                     "reported_total": window.get("reported_total"), "captured": window.get("captured"),
                     "path": (window.get("source") or {}).get("path")})
    if expansion.get("truncated"):
        gaps.append({"kind": "expansion_truncated", "detail": "Node or branch budget stopped expansion."})
    version_duplicates = [item for item in duplicates
                          if item.get("reason") != "same_title_different_first_author"]
    if version_duplicates:
        gaps.append({"kind": "possible_unmerged_versions", "count": len(version_duplicates),
                     "detail": "Similar works were not merged without a DOI or explicit version relation; "
                               "see uncertainty."})
    if editorial.get("unresolved"):
        gaps.append({"kind": "unresolved_editorial_relations", "count": len(editorial["unresolved"])})
    by_direction = {"backward": 0, "forward": 0}
    for edge in graph["citation_edges"]:
        if edge["direction"] == "reference":
            by_direction["backward"] += 1
        elif edge["direction"] == "citation":
            by_direction["forward"] += 1
    by_path_type = {}
    for path in paths:
        key = path.get("path_type", "unknown")
        by_path_type[key] = by_path_type.get(key, 0) + 1
    by_source = {}
    for material in materials:
        provider = material.get("provider") or "unknown"
        by_source[provider] = by_source.get(provider, 0) + 1
    depth_distribution = {}
    for path in paths:
        depth_distribution[str(path["depth"])] = depth_distribution.get(str(path["depth"]), 0) + 1
    return {
        "seed_count": len(result.get("seeds", [])),
        "seed_count_requested": len(seeds),
        "seeds_resolved": sum(1 for item in result["seeds"] if item.get("in_material")),
        "seeds_declared_only": [item["id"] for item in result["seeds"] if not item.get("in_material")],
        "direction": direction,
        "max_depth": max_depth,
        "expanded_depth": expansion.get("depth_reached", 0),
        "nodes_visited": expansion.get("node_count", 0),
        "records": len(records),
        "works": len(works),
        "duplicates_merged": len(records) - len(works),
        "edges": len(result["edges"]),
        "citation_edges": len(graph["citation_edges"]),
        "related_edges": len(related),
        "suppressed_related_edges": graph.get("suppressed_related", []),
        "suppressed_related_count": len(graph.get("suppressed_related", [])),
        "unresolved_edges": len(unresolved_edges),
        "by_direction": by_direction,
        "by_path_type": by_path_type,
        "direction_availability": availability,
        "by_seed": seed_coverage,
        "by_source": by_source,
        "paths": len(paths),
        "path_depth_distribution": depth_distribution,
        "candidates": len(result["candidates"]),
        "candidates_eligible": wanted.get("eligible", len(result["candidates"])),
        "candidates_omitted": wanted.get("omitted", []),
        "candidates_excluded": wanted.get("excluded", []),
        "requested_k": wanted.get("k"),
        "layers": expansion.get("layers", []),
        "pruning": expansion.get("pruning", []),
        "stop_reasons": expansion.get("stop_reasons", []),
        "windows": windows,
        "incomplete_windows": incomplete,
        "superseded_windows": superseded_windows,
        "documents_inspected": [material["path"] for material in materials],
        "source_assessment": [sources.material_summary(material) for material in materials],
        "source_fingerprints": [material.get("fingerprint", {}) for material in materials],
        "declared_materials": [{key: value for key, value in item.items() if key != "raw"}
                               for item in declarations],
        "gaps": gaps,
        "identity": {
            "records": len(records),
            "works": len(works),
            "merged": len(records) - len(works),
            "identity_conflicts": identity_result_conflicts(works),
            "merges": [{"work_id": work["work_id"], "merge_evidence": work.get("merge_evidence", [])}
                       for work in works if work.get("merge_evidence")],
            "possible_duplicates": duplicates,
        },
        "editorial": editorial,
        "ranking_policy": wanted.get("ranking_policy", {}),
        "constraints": case_input.constraints(case),
        "scope": "retained input corpus only; no live remote coverage",
    }


def identity_result_conflicts(works):
    return [{"work_id": work["work_id"], "field": conflict.get("field"),
             "kind": conflict.get("kind"), "values": conflict.get("values")}
            for work in works for conflict in work.get("conflicts", [])]


def _uncertainty(gaps, works, duplicates, seed_resolution, auto_seed):
    output = []
    seen = set()
    for gap in gaps:
        key = (gap.get("kind"), gap.get("path"), gap.get("detail"), gap.get("seed"), gap.get("direction"))
        if key in seen:
            continue
        seen.add(key)
        if gap.get("kind") in {"unresolved_citation_edges", "seed_not_in_materials", "no_seed",
                               "forward_direction_unavailable", "backward_direction_unavailable",
                               "incomplete_window", "possible_unmerged_versions", "expansion_truncated",
                               "remote_source_not_fetched", "unreadable_source", "source_error",
                               "no_reference_list", "no_reference_section", "text_without_reference_section",
                               "references_not_retained", "forward_citations_not_retained",
                               "unresolved_editorial_relations", "missing_declared_material",
                               "no_materials", "no_citation_edges", "seed_not_found"}:
            output.append(dict(gap))
    for work in works:
        if work.get("conflicts"):
            output.append({"kind": "metadata_conflicts", "work_id": work["work_id"],
                           "fields": sorted({conflict.get("field") for conflict in work["conflicts"]})})
        if work.get("validity") not in (None, "valid"):
            output.append({"kind": "editorial_status", "work_id": work["work_id"],
                           "status": work["validity"]})
    for duplicate in duplicates:
        output.append({"kind": "possible_unmerged_version", "left": duplicate.get("left"),
                       "right": duplicate.get("right"), "reason": duplicate.get("reason"),
                       "detail": duplicate.get("detail")})
    if auto_seed:
        output.append({"kind": "seed_auto_selected",
                       "detail": "No seed field was present; a seed was selected from retained material.",
                       "seed": auto_seed.get("value"), "reason": auto_seed.get("reason")})
    for item in seed_resolution:
        if item.get("resolution") == "seed_declared_only":
            output.append({"kind": "seed_full_metadata_unavailable", "seed": item.get("id")})
    return output


def _status(graph, expansion, gaps, material_faults, seeds, audit_report, auto_seed):
    critical = [gap for gap in gaps if gap.get("kind") in audit.CRITICAL_GAPS]
    if not seeds:
        return "error"
    if not graph["citation_edges"] and not graph["related_edges"]:
        if material_faults or critical:
            return "partial"
        return "empty"
    if not graph["citation_edges"] and graph["related_edges"]:
        return "partial"
    parser_faults = {
            "jats_article_missing", "jats_article_meta_missing", "xml_parse_error",
            "pdf_unreadable", "pdf_no_text_layer", "ocr_failed", "ocr_unavailable",
            "reference_section_partially_segmented", "unsupported_format",
            "pubmed_article_missing", "html_parse_error", "html_metadata_missing",
    }
    if critical or material_faults or any(gap.get("kind") in parser_faults
                                        or gap.get("kind", "").endswith("_unrecognised") for gap in gaps):
        return "partial"
    if any(window.get("status") == "partial" for window in expansion.get("windows", []) or []):
        return "partial"
    if audit_report and not audit_report.get("ok"):
        return "partial"
    if auto_seed:
        return "partial"
    if expansion.get("truncated"):
        return "partial"
    return "complete"


# ---------------------------------------------------------------------------
# Main solve


def solve(case, case_path, config):
    started = time.time()
    case_id = case_input.case_identifier(case)
    result = base_result(case_id)
    inputs = case_input.unwrap(case)
    result["research_question"] = inputs.get("research_question") or inputs.get("question")
    direction = config.get("direction") or case_input.direction(case)
    max_depth = config.get("max_depth") or case_input.max_depth(case)
    wanted_k = config.get("k") if config.get("k") is not None else case_input.requested_k(case)
    contract_spec = case_input.output_contract(case)
    mapping = case_input.contract_mapping(case, config.get("contract_map"))
    materials = []
    declarations, material_faults, all_declarations = case_input.prepare_materials(
        case, case_path, config.get("input_dir"), config.get("work_dir"),
        auto_discover=config.get("auto_discover", True), exclude_paths=config.get("exclude_paths", ()))
    for declaration in declarations:
        if declaration.get("inline"):
            material = sources.new_material(declaration["path"], provider=declaration.get("provider", "case inline"),
                                            raw=declaration["raw"],
                                            base_pointer=declaration.get("base_pointer", ""))
            material["kind"] = "inline"
            try:
                sources.parse_json(material)
            except (ValueError, TypeError, AttributeError, RecursionError) as exc:
                sources._fault(material, "unreadable_source", f"{type(exc).__name__}: {exc}",
                               locator=declaration.get("base_pointer", ""))
            material["fingerprint"] = source_fingerprint(declaration["path"])
            materials.append(material)
        else:
            materials.append(sources.read_source(declaration["path"], declaration.get("provider", "")))
    records, local_map = _assign_global_records(materials)
    seed_specs = case_input.seeds(case)
    auto_seed = None
    if not seed_specs:
        auto_seed = _auto_seed(records, materials)
        if auto_seed:
            seed_specs = [auto_seed["seed"]]
    seed_records = []
    for seed in seed_specs:
        record = _find_record(records, identifier=seed.get("value") or seed.get("doi") or seed.get("pmid")
                              or seed.get("pmcid") or seed.get("arxiv"),
                              title=seed.get("title"), authors=seed.get("authors"), year=seed.get("year"))
        if record is None:
            record = _seed_record(seed, case_path)
            record["global_index"] = len(records)
            records.append(record)
            record["metadata_completeness"] = _record_completeness(record)
        else:
            # The case may declare two accessions for one seed (e.g. DOI and
            # PMID).  Treat both as declared seed metadata so the two retained
            # observations can be bridged during identity resolution.
            for field in ("doi", "pmid", "pmcid", "arxiv", "openalex"):
                declared = seed.get(field)
                if not declared:
                    continue
                parsed = (doi(declared) if field == "doi" else pmcid(declared) if field == "pmcid"
                          else pmid(declared) if field == "pmid" else arxiv_id(declared)
                          if field == "arxiv" else openalex_id(declared))
                if parsed and not record.get(field):
                    record[field] = parsed
                    record.setdefault("extra", {}).setdefault("seed_declared_ids", {})[field] = seed.get("pointer", "")
                elif parsed and record.get(field) and record.get(field) != parsed:
                    record.setdefault("extra", {}).setdefault("seed_identifier_conflicts", []).append({
                        "field": field, "declared": parsed, "observed": record.get(field),
                        "pointer": seed.get("pointer", "")})
            if seed.get("title") and not record.get("title"):
                record["title"] = plain(seed["title"])
            if seed.get("authors") and not record.get("authors"):
                record["authors"] = sources._author_names(seed["authors"])
            if seed.get("year") and not record.get("year"):
                record["year"] = seed["year"]
        seed_records.append({"seed": seed, "record": record})
    _resolve_endpoints(records, local_map, materials)
    relations = [relation for material in materials for relation in material["relations"]]
    identity_result = identity.build_works(records, relations)
    works = identity_result["works"]
    work_index = identity_result["work_index"]
    record_to_work = identity_result["record_to_work"]
    editorial = identity.apply_editorial_relations(works, record_to_work, relations)
    seed_items = []
    seed_work_ids = []
    seen_seed_works = set()
    for item in seed_records:
        work_id = record_to_work.get(item["record"]["global_index"])
        if not work_id:
            continue
        if work_id in seen_seed_works:
            continue
        seen_seed_works.add(work_id)
        work = work_index[work_id]
        seed_items.append(_seed_payload(item["seed"], item["record"], work, case_path))
        seed_work_ids.append(work_id)
    result["seeds"] = seed_items
    if not seed_work_ids:
        result["status"] = "error"
        result["errors"].append({"kind": "no_resolvable_seed",
                                 "detail": "No seed could be resolved to a work or a declared seed record."})
        result["coverage"] = {"gaps": [{"kind": "no_seed", "detail": "No resolvable seed"}]}
        return _finish(result, case, case_path, contract_spec, mapping, materials, work_index,
                       time.time() - started, config)
    material_edges = [edge for material in materials for edge in material["edges"]]
    graph = graph_module.build_graph(material_edges, work_index, record_to_work, set(seed_work_ids))
    expansion = expand_module.expand(seed_work_ids, graph, direction, max_depth)
    expansion["windows"] = [window for material in materials for window in material["windows"]]
    paths = expansion["paths"]
    graph_module.attach_paths_to_works(works, paths)
    focus = set(seed_work_ids) | set(expansion.get("discovery", {}))
    declared_related = list(graph.get("related_edges", []))
    direct_works = {path["to"] for path in paths if path.get("depth") == 1}
    suppressed_related = []
    discovered_related = graph_module.related_edges(
        works, graph, set(seed_work_ids), focus_works=focus,
        direct_works=direct_works, suppressed_out=suppressed_related)
    related_by_key = {(edge["from"], edge["to"], edge["relation_type"]): edge
                      for edge in confirmed_related(declared_related)
                      if edge.get("relation_type") and (edge["from"] in focus or edge["to"] in focus)}
    for edge in discovered_related:
        key = (edge["from"], edge["to"], edge["relation_type"])
        related_by_key.setdefault(key, edge)
    related = sorted(related_by_key.values(), key=lambda item: (item["from"], item["to"], item["relation_type"]))
    graph["related_edges"] = related
    graph["suppressed_related"] = suppressed_related
    duplicates = identity.possible_duplicates(works)
    duplicates_by_work = {}
    for duplicate in duplicates:
        duplicates_by_work.setdefault(duplicate["left"], []).append(duplicate)
        duplicates_by_work.setdefault(duplicate["right"], []).append(duplicate)
    candidates_result = rank.build_candidates(work_index, seed_work_ids, graph, expansion, paths, related,
                                              duplicates_by_work, wanted_k)
    result["edges"] = sorted(graph["citation_edges"] + related,
                             key=lambda item: (item.get("from", ""), item.get("to", ""), item.get("direction", "")))
    result["candidates"] = candidates_result["candidates"]
    result["paths"] = paths
    result["related_edges"] = related
    result["version_clusters"] = _version_clusters(works)
    result["metadata_conflict_clusters"] = _metadata_conflict_clusters(works)
    result["coverage"] = _coverage(result, case, materials, material_faults, all_declarations, records, works,
                                   graph, expansion, paths, related, seed_specs, seed_items, editorial,
                                   duplicates, direction, max_depth,
                                   {**candidates_result, "k": wanted_k})
    result["errors"] = _errors(material_faults, materials)
    gaps = result["coverage"]["gaps"]
    result["uncertainty"] = _uncertainty(gaps, works, duplicates, seed_items, auto_seed)
    result["status"] = _status(graph, {**expansion, "windows": result["coverage"]["incomplete_windows"]},
                               gaps, material_faults, seed_work_ids, None, auto_seed)
    seed_work_ids = set(seed_work_ids)
    result["citation_graph"] = {
        "seeds": [item["id"] for item in result["seeds"]],
        "retained_edges": graph["citation_edges"],
        "reference_edges": [edge for edge in graph["citation_edges"]
                            if "reference" in edge.get("observed_via", [])],
        "forward_edges": [edge for edge in graph["citation_edges"]
                          if "citation" in edge.get("observed_via", []) or edge["to"] in seed_work_ids],
        "related_edges": related,
        "metadata_conflict_clusters": result.get("metadata_conflict_clusters", []),
        "suppressed_related_edges": graph.get("suppressed_related", []),
        "unresolved_edges": graph["unresolved_edges"],
        "paths": paths,
        "direction_availability": result["coverage"].get("direction_availability", {}),
    }
    result["process"].update({
        "runtime_seconds": round(time.time() - started, 3),
        "files_read": len(materials),
        "bytes_read": sum((material.get("fingerprint") or {}).get("bytes", 0) for material in materials),
        "records_read": len(records),
        "remote_requests": 0,
        "model_requests": 0,
        "finished_at": utc_now(),
    })
    result["change_log"].append({"at": utc_now(), "kind": "initial_run",
                                 "detail": f"Read {len(materials)} retained material(s); "
                                           f"{len(result['edges'])} resolved edge(s)."})
    return _finish(result, case, case_path, contract_spec, mapping, materials, work_index,
                   time.time() - started, config)


def _auto_seed(records, materials):
    """Pick a seed only when the case did not supply one, with a recorded reason."""
    candidates = []
    for record in records:
        role = record.get("role") or (record.get("extra") or {}).get("role")
        if role in ("reference_stub", "endpoint_stub", "relation_stub", "citing_stub"):
            continue
        score = 0
        score += 3 if record.get("title") else 0
        score += 2 if record.get("authors") else 0
        score += 2 if record.get("year") else 0
        score += 2 if record.get("doi") else 0
        for material in materials:
            if material.get("path") == record.get("material_path"):
                score += sum(1 for edge in material.get("edges", [])
                             if edge.get("from_ref") == record.get("local_index"))
        candidates.append((score, record))
    if not candidates:
        return None
    score, record = max(candidates, key=lambda item: (item[0], str(item[1].get("doi") or "")))
    if score < 5:
        return None
    seed = {
        "kind": "auto", "value": record.get("doi") or record.get("title") or record.get("pmid"),
        "doi": record.get("doi", ""), "pmid": record.get("pmid", ""), "pmcid": record.get("pmcid", ""),
        "arxiv": record.get("arxiv", ""), "title": record.get("title", ""),
        "authors": record.get("authors", []), "year": record.get("year"),
        "pointer": record.get("source", {}).get("locator", ""), "evidence": record.get("title", ""),
        "reason": "No explicit seed field; selected the most complete record with the most outgoing citations.",
    }
    return {"seed": seed, "reason": seed["reason"]}


def confirmed_related(edges):
    """Keep only declared related edges that carry a supported relation type."""
    return [edge for edge in edges if edge.get("direction") == "related"
            and edge.get("relation_type") in graph_module.RELATED_TYPES]


def _version_clusters(works):
    clusters = []
    for work in works:
        version_merge = any(entry.get("kind") == "version_relation" for entry in work.get("merge_evidence", []))
        if len(work.get("versions", [])) <= 1 and not version_merge:
            continue
        clusters.append({
            "cluster_id": work.get("identity_cluster", ""),
            "canonical_work_id": work["work_id"],
            "title": work.get("title", ""),
            "status": ("merged" if len(work.get("versions", [])) > 1
                       else "conflicted" if work.get("conflicts") else "single"),
            "members": [{"work_id": work["work_id"], **member} for member in work.get("versions", [])],
            "merge_evidence": work.get("merge_evidence", []),
            "conflicts": work.get("conflicts", []),
        })
    clusters.sort(key=lambda item: item["cluster_id"])
    return clusters


def _metadata_conflict_clusters(works):
    """Surface single-version conflicts without calling them versions."""
    clusters = []
    for work in works:
        version_merge = any(entry.get("kind") == "version_relation"
                            for entry in work.get("merge_evidence", []))
        if not work.get("conflicts") or len(work.get("versions", [])) > 1 or version_merge:
            continue
        clusters.append({
            "cluster_id": "mc:" + sha1_short(work["work_id"], 12),
            "work_id": work["work_id"],
            "title": work.get("title", ""),
            "status": "conflicted",
            "members": work.get("versions", []),
            "conflicts": work.get("conflicts", []),
            "merge_evidence": work.get("merge_evidence", []),
        })
    clusters.sort(key=lambda item: item["cluster_id"])
    return clusters


def _errors(material_faults, materials):
    output = []
    for fault in material_faults:
        output.append({"kind": fault.get("kind"), "detail": fault.get("detail", ""),
                       "path": fault.get("path")})
    for material in materials:
        for fault in material.get("faults", []):
            if fault.get("kind") in ("unreadable_source", "missing_source", "source_error",
                                     "pdf_unreadable", "xml_parse_error", "json_shape_unrecognised"):
                output.append({"kind": fault.get("kind"), "detail": fault.get("detail", ""),
                               "path": fault.get("path"), "status": fault.get("status")})
    return output


def _finish(result, case, case_path, contract_spec, mapping, materials, work_index, elapsed, config):
    canonical = result
    try:
        audit_report = audit.audit_result(canonical, case, case_path, materials,
                                          work_ids=set(work_index) if work_index else None)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        audit_report = {"ok": False, "blocking": [
            {"kind": "audit_failed", "detail": f"{type(exc).__name__}: {exc}"}],
            "warnings": [], "checked": {}, "summary": {"blocking_count": 1, "warning_count": 0}}
    canonical["quality_review"].update({
        "audit": audit_report["summary"],
        "audit_blocking": audit_report["blocking"][:30],
        "audit_warnings": audit_report["warnings"][:30],
    })
    if audit_report["blocking"] and canonical["status"] == "complete":
        canonical["status"] = "partial"
        canonical["uncertainty"].append({
            "kind": "audit_blocking_downgraded_status",
            "issues": [item.get("kind") for item in audit_report["blocking"]],
        })
    canonical["process"]["runtime_seconds"] = round(elapsed, 3)
    canonical["process"]["status_checked_at"] = utc_now()
    payload = canonical
    if contract_spec:
        try:
            _, contract_report = contract_module.finalize_result(canonical, contract_spec, mapping)
            canonical["quality_review"]["contract"] = contract_report
            audit_report["summary"]["status"] = canonical["status"]
            payload, _, _ = contract_module.render(canonical, contract_spec, mapping)
        except (ValueError, TypeError, KeyError) as exc:
            canonical["uncertainty"].append({
                "kind": "output_contract_unusable",
                "detail": f"{type(exc).__name__}: {exc}",
            })
            if canonical["status"] == "complete":
                canonical["status"] = "partial"
    audit_report["summary"]["status"] = canonical["status"]
    if config.get("out"):
        Path(config["out"]).parent.mkdir(parents=True, exist_ok=True)
    return payload, canonical, audit_report


def review_queue(canonical):
    """Small index for runtime review of an otherwise large result."""
    coverage = canonical["coverage"]
    quality = canonical["quality_review"]
    return {
        "case_id": canonical["case_id"],
        "status": canonical["status"],
        "seed_coverage": [
            {"seed": item["seed"], **{side: {
                "status": item[side]["status"], "direct_edges": item[side]["direct_edges"],
            } for side in ("backward", "forward")}}
            for item in coverage.get("by_seed", [])
        ],
        "sources": [{"path": item.get("path"), "provider": item.get("provider"),
                     "faults": item.get("faults", [])} for item in coverage.get("source_assessment", [])],
        "edge_counts": {"citations": coverage.get("citation_edges", 0),
                        "related": coverage.get("related_edges", 0),
                        "paths": coverage.get("paths", 0)},
        "gaps": coverage.get("gaps", [])[:20],
        "unresolved_sample": canonical["citation_graph"].get("unresolved_edges", [])[:8],
        "contract_issues": (quality.get("contract") or {}).get("issues", [])[:20],
        "unresolved_fields": (quality.get("contract") or {}).get("unresolved_fields", []),
        "audit_blocking": quality.get("audit_blocking", [])[:12],
    }


def _atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2, default=str)
        handle.write("\n")
        temporary = Path(handle.name)
    temporary.replace(path)


def dry_run(case, case_path, config):
    materials, faults, declarations = case_input.prepare_materials(
        case, case_path, config.get("input_dir"), config.get("work_dir"),
        auto_discover=config.get("auto_discover", True), exclude_paths=config.get("exclude_paths", ()))
    return {
        "status": "dry_run",
        "case_id": case_input.case_identifier(case),
        "case_path": str(case_path),
        "planned_result_path": str(config.get("out")),
        "planned_delivery_files": [str(path) for path in config.get("delivery_files", ())],
        "direction": case_input.direction(case),
        "max_depth": case_input.max_depth(case),
        "seeds": case_input.seeds(case),
        "materials": [{"kind": item["kind"], "path": item.get("path") or item.get("url"),
                       "pointer": item.get("pointer"), "provider": item.get("provider", "")}
                      for item in declarations],
        "material_faults": faults,
        "contract": contract_module.plan_contract(
            case_input.output_contract(case),
            case_input.contract_mapping(case, config.get("contract_map")),
            base_result(case_input.case_identifier(case)).keys()),
        "note": "Dry run only; no result.json is written.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Citation tracking and related-work discovery")
    parser.add_argument("--case", type=Path, help="case.json (default: /input/case.json)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="result.json path")
    parser.add_argument("--work", type=Path, default=DEFAULT_WORK, help="working directory")
    parser.add_argument("--input-dir", type=Path, default=DEFAULT_INPUT, help="input directory")
    parser.add_argument("--audit-out", type=Path, help="optional audit report path")
    parser.add_argument("--contract-map", type=Path, help="JSON mapping of requested fields to canonical selectors")
    parser.add_argument("--direction", choices=("both", "backward", "forward"), help="override direction")
    parser.add_argument("--max-depth", type=int, choices=(1, 2), help="override hop depth")
    parser.add_argument("--k", type=int, help="optional candidate limit")
    parser.add_argument("--no-auto-discovery", action="store_true",
                        help="only read explicitly declared materials")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="print the plan without writing outputs")
    mode.add_argument("--verify-delivery", action="store_true", help="read and verify the existing delivery")
    parser.add_argument("--result-only", action="store_true",
                        help="keep the evidence and delivery audit under --work")
    args = parser.parse_args(argv)
    try:
        case_path = case_input.locate_case(args.case)
        case = case_input.read_case(case_path)
        contract_map = json.loads(args.contract_map.read_text(encoding="utf-8")) if args.contract_map else {}
        if not isinstance(contract_map, dict):
            raise ValueError("--contract-map must contain an object")
        result_path = args.out.resolve()
        work_dir = args.work.resolve()
        canonical_path = work_dir / "canonical-result.json"
        source_audit_path = work_dir / "evidence-audit.json"
        queue_path = work_dir / "review-queue.json"
        final_evidence = result_path.with_name(f"{result_path.stem}.evidence.json")
        final_receipt = result_path.with_name(f"{result_path.stem}.audit.json")
        evidence_path = canonical_path if args.result_only else final_evidence
        receipt_path = work_dir / "delivery-audit.json" if args.result_only else final_receipt
        mapping = case_input.contract_mapping(case, contract_map)
        if args.verify_delivery:
            delivery = audit.audit_delivery(result_path, evidence_path, case, mapping, receipt_path)
            print(json.dumps(delivery, ensure_ascii=False, indent=2))
            return 0 if delivery["ok"] else 1
        output_paths = [result_path, canonical_path, source_audit_path, queue_path, receipt_path]
        if evidence_path != canonical_path:
            output_paths.append(evidence_path)
        extra_audit = args.audit_out.resolve() if args.audit_out else source_audit_path
        if extra_audit != source_audit_path:
            output_paths.append(extra_audit)
        if case_path in output_paths or len(output_paths) != len(set(output_paths)):
            raise ValueError("result, evidence, audit and case paths must be distinct")
        config = {
            "out": result_path,
            "work_dir": work_dir,
            "input_dir": args.input_dir,
            "direction": args.direction or case_input.direction(case),
            "max_depth": args.max_depth or case_input.max_depth(case),
            "k": args.k,
            "contract_map": contract_map,
            "auto_discover": not args.no_auto_discovery,
            "exclude_paths": {*output_paths, final_evidence, final_receipt},
            "delivery_files": [result_path] if args.result_only else [result_path, evidence_path, receipt_path],
        }
        if args.dry_run:
            print(json.dumps(dry_run(case, case_path, config), ensure_ascii=False, indent=2, default=str))
            return 0
        payload, canonical, audit_report = solve(case, case_path, config)
        _atomic_json(result_path, payload)
        _atomic_json(canonical_path, canonical)
        _atomic_json(source_audit_path, audit_report)
        _atomic_json(queue_path, review_queue(canonical))
        if evidence_path != canonical_path:
            _atomic_json(evidence_path, canonical)
        if extra_audit != source_audit_path:
            _atomic_json(extra_audit, audit_report)
        delivery = audit.audit_delivery(result_path, evidence_path, case, mapping)
        passed = canonical["status"] != "error" and delivery["ok"] and audit_report["ok"]
        _atomic_json(receipt_path, {"case_id": canonical["case_id"], "ok": passed, "source_audit": audit_report,
                                    "delivery": delivery})
        print(f"{canonical['status']} | {len(canonical['candidates'])} candidates | "
              f"{len(canonical['edges'])} edges | {len(canonical['paths'])} paths | {args.out}")
        if audit_report["blocking"]:
            print(f"audit: {len(audit_report['blocking'])} blocking issue(s); see {work_dir / 'evidence-audit.json'}",
                  file=sys.stderr)
        if not delivery["ok"]:
            print(f"delivery audit: {len(delivery['blocking'])} blocking issue(s); see {receipt_path}",
                  file=sys.stderr)
        return 0 if passed else 1
    except case_input.CaseError as exc:
        print(f"case error: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"unable to complete citation tracking: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
