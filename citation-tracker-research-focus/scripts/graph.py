"""Resolve raw citation observations into a deduplicated, directional graph.

Direction contract (also documented in SKILL.md):

* ``from`` is the citing work and ``to`` is the cited work.
* ``direction="reference"`` means the edge was read from ``from``'s reference
  list.  ``direction="citation"`` means it was read from ``to``'s citing-article
  list.  Both describe the same semantic relation (from cites to); the label
  records the direction of evidence, which matters for coverage and for paths.
* ``direction="related"`` is a non-citation relation and always carries an
  explicit ``relation_type`` and structured basis.

Paths traverse citation edges only.  A two-hop path is never reported as a
direct citation: each hop carries its own source, locator and evidence.
"""

from __future__ import annotations

from collections import defaultdict, deque
from itertools import combinations

from core import clamp, folded, json_dumps, normalized_title, plain, sha1_short, stable_key, unique

CITATION_DIRECTIONS = {"reference", "citation"}
RELATED_TYPES = {
    "co_citation", "bibliographic_coupling", "shared_author", "shared_institution",
    "shared_dataset", "shared_method", "version_relation", "editorial_relation",
    "supplement_relation",
}


def _work_ids(work_index):
    identifiers = defaultdict(set)
    titles = defaultdict(set)
    for work in work_index.values():
        for key in ("doi", "pmid", "pmcid", "arxiv", "openalex"):
            value = plain(work.get(key))
            if value:
                identifiers[(key, value.casefold())].add(work["work_id"])
        for key, singular in (("dois", "doi"), ("pmids", "pmid"), ("pmcids", "pmcid"),
                              ("arxiv_ids", "arxiv"), ("openalex_ids", "openalex")):
            for value in work.get(key, []) or []:
                identifiers[(singular, plain(value).casefold())].add(work["work_id"])
        if work.get("title"):
            titles[normalized_title(work["title"])].add(work["work_id"])
    return identifiers, titles


def resolve_raw_endpoint(raw, hint, work_index, identifiers, titles):
    """Resolve an identifier or a conservative title+author+year hint."""
    raw = plain(raw)
    if raw:
        lowered = raw.casefold()
        if lowered.startswith("doi:"):
            raw = raw[4:]
        if (value := plain(raw)):
            for key in ("doi", "pmid", "pmcid", "arxiv", "openalex"):
                if (candidate := _normalised_identifier(key, value)):
                    matches = identifiers.get((key, candidate))
                    if matches and len(matches) == 1:
                        return next(iter(matches)), "identifier"
        # A raw value may itself be a namespaced accession.
        for key, prefix in (("pmid", "pmid:"), ("pmcid", "pmcid:"), ("arxiv", "arxiv:"),
                            ("openalex", "openalex:")):
            if lowered.startswith(prefix):
                candidate = lowered.split(":", 1)[1]
                matches = identifiers.get((key, candidate))
                if matches and len(matches) == 1:
                    return next(iter(matches)), "identifier"
    hint = hint or {}
    title = normalized_title(hint.get("title"))
    if title:
        matches = titles.get(title, set())
        if len(matches) == 1:
            work = work_index[next(iter(matches))]
            year = hint.get("year")
            if year and work.get("year") and abs(int(year) - int(work["year"])) > 1:
                return None, "title_year_conflict"
            return next(iter(matches)), "title"
        if len(matches) > 1:
            return None, "ambiguous_title"
    return None, "unresolved"


def _normalised_identifier(kind, value):
    from core import doi as doi_value, pmcid as pmcid_value, pmid as pmid_value, arxiv_id as arxiv_value
    if kind == "doi":
        return doi_value(value).casefold()
    if kind == "pmid":
        return pmid_value(value)
    if kind == "pmcid":
        return pmcid_value(value)
    if kind == "arxiv":
        return arxiv_value(value).casefold()
    if kind == "openalex":
        from core import openalex_id
        return openalex_id(value).casefold()
    return ""


def _location(edge):
    source = edge.get("source") or {}
    return {
        "path": source.get("path", ""),
        "provider": source.get("provider", ""),
        "locator": source.get("locator", ""),
        "locator_kind": source.get("locator_kind", ""),
        "evidence": plain(edge.get("evidence", "")),
        "context": plain(edge.get("context", "")),
        "extraction": edge.get("extraction", ""),
    }


def _edge_sort_key(edge):
    return (edge.get("from", ""), edge.get("to", ""), edge.get("direction", ""),
            edge.get("relation_type", ""))


def build_graph(edges, work_index, record_to_work, seeds):
    identifiers, titles = _work_ids(work_index)
    grouped = {}
    unresolved = []
    anomalies = []
    for edge in edges:
        direction = edge.get("direction", "reference")
        if direction not in CITATION_DIRECTIONS and direction != "related":
            anomalies.append({"kind": "invalid_direction", "edge": edge.get("local_index"),
                              "direction": direction, "source": edge.get("source")})
            continue
        from_work = record_to_work.get(edge.get("from_record")) if edge.get("from_record") is not None else None
        to_work = record_to_work.get(edge.get("to_record")) if edge.get("to_record") is not None else None
        from_method = "record" if from_work else "raw"
        to_method = "record" if to_work else "raw"
        if not from_work:
            from_work, from_method = resolve_raw_endpoint(edge.get("from_raw"), edge.get("from_hint"),
                                                          work_index, identifiers, titles)
        if not to_work:
            to_work, to_method = resolve_raw_endpoint(edge.get("to_raw") or (edge.get("target_hint") or {}).get("doi"),
                                                      edge.get("target_hint"), work_index, identifiers, titles)
        if direction == "related":
            relation_type = plain(edge.get("relation_type"))
            if relation_type not in RELATED_TYPES:
                anomalies.append({"kind": "related_edge_missing_relation_type",
                                  "edge": edge.get("local_index"), "relation_type": relation_type,
                                  "source": edge.get("source")})
                continue
            if not from_work or not to_work:
                unresolved.append({**_edge_base(edge, from_work, to_work),
                                   "status": "unresolved", "relation_type": relation_type})
                continue
        if not from_work or not to_work:
            unresolved.append({
                **_edge_base(edge, from_work, to_work),
                "status": "unresolved",
                "from_resolution": from_method,
                "to_resolution": to_method,
                "target_hint": edge.get("target_hint") or {},
            })
            continue
        if from_work == to_work:
            if direction == "related":
                continue
            anomalies.append({"kind": "self_citation_dropped", "from": from_work, "to": to_work,
                              "source": edge.get("source"), "locator": (edge.get("source") or {}).get("locator", "")})
            continue
        kind = "related" if direction == "related" else "citation"
        relation_type = (plain(edge.get("relation_type")) if direction == "related"
                         else "citation")
        key = (from_work, to_work, kind, relation_type if kind == "related" else "")
        entry = grouped.get(key)
        if entry is None:
            entry = {
                "edge_id": "e:" + sha1_short("|".join(key), 14),
                "from": from_work,
                "to": to_work,
                "direction": direction,
                "relation_type": relation_type if kind == "related" else plain(edge.get("relation_type")) or "bibliographic_reference",
                "status": "resolved",
                "confidence": 0.0,
                "extraction": edge.get("extraction", ""),
                "observed_via": [],
                "locations": [],
                "context": "",
                "context_locator": "",
                "from_raw": edge.get("from_raw", ""),
                "to_raw": edge.get("to_raw", ""),
                "from_resolution": from_method,
                "to_resolution": to_method,
            }
            grouped[key] = entry
        entry["confidence"] = max(entry["confidence"], clamp(float(edge.get("confidence", 0.5))))
        if direction not in entry["observed_via"]:
            entry["observed_via"].append(direction)
        location = _location(edge)
        if location not in entry["locations"]:
            entry["locations"].append(location)
        if not entry["context"] and edge.get("context"):
            entry["context"] = plain(edge["context"])
            entry["context_locator"] = edge.get("context_locator", "")
            entry["context_source_path"] = location["path"]
        if edge.get("extraction") == "structured":
            entry["extraction"] = "structured"
        entry["direction"] = _primary_direction(entry["observed_via"], direction)

    output_edges = []
    for entry in grouped.values():
        entry["source"] = _source_label(entry)
        entry["locator"] = entry["locations"][0]["locator"] if entry["locations"] else ""
        entry["evidence"] = entry["locations"][0]["evidence"] if entry["locations"] else ""
        entry["source_path"] = entry["locations"][0]["path"] if entry["locations"] else ""
        entry["locations"] = sorted(entry["locations"], key=lambda item: (item["path"], item["locator"]))
        output_edges.append(entry)
    output_edges.sort(key=_edge_sort_key)
    citation_edges = [edge for edge in output_edges if edge["direction"] in CITATION_DIRECTIONS]
    related_edges = [edge for edge in output_edges if edge["direction"] == "related"]
    return {
        "edges": output_edges,
        "retained_works": set(work_index),
        "citation_edges": citation_edges,
        "related_edges": related_edges,
        "unresolved_edges": unresolved,
        "anomalies": anomalies,
        "outgoing": _adjacency(citation_edges, "from"),
        "incoming": _adjacency(citation_edges, "to"),
    }


def _edge_base(edge, from_work, to_work):
    return {
        "from": from_work,
        "to": to_work,
        "direction": edge.get("direction"),
        "relation_type": edge.get("relation_type"),
        "source": edge.get("source"),
        "evidence": edge.get("evidence", ""),
        "confidence": edge.get("confidence", 0.3),
        "from_raw": edge.get("from_raw", ""),
        "to_raw": edge.get("to_raw", ""),
    }


def _primary_direction(observed_via, fallback):
    if "reference" in observed_via:
        return "reference"
    if "citation" in observed_via:
        return "citation"
    return fallback


def _source_label(edge):
    providers = unique(location.get("provider") for location in edge.get("locations", [])
                       if location.get("provider"))
    if providers:
        return " + ".join(providers)
    return "retained material"


def _adjacency(edges, side):
    output = defaultdict(list)
    for edge in edges:
        output[edge[side]].append(edge)
    for key in output:
        output[key].sort(key=lambda item: (item["confidence"], item["edge_id"]), reverse=True)
    return output


# ---------------------------------------------------------------------------
# Paths


def citation_paths(seeds, graph, max_depth=2, max_paths=400, directions=None):
    """Return monotonic citation chains from each seed.

    A chain either follows references only (backward) or citing works only
    (forward).  Mixed-direction routes are co-citation/bridge associations and
    are represented by ``related`` edges, not by a citation path.  This prevents
    a co-cited paper from being presented as a descendant of the seed.
    """
    outgoing, incoming = graph["outgoing"], graph["incoming"]
    seeds = [seed for seed in seeds if seed in graph.get("retained_works", set())]
    best = {}
    modes = [("reference_chain", outgoing, "reference", "to"),
             ("citation_chain", incoming, "citation", "from")]
    if directions:
        allowed = set(directions)
        modes = [item for item in modes if item[2] in allowed]
    for seed in sorted(seeds):
        for mode, adjacency, step, endpoint_side in modes:
            queue = deque([(seed, [], 0)])
            visited = {seed}
            while queue:
                node, route, depth = queue.popleft()
                if depth >= max_depth:
                    continue
                for edge in adjacency.get(node, []):
                    next_node = edge[endpoint_side]
                    if next_node in visited:
                        continue
                    hop = _hop(edge, node, next_node, step)
                    _offer(best, seed, next_node, route + [hop], edge, mode)
                    visited.add(next_node)
                    queue.append((next_node, route + [hop], depth + 1))
    paths = []
    for (seed, target), entry in best.items():
        if target == seed:
            continue
        hops = entry["hops"]
        mode = entry["mode"]
        paths.append({
            "path_id": "p:" + sha1_short(seed + ">" + target + "|" + mode + "|"
                                         + "|".join(hop["edge_id"] for hop in hops), 14),
            "from": seed,
            "to": target,
            "path_type": mode,
            "depth": len(hops),
            "direct": len(hops) == 1,
            "confidence": min(hop["confidence"] for hop in hops),
            "score": round(sum(hop["confidence"] for hop in hops) / len(hops), 4),
            "hops": hops,
            "alternate_route_count": entry.get("alternates", 0),
            "explanation": " ; ".join(_hop_sentence(hop) for hop in hops),
        })
    paths.sort(key=lambda item: (item["depth"], -item["confidence"], item["to"]))
    direct_count = sum(path["direct"] for path in paths)
    return paths[:max(max_paths, direct_count)]



def _hop(edge, current, next_node, step):
    return {
        "from": current,
        "to": next_node,
        "step": step,
        "direction": edge["direction"],
        "edge_id": edge["edge_id"],
        "edge_from": edge["from"],
        "edge_to": edge["to"],
        "source": edge.get("source", ""),
        "source_path": edge.get("source_path", ""),
        "locator": edge.get("locator", ""),
        "evidence": edge.get("evidence", ""),
        "context": edge.get("context", ""),
        **({"context_locator": edge["context_locator"], "context_source_path": edge["context_source_path"]}
           if edge.get("context_locator") and edge.get("context_source_path") else {}),
        "confidence": edge.get("confidence", 0.5),
    }


def _hop_sentence(hop):
    if hop["step"] == "reference":
        return f"{hop['from']} cites {hop['to']} ({hop['locator']})"
    return f"{hop['to']} cites {hop['from']} ({hop['locator']})"


def _offer(best, seed, target, hops, edge, mode):
    key = (seed, target)
    existing = best.get(key)
    if existing is None:
        best[key] = {"hops": hops, "mode": mode, "alternates": 0}
        return
    current_key = (len(hops), -min(hop["confidence"] for hop in hops),
                   "|".join(hop["edge_id"] for hop in hops))
    existing_key = (len(existing["hops"]), -min(hop["confidence"] for hop in existing["hops"]),
                    "|".join(hop["edge_id"] for hop in existing["hops"]))
    existing["alternates"] = existing.get("alternates", 0) + 1
    if current_key < existing_key:
        best[key] = {"hops": hops, "mode": mode, "alternates": existing["alternates"]}


# ---------------------------------------------------------------------------
# Related discovery


def related_edges(works, graph, seeds, focus_works=None, max_pairs=600,
                  direct_works=None, suppressed_out=None):
    work_index = {work["work_id"]: work for work in works}
    focus = set(focus_works or work_index)
    citation_pairs = {(edge["from"], edge["to"]) for edge in graph["citation_edges"]}
    connected = citation_pairs | {(right, left) for left, right in citation_pairs}
    output = []
    output.extend(_co_citation(work_index, graph, seeds, connected))
    output.extend(_bibliographic_coupling(work_index, graph, connected, focus))
    output.extend(_shared_attributes(work_index, connected, focus))
    # Deduplicate and keep the strongest basis for each pair/type.
    grouped = {}
    for edge in output:
        key = (edge["from"], edge["to"], edge["relation_type"])
        existing = grouped.get(key)
        if existing is None or edge["confidence"] > existing["confidence"]:
            grouped[key] = edge
    direct_works = set(direct_works or ())
    seed_works = set(seeds or ())
    kept = []
    suppressed = []
    for edge in sorted(grouped.values(), key=lambda item: (item["from"], item["to"], item["relation_type"])):
        if edge["from"] in seed_works or edge["to"] in seed_works:
            suppressed.append(edge)
            continue
        # Two works already directly connected to the seed are already in the
        # shortlist.  Their co-citation/coupling edge is redundant context, not
        # a newly discovered parallel work.
        if (edge["relation_type"] in ("co_citation", "bibliographic_coupling")
                and edge["from"] in direct_works and edge["to"] in direct_works):
            suppressed.append(edge)
            continue
        kept.append(edge)
    if suppressed_out is not None:
        suppressed_out.extend(suppressed)
    seed_related = _seed_related(work_index, graph, seed_works)
    return (seed_related + kept)[:max_pairs]


def _seed_related(work_index, graph, seeds, limit_per_seed=12):
    """Trace both observed legs for parallels that have no direct citation to the seed."""
    outgoing, incoming = graph["outgoing"], graph["incoming"]
    result = {}
    for seed in sorted(seeds):
        backward = outgoing.get(seed, ())
        forward = incoming.get(seed, ())
        direct = set(seeds)
        direct.update(edge["to"] for edge in backward)
        direct.update(edge["from"] for edge in forward)
        pairs = defaultdict(dict)

        def collect(kind, anchor, seed_edge, candidate_edges, endpoint):
            for edge in candidate_edges:
                other = edge[endpoint]
                if other in direct or not work_index.get(other, {}).get("title"):
                    continue
                if not all(row.get("source_path") and row.get("locator") and row.get("evidence")
                           and row["confidence"] >= 0.55 for row in (seed_edge, edge)):
                    continue
                pairs[kind, other][anchor] = (seed_edge, edge)

        for first in forward:
            collect("co_citation", first["from"], first, outgoing.get(first["from"], ()), "to")
        for first in backward:
            collect("bibliographic_coupling", first["to"], first, incoming.get(first["to"], ()), "from")

        proposals = []
        for (kind, other), anchors in pairs.items():
            ordered = sorted(anchors.items(),
                             key=lambda pair: (-min(edge["confidence"] for edge in pair[1]), pair[0]))
            support = len(ordered)
            if support == 1 and work_index[other].get("metadata_completeness") not in ("full", "partial"):
                continue
            basis = [{"kind": kind, "anchor": anchor, "edge_id": edge["edge_id"],
                      "from": edge["from"], "to": edge["to"], "path": edge["source_path"],
                      "provider": edge["source"], "locator": edge["locator"], "evidence": edge["evidence"]}
                     for anchor, pair in ordered[:3] for edge in pair]
            confidence = min(0.76, 0.45 + 0.07 * support,
                             max(min(edge["confidence"] for edge in pair) for pair in anchors.values()))
            label = "Common citing works" if kind == "co_citation" else "Shared references"
            relationship = _related_base(seed, other, kind, confidence, basis,
                                         label + ": " + ", ".join(anchor for anchor, _ in ordered[:3]))
            relationship.update({"seed_anchor": seed, "support_count": support})
            proposals.append(relationship)

        proposals.sort(key=lambda edge: (-edge["confidence"], -edge["support_count"], edge["edge_id"]))
        for edge in proposals[:limit_per_seed]:
            result.setdefault(edge["edge_id"], edge)
    return list(result.values())


def _related_base(left, right, relation_type, confidence, basis, evidence):
    ordered = sorted([left, right])
    first = basis[0] if basis else {}
    return {
        "edge_id": "r:" + sha1_short(ordered[0] + "|" + ordered[1] + "|" + relation_type, 14),
        "from": ordered[0],
        "to": ordered[1],
        "direction": "related",
        "relation_type": relation_type,
        "status": "resolved",
        "confidence": clamp(confidence),
        "source": (first.get("provider", "") if first else "") or "structured metadata",
        "source_path": first.get("path", "") if first else "",
        "locator": (first.get("locator", "") if first else "") or first.get("path", "") or "/",
        "evidence": evidence,
        "basis": basis,
        "symmetric": relation_type in ("co_citation", "bibliographic_coupling", "shared_author",
                                       "shared_institution", "shared_dataset", "shared_method"),
    }


def _co_citation(work_index, graph, seeds, connected):
    pair_citers = defaultdict(lambda: {"citers": [], "locations": []})
    for citer, edges in graph["outgoing"].items():
        targets = [edge["to"] for edge in edges if edge["to"] in work_index][:80]
        if len(targets) < 2:
            continue
        for left, right in combinations(sorted(set(targets)), 2):
            if (left, right) in connected or (right, left) in connected:
                continue
            entry = pair_citers[(left, right)]
            if citer not in [item["work_id"] for item in entry["citers"]]:
                entry["citers"].append({"work_id": citer, "title": work_index.get(citer, {}).get("title", "")})
            for edge in edges:
                if edge["to"] in (left, right):
                    entry["locations"].append({"citer": citer, "target": edge["to"],
                                               "path": edge.get("source_path", ""),
                                               "provider": edge.get("source", ""),
                                               "locator": edge.get("locator", ""),
                                               "evidence": edge.get("evidence", "")})
    output = []
    for (left, right), entry in pair_citers.items():
        citer_count = len(entry["citers"])
        seed_involved = bool({item["work_id"] for item in entry["citers"]} & set(seeds))
        if citer_count < 2 and not seed_involved:
            continue
        confidence = 0.42 if citer_count == 1 else clamp(0.55 + 0.05 * (citer_count - 2), 0.55, 0.75)
        basis = [{"kind": "co_citation", "citer": item["work_id"], "path": location["path"],
                  "locator": location["locator"], "evidence": location["evidence"],
                  "provider": location.get("provider", "")}
                 for item in entry["citers"] for location in entry["locations"]
                 if location["citer"] == item["work_id"]]
        evidence = "Co-cited by " + ", ".join(item["work_id"] for item in entry["citers"]) + \
                   " at " + ", ".join(sorted({location["locator"] for location in entry["locations"] if location["locator"]}))
        output.append(_related_base(left, right, "co_citation", confidence, basis, evidence))
    return output


def _bibliographic_coupling(work_index, graph, connected, focus):
    references = {work_id: {edge["to"] for edge in edges}
                  for work_id, edges in graph["outgoing"].items()}
    output = []
    candidates = sorted(references)
    for left_index, left in enumerate(candidates):
        for right in candidates[left_index + 1:]:
            if (left, right) in connected or (right, left) in connected:
                continue
            shared = references[left] & references[right]
            if not shared:
                continue
            if left not in focus and right not in focus:
                continue
            locations = []
            for target in sorted(shared):
                for work_id in (left, right):
                    for edge in graph["outgoing"].get(work_id, []):
                        if edge["to"] == target:
                            locations.append({"work": work_id, "target": target,
                                              "path": edge.get("source_path", ""),
                                              "provider": edge.get("source", ""),
                                              "locator": edge.get("locator", ""),
                                              "evidence": edge.get("evidence", "")})
                            break
            confidence = clamp(0.52 + 0.05 * (len(shared) - 1), 0.52, 0.72)
            evidence = ("Shares " + str(len(shared)) + " reference(s) with " + right
                        + ": " + ", ".join(sorted(shared)))
            output.append(_related_base(left, right, "bibliographic_coupling", confidence,
                                        locations[:12], evidence))
    return output


def _shared_attributes(work_index, connected, focus):
    output = []
    works = sorted(work_index.values(), key=lambda item: item["work_id"])
    for left_index, left in enumerate(works):
        for right in works[left_index + 1:]:
            if (left["work_id"], right["work_id"]) in connected or (
                    right["work_id"], left["work_id"]) in connected:
                continue
            if left["work_id"] not in focus and right["work_id"] not in focus:
                continue
            for relation, field, confidence in (
                ("shared_dataset", "datasets", 0.5),
                ("shared_method", "methods", 0.5),
                ("shared_institution", "affiliations", 0.3),
            ):
                shared = {folded(item) for item in left.get(field, [])} & {
                    folded(item) for item in right.get(field, [])}
                shared = {item for item in shared if item}
                if not shared:
                    continue
                if relation == "shared_institution" and len(shared) == 0:
                    continue
                evidence = f"Shared {field}: " + ", ".join(sorted(shared))
                basis = [{"kind": relation, "value": value,
                          "provider": (left.get("field_evidence", {}).get("title") or {}).get("provider", ""),
                          "path": (left.get("field_evidence", {}).get("title") or {}).get("path", ""),
                          "locator": (left.get("field_evidence", {}).get("title") or {}).get("locator", ""),
                          "evidence": f"shared {field}: {value}",
                          "left_source": left.get("field_evidence", {}).get("title"),
                          "right_source": right.get("field_evidence", {}).get("title")}
                         for value in sorted(shared)]
                output.append(_related_base(left["work_id"], right["work_id"], relation,
                                            confidence, basis, evidence))
            # Shared author is only offered when at least two author names overlap
            # or the shared author is the first author of both works.
            left_authors = {folded(item) for item in left.get("authors", [])}
            right_authors = {folded(item) for item in right.get("authors", [])}
            shared_authors = {item for item in left_authors & right_authors if item}
            first_shared = (left.get("authors") and right.get("authors")
                            and folded(left["authors"][0]) == folded(right["authors"][0]))
            left_source = left.get("field_evidence", {}).get("authors") or {}
            right_source = right.get("field_evidence", {}).get("authors") or {}
            if (shared_authors and (len(shared_authors) >= 2 or first_shared)
                    and all(source.get("path") and source.get("locator") and source.get("evidence")
                            for source in (left_source, right_source))):
                evidence = "Shared author(s): " + ", ".join(sorted(shared_authors))
                basis = [{"kind": "shared_author", "author": value, **left_source,
                          "left_source": left_source, "right_source": right_source}
                         for value in sorted(shared_authors)]
                output.append(_related_base(left["work_id"], right["work_id"], "shared_author",
                                            0.34 if len(shared_authors) == 1 else 0.42,
                                            basis, evidence))
    return output


def attach_paths_to_works(works, paths):
    by_target = defaultdict(list)
    for path in paths:
        by_target[path["to"]].append(path)
    for work in works:
        routes = sorted(by_target.get(work["work_id"], []),
                        key=lambda item: (item["depth"], -item["confidence"]))
        work["paths"] = routes
        work["best_path"] = routes[0] if routes else None
        work["depth"] = routes[0]["depth"] if routes else None
        work["evidence_role"] = _role(routes[0]) if routes else ""
    return works


def _role(path):
    if not path:
        return ""
    if path.get("path_type") == "reference_chain":
        return "cited_by_seed" if path["depth"] == 1 else "cited_by_expanded"
    return "cites_seed" if path["depth"] == 1 else "cites_expanded"


def annotate_seed_paths(seeds, graph, max_depth=2):
    paths = citation_paths(seeds, graph, max_depth)
    return paths
