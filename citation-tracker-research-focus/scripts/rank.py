"""Assemble transparent candidates and rank them by evidence, not popularity.

Citation counts are carried as context (``cited_by_count``) and are explicitly
excluded from the score.  A work with a high citation count but a weak or
missing citation edge does not outrank a directly evidenced work.
"""

from __future__ import annotations

from collections import defaultdict

from core import clamp, json_dumps, plain, unique
from focus import relevance

COMPLETENESS_SCORE = {"full": 1.0, "partial": 0.7, "reference_only": 0.35, "minimal": 0.1}
CONNECTION_SCORE = {1: 1.0, 2: 0.72}
RELATED_SCORE = {"co_citation": 0.35, "bibliographic_coupling": 0.35,
                 "shared_author": 0.2, "shared_institution": 0.18,
                 "shared_dataset": 0.3, "shared_method": 0.3}


def build_candidates(work_index, seeds, graph, expansion, paths, related, possible_duplicates_by_work,
                     k=None, question=""):
    seed_set = set(seeds)
    paths_by_target = defaultdict(list)
    for path in paths:
        paths_by_target[path["to"]].append(path)
    related_by_work = defaultdict(list)
    for edge in related:
        related_by_work[edge["from"]].append(edge)
        related_by_work[edge["to"]].append(edge)
    discovery = expansion.get("discovery", {})
    direct_targets = {path["to"] for path in paths if path["direct"]}
    candidate_ids = sorted((set(discovery) | set(related_by_work) | direct_targets) - seed_set)
    fit = relevance(question, candidate_ids, work_index, paths_by_target)
    candidates = []
    excluded = []
    for work_id in candidate_ids:
        work = work_index.get(work_id)
        if not work:
            excluded.append({"work_id": work_id, "reason": "work_not_resolved"})
            continue
        routes = sorted(paths_by_target.get(work_id, []),
                        key=lambda item: (item["depth"], -item["confidence"]))
        path = routes[0] if routes else None
        related_here = sorted(related_by_work.get(work_id, []),
                              key=lambda item: (not bool(item.get("seed_anchor")),
                                                -item["confidence"], item["relation_type"]))
        if not path and not related_here:
            excluded.append({"work_id": work_id, "reason": "no_evidence_link"})
            continue
        if (not path and not work.get("title")
                and work.get("metadata_completeness") in ("reference_only", "minimal")):
            excluded.append({"work_id": work_id, "reason": "related_only_metadata_insufficient"})
            continue
        fit_record = fit.get(work_id)
        if (not path and fit_record and not fit_record["matched_terms"]
                and all(edge.get("seed_anchor") for edge in related_here)):
            excluded.append({"work_id": work_id, "reason": "parallel_without_observed_query_match",
                             "edge_ids": [edge["edge_id"] for edge in related_here]})
            continue
        depth = path["depth"] if path else None
        role = _evidence_role(path, work_id) if path else related_here[0]["relation_type"]
        confidence = path["confidence"] if path else related_here[0]["confidence"]
        connection = CONNECTION_SCORE.get(depth, RELATED_SCORE.get(role, 0.2))
        corroboration = _corroboration(path, related_here, work)
        completeness = COMPLETENESS_SCORE.get(work.get("metadata_completeness"), 0.3)
        penalties = []
        if work.get("metadata_completeness") == "reference_only":
            penalties.append({"kind": "reference_only_metadata", "value": 0.12})
        if work.get("identity_unresolved"):
            penalties.append({"kind": "identity_unresolved", "value": 0.08})
        if "retracted" in work.get("flags", []):
            penalties.append({"kind": "retracted", "value": 0.25})
        if "expression_of_concern" in work.get("flags", []):
            penalties.append({"kind": "expression_of_concern", "value": 0.12})
        if not work.get("title"):
            penalties.append({"kind": "missing_title", "value": 0.05})
        score = (0.45 * connection + 0.25 * confidence + 0.15 * corroboration
                 + 0.15 * completeness - sum(item["value"] for item in penalties))
        base = round(clamp(score), 4)
        if fit_record:
            relevance_score = fit_record["score"] if "retracted" not in work.get("flags", []) else 0
            score = round(0.70 * base + 0.30 * relevance_score, 4)
        else:
            score = base
        candidate = {
            "id": work_id,
            "work_id": work_id,
            "identity_cluster": work.get("identity_cluster", ""),
            "title": work.get("title", ""),
            "authors": work.get("authors", []),
            "year": work.get("year"),
            "venue": work.get("venue", ""),
            "volume": work.get("volume", ""),
            "issue": work.get("issue", ""),
            "pages": work.get("pages", ""),
            "doi": work.get("doi", ""),
            "pmid": work.get("pmid", ""),
            "pmcid": work.get("pmcid", ""),
            "arxiv": work.get("arxiv", ""),
            "openalex": work.get("openalex", ""),
            "version_status": work.get("version_status", "unknown"),
            "versions": work.get("versions", []),
            "metadata_completeness": work.get("metadata_completeness", ""),
            "depth": depth,
            "evidence_role": role,
            "relation_reason": _relation_reason(work, path, related_here),
            "provenance": _provenance(path, related_here, work),
            "path": _path_summary(path),
            "related_links": [_related_summary(edge, work_id) for edge in related_here[:6]],
            "score": score,
            "score_components": {
                "connection": connection,
                "edge_confidence": confidence,
                "corroboration": round(corroboration, 4),
                "metadata_completeness": completeness,
                "penalties": penalties,
                "formula": "0.45*connection + 0.25*confidence + 0.15*corroboration + 0.15*completeness - penalties",
                "cited_by_count_used": False,
            },
            "cited_by_count_context": work.get("cited_by_count", 0),
            "flags": work.get("flags", []),
            "validity": work.get("validity", "valid"),
            "conflicts": work.get("conflicts", []),
            "missing_metadata": work.get("missing_metadata", []),
            "uncertainty": [],
        }
        if fit_record:
            candidate["research_fit"] = fit_record
            candidate["score_components"].update({
                "evidence_score": base, "research_fit": relevance_score,
                "formula": "0.70*evidence_score + 0.30*research_fit",
            })
            if fit_record["evidence"]:
                strongest = fit_record["evidence"][0]
                candidate["relation_reason"] += (
                    f" Question terms in retained {strongest['field']}: "
                    + ", ".join(strongest["terms"]) + ".")
        for duplicate in possible_duplicates_by_work.get(work_id, []):
            candidate["uncertainty"].append({
                "kind": "possible_duplicate",
                "detail": duplicate.get("detail", ""),
                "other_work": duplicate.get("right") if duplicate.get("left") == work_id else duplicate.get("left"),
                "reason": duplicate.get("reason", ""),
            })
        if work.get("flags"):
            candidate["uncertainty"].append({
                "kind": "editorial_status",
                "detail": "Work carries editorial flags: " + ", ".join(work["flags"]),
            })
        if work.get("conflicts"):
            candidate["uncertainty"].append({
                "kind": "metadata_conflicts",
                "detail": "Conflicting field observations are retained in the work record.",
                "fields": sorted({conflict.get("field", "") for conflict in work["conflicts"]}),
            })
        candidates.append(candidate)
    candidates.sort(key=lambda item: (-item["score"], item["depth"] if item["depth"] is not None else 99,
                                      -(item["year"] or 0), item["id"]))
    eligible = len(candidates)
    omitted = []
    if k is not None and k > 0 and len(candidates) > k:
        omitted = [{"id": item["id"], "score": item["score"], "reason": "below_requested_limit",
                    "evidence_role": item["evidence_role"]} for item in candidates[k:]]
        candidates = candidates[:k]
    for rank, candidate in enumerate(candidates, 1):
        candidate["rank"] = rank
    by_role = defaultdict(int)
    by_version = defaultdict(int)
    for candidate in candidates:
        by_role[candidate["evidence_role"]] += 1
        by_version[candidate["version_status"]] += 1
    return {
        "candidates": candidates,
        "eligible": eligible,
        "omitted": omitted,
        "excluded": excluded,
        "by_role": dict(sorted(by_role.items())),
        "by_version": dict(sorted(by_version.items())),
        "ranking_policy": {
            "uses_citation_count": False,
            "uses_topic_similarity": bool(fit),
            "description": "Evidence connection, edge confidence, independent corroboration and metadata "
                           "completeness; penalties for reference-only metadata, unresolved identity and "
                           "editorial flags." + (" Retained wording is used only to rank linked candidates."
                                                 if fit else ""),
        },
    }


def _path_summary(path):
    if not path:
        return None
    return {
        "path_id": path["path_id"],
        "from": path["from"],
        "to": path["to"],
        "path_type": path.get("path_type", ""),
        "depth": path["depth"],
        "direct": path["direct"],
        "confidence": path["confidence"],
        "explanation": path["explanation"],
        "hops": [{key: hop.get(key) for key in ("from", "to", "step", "direction", "edge_id", "source",
                                                "locator", "evidence", "confidence")}
                 for hop in path["hops"]],
    }


def _related_summary(edge, work_id):
    return {
        "edge_id": edge["edge_id"],
        "relation_type": edge["relation_type"],
        "other": edge["to"] if edge["from"] == work_id else edge["from"],
        "confidence": edge["confidence"],
        "evidence": edge.get("evidence", ""),
        "source": edge.get("source", ""),
        "locator": edge.get("locator", ""),
    }


def _evidence_role(path, work_id):
    if not path:
        return ""
    if path["depth"] == 1:
        return "cited_by_seed" if path["hops"][0]["step"] == "reference" else "cites_seed"
    return "cited_by_expanded" if path["hops"][0]["step"] == "reference" else "cites_expanded"


def _corroboration(path, related_here, work):
    locations = []
    if path:
        locations.extend(hop.get("source_path", "") + "|" + hop.get("locator", "") for hop in path["hops"])
    for edge in related_here:
        locations.extend((edge.get("source_path") or "") + "|" + (edge.get("locator") or "")
                         for edge in edge.get("basis", []) if isinstance(edge, dict))
    unique_locations = {item for item in locations if item and item != "|"}
    providers = set()
    for source in work.get("sources", []):
        if source.get("provider"):
            providers.add(source["provider"])
    return min(1.0, len(unique_locations) / 2.0) * 0.7 + min(1.0, len(providers) / 2.0) * 0.3


def _relation_reason(work, path, related_here):
    if path:
        first = path["hops"][0]
        if path["depth"] == 1 and first["step"] == "reference":
            return (f"Seed {path['from']} cites this work; evidence at {first['locator']} "
                    f"({first['source']}).")
        if path["depth"] == 1 and first["step"] == "citation":
            return (f"This work cites seed {path['from']}; evidence at {first['locator']} "
                    f"({first['source']}).")
        return (f"Reached from seed {path['from']} in {path['depth']} citation hops: "
                + " -> ".join([path["from"]] + [hop["to"] for hop in path["hops"]])
                + f"; last hop at {path['hops'][-1]['locator']}.")
    if related_here:
        edge = related_here[0]
        return f"Related by {edge['relation_type']}: {edge.get('evidence', 'structured basis')}."
    return "No citation or structured relation evidence."


def _provenance(path, related_here, work):
    output = []
    if path:
        for hop in path["hops"]:
            output.append({
                "role": hop["step"],
                "source": hop.get("source", ""),
                "path": hop.get("source_path", ""),
                "locator": hop.get("locator", ""),
                "evidence": hop.get("evidence", ""),
                "context": hop.get("context", ""),
                "edge_id": hop.get("edge_id", ""),
            })
    for edge in related_here:
        for basis in edge.get("basis", [])[:6]:
            output.append({
                "role": edge["relation_type"],
                "source": basis.get("provider", edge.get("source", "")),
                "path": basis.get("path", edge.get("source_path", "")),
                "locator": basis.get("locator", edge.get("locator", "")),
                "evidence": basis.get("evidence", edge.get("evidence", "")),
                "edge_id": edge["edge_id"],
            })
    if not output:
        for source in work.get("sources", [])[:3]:
            output.append({
                "role": "metadata",
                "source": source.get("provider", ""),
                "path": source.get("path", ""),
                "locator": source.get("locator", ""),
                "evidence": work.get("title", ""),
                "edge_id": "",
            })
    # De-duplicate identical evidence locations.
    seen = set()
    deduped = []
    for item in output:
        key = (item.get("path"), item.get("locator"), item.get("role"))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped[:12]
