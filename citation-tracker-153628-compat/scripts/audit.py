"""Evidence audit for citation-tracking results.

The audit re-reads the retained materials and checks that every edge, merge,
candidate and path can be traced back to a real file location.  It separates
*blocking* problems (fabricated/invalid evidence, dishonest status) from
*warnings* (metadata gaps, unresolved endpoints, low-confidence extraction).

Run standalone:

    python3 scripts/audit.py --result /app/output/result.json --case /input/case.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from core import json_dumps, json_pointer, plain, source_fingerprint
import case_input
import contract
import sources

CITATION_DIRECTIONS = {"reference", "citation"}
VALID_STATUS = {"complete", "partial", "empty", "error"}
CRITICAL_GAPS = {"seed_not_found", "seed_not_in_materials", "no_citation_data", "source_error",
                 "unreadable_source", "missing_declared_material", "remote_source_not_fetched",
                 "backward_direction_unavailable", "forward_direction_unavailable", "no_materials",
                 "unresolved_citation_edges", "forward_citations_not_retained",
                 "references_not_retained"}


class SourceIndex:
    def __init__(self, case_path, material_paths, materials=None):
        self.case_path = Path(case_path)
        self.case = json.loads(self.case_path.read_text(encoding="utf-8-sig"))
        self.materials = {}
        if materials:
            for material in materials:
                self.materials[material["path"]] = material
        for path in material_paths:
            path = str(Path(path))
            if path not in self.materials and Path(path).is_file():
                self.materials[path] = sources.read_source(path)
        self.source_text = {}
        for path, material in self.materials.items():
            text = material.get("text") or ""
            if not text and material.get("raw") is not None:
                text = json.dumps(material["raw"], ensure_ascii=False)
            self.source_text[path] = text
        self.source_text[str(self.case_path)] = self.case_path.read_text(encoding="utf-8-sig", errors="replace")

    def verify(self, source):
        source = source or {}
        path = plain(source.get("path") or source.get("source_path"))
        locator = plain(source.get("locator") or source.get("pointer"))
        evidence = plain(source.get("evidence"))
        kind = plain(source.get("locator_kind"))
        if not path:
            return False, "source path missing"
        if not locator:
            return False, "locator missing"
        if not evidence:
            return False, "evidence missing"
        target = Path(path)
        if not target.is_file():
            return False, f"source file not found: {path}"
        if path == str(self.case_path):
            value = json_pointer(self.case, locator)
            if value is None and locator not in self.source_text.get(path, ""):
                return False, "case pointer does not resolve"
            return True, "case pointer verified"
        material = self.materials.get(path)
        if material is None:
            material = sources.read_source(path)
            self.materials[path] = material
            self.source_text[path] = material.get("text") or json.dumps(material.get("raw"), ensure_ascii=False)
        if material.get("faults") and material.get("kind") in ("json", "xml", "html", "pdf"):
            blocking_faults = [fault for fault in material["faults"]
                               if fault.get("kind") in ("unreadable_source", "missing_source")]
            if blocking_faults:
                return False, "material unreadable: " + blocking_faults[0].get("detail", "")
        # A parser-registered locator is the primary check.
        if locator in material.get("index", {}):
            registered = plain(material["index"][locator])
            if registered and evidence and registered[:80] != evidence[:80]:
                # Same locator may hold several fields; accept if either is a substring.
                if evidence[:80] not in registered and registered[:80] not in evidence:
                    return False, "locator evidence mismatch"
            return True, "parser locator verified"
        # Fall back to format-specific resolution.
        if kind == "xml_path" or locator.startswith("/article"):
            paths = set((material.get("_xml_paths") or {}).values())
            if locator in paths:
                return True, "xml path verified"
        if kind == "pdf_location" or re.match(r"p\.\d+", locator):
            match = re.match(r"p\.(\d+)", locator)
            if match and material.get("page_count"):
                page = int(match.group(1))
                if 1 <= page <= material["page_count"]:
                    page_text = _flat(material.get("pages", [""])[page - 1] if material.get("pages") else "")
                    if not evidence or _flat(evidence)[:50] in page_text or len(_flat(evidence)) < 20:
                        return True, "pdf page verified"
        if kind == "table_row" or locator.startswith("row:"):
            match = re.match(r"row:(\d+)", locator)
            table = material.get("table") or {}
            if match and table.get("rows"):
                row = int(match.group(1))
                if 1 <= row <= len(table["rows"]):
                    return True, "table row verified"
        if kind == "html_locator" or locator.startswith(("#", "meta[", "reference-list")):
            if locator.startswith("#") and locator[1:] in self.source_text.get(path, ""):
                return True, "html fragment verified"
            if locator in self.source_text.get(path, ""):
                return True, "html locator verified"
        text = self.source_text.get(path, "")
        if evidence and _flat(evidence)[:60] in _flat(text):
            return True, "evidence text found in source"
        # JSON pointer fallback.
        if locator.startswith("/"):
            value = json_pointer(material.get("raw"), locator)
            if value is not None:
                return True, "json pointer verified"
        return False, "locator could not be resolved"

    def verify_path(self, path):
        fingerprint = source_fingerprint(path)
        material = self.materials.get(str(path))
        if material and material.get("fingerprint", {}).get("sha256") != fingerprint.get("sha256"):
            return False, "source changed since it was read"
        return fingerprint.get("sha256") is not None, fingerprint


def _flat(value):
    return re.sub(r"\s+", " ", plain(value)).strip()


def audit_result(result, case, case_path, materials=None, work_ids=None):
    blocking = []
    warnings = []
    checked = {"edges": 0, "related": 0, "paths": 0, "hops": 0, "candidates": 0,
               "clusters": 0, "merges": 0, "sources": 0}
    case_id = plain(case.get("case_id") or case.get("caseId") or case.get("id"))
    if not plain(result.get("case_id")):
        blocking.append({"kind": "missing_case_id", "detail": "result.json has no case_id"})
    elif case_id and plain(result["case_id"]) != case_id:
        blocking.append({"kind": "case_id_mismatch", "detail": f"expected {case_id}, got {result['case_id']}"})
    status = plain(result.get("status"))
    coverage = result.get("coverage") or {}
    if status not in VALID_STATUS:
        blocking.append({"kind": "invalid_status", "value": status})
    if not isinstance(result.get("seeds"), list) or not result.get("seeds"):
        blocking.append({"kind": "missing_seeds", "detail": "result.json has no seeds"})
    material_paths = [material["path"] for material in (materials or []) if not material.get("inline")]
    index = SourceIndex(case_path, material_paths, materials)
    work_ids = set(work_ids or [])
    for node in result.get("seeds", []):
        work_ids.add(plain(node.get("id") or node.get("work_id")))
    for edge in result.get("edges", []) or []:
        work_ids.add(plain(edge.get("from")))
        work_ids.add(plain(edge.get("to")))
    work_ids.discard("")

    # Seeds
    for seat, seed in enumerate(result.get("seeds", []) or []):
        if not plain(seed.get("id")):
            blocking.append({"kind": "seed_without_id", "index": seat})
        source = seed.get("source") or {}
        if not source.get("path") and not source.get("locator"):
            warnings.append({"kind": "seed_without_source_pointer", "seed": seed.get("id")})
        elif source.get("path"):
            ok, detail = index.verify({**source, "evidence": seed.get("evidence") or seed.get("title")
                                       or seed.get("doi") or seed.get("id")})
            if not ok:
                warnings.append({"kind": "seed_source_unverified", "seed": seed.get("id"), "detail": detail})

    # Edges
    edge_ids = set()
    for edge in result.get("edges", []) or []:
        checked["edges"] += 1
        edge_id = plain(edge.get("edge_id")) or f"edge[{checked['edges']}]"
        if edge_id in edge_ids:
            blocking.append({"kind": "duplicate_edge_id", "edge_id": edge_id})
        edge_ids.add(edge_id)
        direction = plain(edge.get("direction"))
        if direction not in CITATION_DIRECTIONS | {"related"}:
            blocking.append({"kind": "invalid_edge_direction", "edge_id": edge_id, "direction": direction})
        if not plain(edge.get("from")) or not plain(edge.get("to")):
            blocking.append({"kind": "edge_endpoint_missing", "edge_id": edge_id})
        elif work_ids and (plain(edge.get("from")) not in work_ids or plain(edge.get("to")) not in work_ids):
            blocking.append({"kind": "edge_endpoint_unknown", "edge_id": edge_id,
                             "from": edge.get("from"), "to": edge.get("to")})
        if direction == "related":
            checked["related"] += 1
            if not plain(edge.get("relation_type")):
                blocking.append({"kind": "related_edge_without_relation_type", "edge_id": edge_id})
            if not edge.get("basis"):
                warnings.append({"kind": "related_edge_without_structured_basis", "edge_id": edge_id})
        if not plain(edge.get("source")) or not plain(edge.get("locator")):
            blocking.append({"kind": "edge_without_source_locator", "edge_id": edge_id,
                             "source": edge.get("source"), "locator": edge.get("locator")})
        if not plain(edge.get("evidence")):
            blocking.append({"kind": "edge_without_evidence", "edge_id": edge_id})
        if edge.get("status") == "unresolved":
            warnings.append({"kind": "unresolved_edge", "edge_id": edge_id})
        for location in (edge.get("locations") or [])[:1]:
            ok, detail = index.verify({**location, "path": location.get("path"),
                                       "locator": location.get("locator"),
                                       "evidence": location.get("evidence")})
            checked["sources"] += 1
            if not ok:
                warnings.append({"kind": "edge_location_unverified", "edge_id": edge_id, "detail": detail})
        if direction == "related":
            for basis in (edge.get("basis") or [])[:3]:
                if not isinstance(basis, dict) or not basis.get("path"):
                    continue
                ok, detail = index.verify({
                    "path": basis.get("path"), "locator": basis.get("locator", ""),
                    "evidence": basis.get("evidence") or basis.get("value") or edge.get("evidence"),
                    "locator_kind": basis.get("locator_kind", ""),
                })
                checked["sources"] += 1
                if not ok:
                    warnings.append({"kind": "related_basis_unverified", "edge_id": edge_id,
                                     "detail": detail})

    # Paths
    edge_lookup = {plain(edge.get("edge_id")): edge for edge in result.get("edges", []) or []}
    for path in result.get("paths", []) or []:
        checked["paths"] += 1
        if not plain(path.get("from")) or not plain(path.get("to")):
            blocking.append({"kind": "path_endpoint_missing", "path_id": path.get("path_id")})
        if path.get("from") == path.get("to"):
            blocking.append({"kind": "path_self_loop", "path_id": path.get("path_id")})
        hops = path.get("hops") or []
        if not hops:
            blocking.append({"kind": "path_without_hops", "path_id": path.get("path_id")})
        if bool(path.get("direct")) != (len(hops) == 1):
            blocking.append({"kind": "path_direct_flag_mismatch", "path_id": path.get("path_id"),
                             "depth": len(hops), "direct": path.get("direct")})
        cursor = plain(path.get("from"))
        for position, hop in enumerate(hops):
            checked["hops"] += 1
            if plain(hop.get("from")) != cursor:
                blocking.append({"kind": "path_broken_chain", "path_id": path.get("path_id"),
                                 "hop": position, "expected": cursor, "found": hop.get("from")})
            edge = edge_lookup.get(plain(hop.get("edge_id")))
            if edge is None:
                blocking.append({"kind": "path_hop_edge_not_in_result", "path_id": path.get("path_id"),
                                 "hop": position, "edge_id": hop.get("edge_id")})
            else:
                step = plain(hop.get("step"))
                if step == "reference" and not (edge.get("from") == hop.get("from") and edge.get("to") == hop.get("to")):
                    blocking.append({"kind": "path_hop_direction_mismatch", "path_id": path.get("path_id"),
                                     "hop": position, "step": step})
                if step == "citation" and not (edge.get("from") == hop.get("to") and edge.get("to") == hop.get("from")):
                    blocking.append({"kind": "path_hop_direction_mismatch", "path_id": path.get("path_id"),
                                     "hop": position, "step": step})
                if step not in ("reference", "citation"):
                    blocking.append({"kind": "path_hop_invalid_step", "path_id": path.get("path_id"),
                                     "hop": position, "step": step})
            if not plain(hop.get("locator")) or not plain(hop.get("evidence")):
                blocking.append({"kind": "path_hop_without_evidence", "path_id": path.get("path_id"),
                                 "hop": position})
            cursor = plain(hop.get("to"))
        if cursor != plain(path.get("to")):
            blocking.append({"kind": "path_endpoint_mismatch", "path_id": path.get("path_id"),
                             "expected": path.get("to"), "found": cursor})

    # Version clusters
    for cluster in result.get("version_clusters", []) or []:
        checked["clusters"] += 1
        members = cluster.get("members") or []
        if len(members) > 1 and not cluster.get("merge_evidence"):
            blocking.append({"kind": "merge_without_evidence", "cluster_id": cluster.get("cluster_id")})
        for merge in cluster.get("merge_evidence", []) or []:
            checked["merges"] += 1
            if not plain(merge.get("source")) or not plain(merge.get("locator")):
                blocking.append({"kind": "merge_without_source_locator",
                                 "cluster_id": cluster.get("cluster_id")})
        # A version cluster may legitimately have no conflicting field values
        # (e.g. an identical preprint and camera-ready).  No warning is raised.

    # Single-version metadata conflicts are not version clusters, but they still
    # need a traceable home.
    for cluster in result.get("metadata_conflict_clusters", []) or []:
        checked["conflicts"] = checked.get("conflicts", 0) + 1
        if not cluster.get("conflicts"):
            blocking.append({"kind": "conflict_cluster_without_conflicts",
                             "cluster_id": cluster.get("cluster_id")})
        for conflict in cluster.get("conflicts", []) or []:
            if not conflict.get("values"):
                blocking.append({"kind": "conflict_without_values",
                                 "cluster_id": cluster.get("cluster_id")})
            for value in conflict.get("values", []) or []:
                if not (value.get("source") or {}).get("path"):
                    warnings.append({"kind": "conflict_value_without_source",
                                     "cluster_id": cluster.get("cluster_id")})

    # Identity merges outside version clusters (e.g. duplicate observations of one DOI)
    for group in (coverage.get("identity") or {}).get("merges", []) or []:
        for merge in group.get("merge_evidence", []) or []:
            checked["merges"] += 1
            if not plain(merge.get("source")) or not plain(merge.get("locator")):
                blocking.append({"kind": "identity_merge_without_source_locator",
                                 "work_id": group.get("work_id")})

    # Candidates
    ranks = []
    for candidate in result.get("candidates", []) or []:
        checked["candidates"] += 1
        candidate_id = plain(candidate.get("id") or candidate.get("work_id"))
        if not candidate_id:
            blocking.append({"kind": "candidate_without_id", "rank": candidate.get("rank")})
        if candidate.get("rank") is not None:
            ranks.append(candidate["rank"])
        if candidate_id in {plain(seed.get("id")) for seed in result.get("seeds", []) or []}:
            blocking.append({"kind": "seed_listed_as_candidate", "candidate": candidate_id})
        if not candidate.get("provenance"):
            blocking.append({"kind": "candidate_without_provenance", "candidate": candidate_id})
        if not plain(candidate.get("relation_reason")):
            warnings.append({"kind": "candidate_without_relation_reason", "candidate": candidate_id})
        components = candidate.get("score_components") or {}
        if components.get("cited_by_count_used") is not False:
            warnings.append({"kind": "citation_count_ranking_unclear", "candidate": candidate_id})
        evidence_role = plain(candidate.get("evidence_role"))
        if evidence_role not in ("cited_by_seed", "cites_seed", "cited_by_expanded", "cites_expanded",
                                 "co_citation", "bibliographic_coupling", "shared_author",
                                 "shared_institution", "shared_dataset", "shared_method"):
            warnings.append({"kind": "unusual_evidence_role", "candidate": candidate_id,
                             "role": evidence_role})
        if candidate.get("validity") == "retracted" and "retracted" not in (candidate.get("flags") or []):
            warnings.append({"kind": "retracted_without_flag", "candidate": candidate_id})
    if len(ranks) != len(set(ranks)):
        blocking.append({"kind": "duplicate_candidate_rank"})

    # Status honesty
    gaps = coverage.get("gaps") or []
    if status == "complete":
        critical = [gap for gap in gaps if gap.get("kind") in CRITICAL_GAPS]
        if critical:
            blocking.append({"kind": "complete_with_critical_gaps",
                             "gaps": [gap.get("kind") for gap in critical]})
        if result.get("errors"):
            blocking.append({"kind": "complete_with_errors"})
        if coverage.get("incomplete_windows"):
            blocking.append({"kind": "complete_with_incomplete_windows"})
        if result.get("uncertainty") and any(
                item.get("kind") in ("seed_not_found", "no_seed", "source_error") for item in result["uncertainty"]):
            blocking.append({"kind": "complete_with_unresolved_uncertainty"})
    if status == "empty" and (result.get("edges") or result.get("candidates")):
        blocking.append({"kind": "empty_with_results"})
    if status == "error" and result.get("edges"):
        warnings.append({"kind": "error_with_partial_edges"})

    # Coverage arithmetic
    if isinstance(coverage.get("citation_edges"), int):
        actual = sum(1 for edge in result.get("edges", []) or []
                     if edge.get("direction") in CITATION_DIRECTIONS)
        if coverage["citation_edges"] != actual:
            warnings.append({"kind": "coverage_edge_count_mismatch",
                             "declared": coverage["citation_edges"], "actual": actual})
    if isinstance(coverage.get("candidates"), int) and coverage["candidates"] != len(result.get("candidates") or []):
        warnings.append({"kind": "coverage_candidate_count_mismatch"})

    # Source fingerprints
    for item in coverage.get("source_fingerprints", []) or []:
        if item.get("sha256"):
            ok, detail = index.verify_path(item["path"])
            if not ok:
                warnings.append({"kind": "source_fingerprint_mismatch", "path": item["path"], "detail": detail})

    return {
        "ok": not blocking,
        "blocking": blocking,
        "warnings": warnings,
        "checked": checked,
        "summary": {
            "blocking_count": len(blocking),
            "warning_count": len(warnings),
            "status": status,
            "case_id": result.get("case_id"),
        },
    }


def _artifact(path):
    data = path.read_bytes()
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return value, {"name": path.name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _evidence_key(item):
    return (item.get("source_path") or item.get("path"), item.get("locator"), item.get("evidence"))


def _check_delivery_links(evidence):
    blocking = []

    def index(field, id_field):
        rows = evidence.get(field)
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            blocking.append({"kind": "delivery_invalid_collection", "field": field})
            return {}
        indexed = {}
        for row in rows:
            key = row.get(id_field)
            if not isinstance(key, str) or not key or key in indexed:
                blocking.append({"kind": "delivery_invalid_identifier", "field": field, "id": key})
            else:
                indexed[key] = row
        return indexed

    seeds = index("seeds", "id")
    edges = index("edges", "edge_id")
    paths = index("paths", "path_id")
    candidates = index("candidates", "id")
    locations = {}
    for edge_id, edge in edges.items():
        if not all(_evidence_key(edge)):
            blocking.append({"kind": "delivery_edge_without_evidence", "edge_id": edge_id})
        observations = [edge, *edge.get("locations", []), *edge.get("basis", [])]
        locations[edge_id] = {_evidence_key(item) for item in observations if isinstance(item, dict)}
    for path_id, path in paths.items():
        hops = path.get("hops")
        if (path.get("from") not in seeds or not isinstance(hops, list) or not hops
                or len(hops) != path.get("depth") or path.get("direct") is not (len(hops) == 1)):
            blocking.append({"kind": "delivery_invalid_path", "path_id": path_id})
            continue
        step = {"reference_chain": "reference", "citation_chain": "citation"}.get(path.get("path_type"))
        cursor = path["from"]
        for hop in hops:
            edge_id = hop.get("edge_id")
            edge = edges.get(edge_id, {})
            origin = (hop.get("from"), hop.get("to"))
            endpoints = (edge.get("from"), edge.get("to"))
            if (step is None or hop.get("step") != step or origin[0] != cursor
                    or edge.get("direction") not in CITATION_DIRECTIONS
                    or origin != (endpoints if step == "reference" else endpoints[::-1])
                    or _evidence_key(hop) not in locations.get(edge_id, ())):
                blocking.append({"kind": "delivery_unverified_hop", "path_id": path_id, "edge_id": edge_id})
            cursor = origin[1]
        if cursor != path.get("to"):
            blocking.append({"kind": "delivery_path_endpoint_mismatch", "path_id": path_id})

    for candidate_id, candidate in candidates.items():
        summary = candidate.get("path") or {}
        path_id = summary.get("path_id")
        path = paths.get(path_id)
        valid_path = bool(path and path.get("to") == candidate_id
                          and all(summary.get(key) == path.get(key) for key in
                                  ("from", "to", "depth", "direct", "path_type"))
                          and [hop.get("edge_id") for hop in summary.get("hops", [])]
                          == [hop.get("edge_id") for hop in path.get("hops", [])])
        if summary and not valid_path:
            blocking.append({"kind": "delivery_candidate_path_mismatch", "candidate": candidate_id,
                             "path_id": path_id})
        valid_related = False
        for link in candidate.get("related_links", []):
            edge_id = link.get("edge_id")
            edge = edges.get(edge_id, {})
            if (edge.get("direction") == "related" and edge.get("relation_type") == link.get("relation_type")
                    and {edge.get("from"), edge.get("to")} == {candidate_id, link.get("other")}):
                valid_related = True
            else:
                blocking.append({"kind": "delivery_candidate_related_edge_mismatch", "candidate": candidate_id,
                                 "edge_id": edge_id})
        if not (valid_path or valid_related):
            blocking.append({"kind": "delivery_candidate_without_link", "candidate": candidate_id})
        for citation in candidate.get("provenance", []):
            edge_id = citation.get("edge_id")
            if edge_id and _evidence_key(citation) not in locations.get(edge_id, ()):
                blocking.append({"kind": "delivery_candidate_evidence_mismatch", "candidate": candidate_id,
                                 "edge_id": edge_id})
    if not isinstance(evidence.get("coverage"), dict):
        blocking.append({"kind": "delivery_missing_coverage"})
    return blocking


def audit_delivery(result_path, evidence_path, case, mapping, receipt_path=None):
    """Verify the saved contract result and its evidence, using the actual serialized files."""
    result, result_file = _artifact(result_path)
    evidence, evidence_file = _artifact(evidence_path)
    files = {"result": result_file, "evidence": evidence_file}
    case_id = case_input.case_identifier(case)
    status = evidence.get("status")
    blocking = []
    if result.get("case_id") != case_id or evidence.get("case_id") != case_id:
        blocking.append({"kind": "delivery_case_id_mismatch", "expected": case_id})
    if status not in VALID_STATUS:
        blocking.append({"kind": "delivery_invalid_status", "status": status})
    spec = case_input.output_contract(case)
    try:
        expected, missing, issues = contract.render(evidence, spec, mapping) if spec else (evidence, [], [])
        if missing or issues:
            blocking.append({"kind": "delivery_contract_incompatible", "unresolved_fields": missing,
                             "issues": issues})
        if result != expected:
            fields = sorted(key for key in result.keys() | expected.keys()
                            if key not in result or key not in expected or result[key] != expected[key])
            blocking.append({"kind": "delivery_projection_mismatch", "fields": fields})
    except (ValueError, TypeError, KeyError) as exc:
        blocking.append({"kind": "delivery_contract_unusable", "detail": str(exc)})
    try:
        blocking.extend(_check_delivery_links(evidence))
    except (TypeError, AttributeError, KeyError) as exc:
        blocking.append({"kind": "delivery_malformed_evidence", "detail": str(exc)})
    if receipt_path is not None:
        receipt, _ = _artifact(receipt_path)
        saved = receipt.get("delivery") or {}
        if receipt.get("case_id") != case_id or saved.get("files") != files or saved.get("status") != status:
            blocking.append({"kind": "delivery_receipt_mismatch"})
        if receipt.get("ok") is not True or saved.get("ok") is not True or not (receipt.get("source_audit") or {}).get("ok"):
            blocking.append({"kind": "delivery_original_audit_failed"})
    return {"ok": not blocking, "case_id": case_id, "status": status, "files": files, "blocking": blocking}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Audit a citation-tracking result against retained materials")
    parser.add_argument("--result", type=Path, required=True)
    parser.add_argument("--case", type=Path, help="case.json (default: /input/case.json)")
    parser.add_argument("--out", type=Path, help="write the audit report as JSON")
    parser.add_argument("--input-dir", type=Path, default=Path("/input"))
    parser.add_argument("--work", type=Path, default=Path("/app/work"))
    args = parser.parse_args(argv)
    try:
        case_path = case_input.locate_case(args.case)
        case = case_input.read_case(case_path)
        declarations, faults, _ = case_input.prepare_materials(case, case_path, args.input_dir, args.work)
        materials = []
        for declaration in declarations:
            if declaration["inline"]:
                material = sources.new_material(declaration["path"], provider=declaration["provider"],
                                                raw=declaration["raw"],
                                                base_pointer=declaration["base_pointer"])
                material["kind"] = "inline"
                sources.parse_json(material)
                material["fingerprint"] = source_fingerprint(declaration["path"])
                materials.append(material)
            else:
                materials.append(sources.read_source(declaration["path"], declaration["provider"]))
        result = json.loads(args.result.read_text(encoding="utf-8"))
        report = audit_result(result, case, case_path, materials)
        payload = {"case_id": result.get("case_id"), **report, "material_faults": faults}
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(payload["summary"], ensure_ascii=False))
        for item in report["blocking"][:20]:
            print("BLOCKING", item.get("kind"), item.get("detail", ""), file=sys.stderr)
        return 0 if report["ok"] else 1
    except (OSError, ValueError) as exc:
        print(f"audit failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
