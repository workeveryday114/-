"""Build separate citation and work-relation graphs from retained metadata."""

from collections import defaultdict, deque

from records import biomedical_accession, citation_id, doi, escape, folded, plain, walk_records


CITATION_FORWARD = {"references", "cites", "is-reference-to"}
CITATION_REVERSE = {"is-referenced-by", "is-cited-by"}


EUROPE_PMC_EDITORIAL_RELATIONS = {
    "retraction in": ("editorial_retraction", True),
    "retraction of": ("editorial_retraction", False),
    "partial retraction in": ("editorial_partial_retraction", True),
    "partial retraction of": ("editorial_partial_retraction", False),
    "expression of concern in": ("editorial_expression_of_concern", True),
    "expression of concern for": ("editorial_expression_of_concern", False),
    "erratum in": ("editorial_correction", True),
    "erratum for": ("editorial_correction", False),
}

EDITORIAL_TYPES = {
    "retracted publication": "retracted_publication",
    "retraction notice": "retraction_notice",
    "retraction of publication": "retraction_notice",
    "expression of concern": "expression_of_concern",
    "published erratum": "correction_notice",
}


def path_record(raw, namespace=""):
    if isinstance(raw, dict):
        if identifier := doi(raw.get("DOI") or raw.get("doi")):
            return identifier
        raw_id = raw.get("id") or raw.get("pmid") or raw.get("pmcid") or raw.get("paperId")
        scope = "MED" if raw.get("pmid") else "PMC" if raw.get("pmcid") else plain(raw.get("source"))
        return namespaced(raw_id, scope or namespace)
    return citation_id(raw)


def namespaced(raw, source):
    identifier = citation_id(raw)
    if identifier and (source := source.upper()) in ("MED", "PMC", "AGR", "CBA", "PPR", "PAT"):
        return source + ":" + identifier if ":" not in identifier else identifier
    return identifier


def native_editorial_statuses(data):
    for raw, pointer, _ in walk_records(data):
        identifier = path_record(raw)
        if not identifier:
            continue
        container = raw.get("pubTypeList")
        entries = container.get("pubType") if isinstance(container, dict) else None
        observed = []
        if isinstance(entries, list):
            observed.extend((f"{pointer}/pubTypeList/pubType/{index}", value, [value])
                            for index, value in enumerate(entries) if isinstance(value, str))
        if isinstance(raw.get("pubType"), str):
            value = raw["pubType"]
            observed.append((f"{pointer}/pubType", value, value.split(";")))
        for location, value, labels in observed:
            for kind in dict.fromkeys(EDITORIAL_TYPES[key] for label in labels
                                      if (key := folded(label)) in EDITORIAL_TYPES):
                yield identifier, location, kind, value


def europe_pmc_editorial_edges(raw, pointer, identifier):
    container = raw.get("commentCorrectionList")
    entries = container.get("commentCorrection") if isinstance(container, dict) else None
    if not isinstance(entries, list):
        return
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        relation = EUROPE_PMC_EDITORIAL_RELATIONS.get(folded(entry.get("type")))
        target = biomedical_accession(path_record(entry))
        if relation and target:
            kind, backwards = relation
            origin, destination = (target, identifier) if backwards else (identifier, target)
            yield origin, destination, f"{pointer}/commentCorrectionList/commentCorrection/{index}", "work_relation", kind


def native_edges(data):
    for raw, pointer, _ in walk_records(data):
        identifier = path_record(raw)
        if not identifier:
            continue
        yield from europe_pmc_editorial_edges(raw, pointer, identifier)
        references = raw.get("reference")
        if isinstance(references, list):
            for index, cited in enumerate(references):
                if isinstance(cited, dict) and (target := doi(cited.get("DOI") or cited.get("doi"))):
                    yield identifier, target, f"{pointer}/reference/{index}", "citation", "bibliography"
        for field, backwards in (("update-to", False), ("updated-by", True)):
            updates = raw.get(field)
            if not isinstance(updates, list):
                continue
            for index, entry in enumerate(updates):
                if not isinstance(entry, dict):
                    continue
                nested = entry.get("updated")
                target = doi(entry.get("DOI") or entry.get("doi") or (nested.get("DOI") if isinstance(nested, dict) else ""))
                kind = plain(entry.get("type")).casefold().replace("-", "_").replace(" ", "_")
                if target and kind in ("retraction", "partial_retraction", "withdrawal", "correction", "expression_of_concern"):
                    start, end = (target, identifier) if backwards else (identifier, target)
                    yield start, end, f"{pointer}/{field}/{index}", "work_relation", "editorial_" + kind
        relations = raw.get("relation")
        if not isinstance(relations, dict):
            continue
        for relation, entries in relations.items():
            if not isinstance(entries, list):
                continue
            for index, link in enumerate(entries):
                if not isinstance(link, dict) or plain(link.get("id-type")).lower() != "doi":
                    continue
                target = doi(link.get("id"))
                if not target:
                    continue
                location = f"{pointer}/relation/{escape(relation)}/{index}"
                if relation in CITATION_FORWARD:
                    yield identifier, target, location, "citation", relation
                elif relation in CITATION_REVERSE:
                    yield target, identifier, location, "citation", relation
                else:
                    yield identifier, target, location, "work_relation", relation

    if isinstance(data, dict):
        request = data.get("request")
        source = plain(request.get("source")) if isinstance(request, dict) else ""
        identifier = namespaced(request.get("id"), source) if source else ""
        seed = data.get("seed") if isinstance(data.get("seed"), dict) else {}
        identifier = path_record(seed) or identifier
        if identifier:
            for name, key, forward in (("referenceList", "reference", False),
                                       ("citationList", "citation", True)):
                container = data.get(name)
                if not isinstance(container, dict) or not isinstance(container.get(key), list):
                    continue
                for index, raw in enumerate(container[key]):
                    if not isinstance(raw, dict) or not (target := path_record(raw)):
                        continue
                    start, end = (target, identifier) if forward else (identifier, target)
                    yield start, end, f"/{name}/{key}/{index}", "citation", "provider_" + key


def declared_edges(data, origin=""):
    wrappers = [(data, origin)]
    if isinstance(data, dict):
        wrappers += [(data[key], origin + "/" + key) for key in ("reference_graph", "citation_graph", "citations")
                     if key in data]
        seed = data.get("seed")
        if isinstance(seed, dict) and (identifier := path_record(seed)):
            for name in ("references", "citations"):
                entries = data.get(name)
                if not isinstance(entries, list):
                    continue
                for index, raw in enumerate(entries):
                    if not isinstance(raw, dict) or not (target := path_record(raw)):
                        continue
                    start, end = (identifier, target) if name == "references" else (target, identifier)
                    yield start, end, f"{origin}/{name}/{index}", "citation", "retained_" + name
        for name in ("input", "inputs", "parameters", "retrieval"):
            if isinstance(data.get(name), dict):
                yield from declared_edges(data[name], f"{origin}/{name}")
    for wrapper, prefix in wrappers:
        if isinstance(wrapper, dict) and "edges" in wrapper:
            wrapper, prefix = wrapper["edges"], prefix + "/edges"
        if not isinstance(wrapper, list):
            continue
        for index, edge in enumerate(wrapper):
            if not isinstance(edge, dict):
                continue
            start = path_record(edge.get("from") or edge.get("citing") or edge.get("citing_doi"))
            end = path_record(edge.get("to") or edge.get("cited") or edge.get("cited_doi"))
            kind = plain(edge.get("kind") or edge.get("relation")) or "citation"
            if start and end:
                edge_type = "citation" if kind in {"citation", *CITATION_FORWARD, *CITATION_REVERSE} else "work_relation"
                if kind in CITATION_REVERSE:
                    start, end = end, start
                yield start, end, f"{prefix}/{index}", edge_type, kind


def provider_windows(path, data, aliases):
    if not isinstance(data, dict) or not isinstance(data.get("request"), dict):
        return
    request = data["request"]
    source = plain(request.get("source"))
    original = namespaced(request.get("id"), source)
    if not original:
        return
    for bucket, entries, direction in (("referenceList", "reference", "backward"),
                                        ("citationList", "citation", "forward")):
        group = data.get(bucket)
        if not isinstance(group, dict) or not isinstance(group.get(entries), list):
            continue
        count = len(group[entries])
        total = data.get("hitCount")
        if not isinstance(total, int):
            continue
        yield {"direction": direction, "requested_id": original, "record_id": aliases.get(original, original),
               "reported_total": total, "captured_entries": count, "page_size": request.get("pageSize"),
               "offset": request.get("offSet"), "status": "partial" if count < total else "complete",
               "evidence": {"path": path, "list_pointer": f"/{bucket}/{entries}", "total_pointer": "/hitCount"}}


def graphs_from(documents, aliases):
    grouped = {}
    statuses = []
    for path, data in documents:
        for original, pointer, kind, value in native_editorial_statuses(data):
            statuses.append({"record_id": aliases.get(original, original), "kind": kind,
                             "evidence": {"path": path, "pointer": pointer, "editorial_status": kind,
                                          "source_id": original, "value": value}})
        for generator in (declared_edges, native_edges):
            for raw_start, raw_end, pointer, edge_type, relationship in generator(data):
                start, end = aliases.get(raw_start, raw_start), aliases.get(raw_end, raw_end)
                kind = "citation" if edge_type == "citation" else relationship
                edge = grouped.setdefault((start, end, kind), {"from": start, "to": end, "kind": kind,
                                                               "evidence": None, "source_locations": []})
                anchor = {"path": path, "pointer": pointer, "source_ids": [raw_start, raw_end],
                          "relationship": relationship}
                if anchor not in edge["source_locations"]:
                    edge["source_locations"].append(anchor)
                if edge["evidence"] is None:
                    edge["evidence"] = anchor
    nodes = set(aliases.values())
    output = {"retained_edges": [], "unresolved_edges": [], "work_relations": [], "editorial_statuses": statuses,
              "source_windows": [window for path, data in documents for window in provider_windows(path, data, aliases)]}
    for edge in grouped.values():
        unresolved = [key for key in ("from", "to") if edge[key] not in nodes]
        if edge["kind"] != "citation":
            output["work_relations"].append({**edge, "missing_metadata_endpoints": unresolved})
        elif unresolved:
            output["unresolved_edges"].append({**edge, "missing_metadata_endpoints": unresolved})
        else:
            output["retained_edges"].append(edge)
    return output


def trace_neighborhood(edges, roots, direction="both", max_depth=1):
    paths = defaultdict(list)
    incoming, outgoing = defaultdict(list), defaultdict(list)
    for edge in edges:
        outgoing[edge["from"]].append(edge)
        incoming[edge["to"]].append(edge)
    for seed in sorted(roots):
        for side in ("backward", "forward"):
            if direction not in (side, "both"):
                continue
            adjacency = outgoing if side == "backward" else incoming
            endpoint = "to" if side == "backward" else "from"
            visited = {seed}
            queue = deque([(seed, [])])
            while queue:
                node, chain = queue.popleft()
                if len(chain) >= max_depth:
                    continue
                for edge in sorted(adjacency[node], key=lambda item: item[endpoint]):
                    target = edge[endpoint]
                    if target in visited:
                        continue
                    visited.add(target)
                    path = chain + [edge]
                    paths[target].append({"seed_id": seed, "direction": side, "depth": len(path), "path": path})
                    queue.append((target, path))
    return dict(paths)


def graph_selection(specification, graph, aliases, ambiguous_accessions=()):
    if specification is None:
        return None
    if not isinstance(specification, dict):
        raise ValueError("reference_search must be an object")
    seed_input = specification.get("seeds")
    if isinstance(seed_input, str):
        seed_input = [seed_input]
    if not isinstance(seed_input, list) or not seed_input:
        raise ValueError("reference_search.seeds must specify at least one retained work ID")
    direction = specification.get("direction", "both")
    depth = int(specification.get("max_depth", 1))
    minimum_depth = int(specification.get("min_depth", 1))
    if direction not in ("forward", "backward", "both") or depth not in (1, 2):
        raise ValueError("reference_search requires direction forward, backward or both and depth 1 or 2")
    if minimum_depth not in (1, 2) or minimum_depth > depth:
        raise ValueError("reference_search.min_depth must be 1 or 2 and not exceed max_depth")
    seed_ids = list(dict.fromkeys(path_record(value) for value in seed_input))
    metadata_ids = set(aliases.values())
    metadata_roots = {aliases[key] for key in seed_ids if key in aliases}
    unindexed_seeds = set(seed_ids) - aliases.keys()
    edge_nodes = {edge[side] for edge in graph["unresolved_edges"] for side in ("from", "to")}
    ambiguous = set(ambiguous_accessions)
    graph_only_roots = {key for key in unindexed_seeds & edge_nodes
                        if key not in ambiguous and (doi(key) or ":" in key)}
    roots = metadata_roots | graph_only_roots
    unresolved_seeds = sorted(unindexed_seeds - graph_only_roots)
    stable_graph_nodes = {key for key in edge_nodes
                          if doi(key) or (accession := biomedical_accession(key)) and accession not in ambiguous}
    acceptable_nodes = metadata_ids | graph_only_roots | stable_graph_nodes
    all_citations = graph["retained_edges"] + graph["unresolved_edges"]
    eligible_edges = [edge for edge in all_citations
                      if edge["from"] in acceptable_nodes and edge["to"] in acceptable_nodes]
    paths = trace_neighborhood(eligible_edges, roots, direction, depth)
    # Optional exact-depth window. Default 1 keeps prior behavior.
    paths = {key: [route for route in routes
                   if minimum_depth <= route["depth"] <= depth]
             for key, routes in paths.items()}
    paths = {key: routes for key, routes in paths.items() if routes}
    sides = ("backward", "forward") if direction == "both" else (direction,)
    locations = {side: roots | {key for key, routes in paths.items()
                               if any(route["direction"] == side and route["depth"] < depth for route in routes)}
                 for side in sides}
    blocked = [edge for edge in graph["unresolved_edges"]
               if edge["from"] in locations.get("backward", ()) or edge["to"] in locations.get("forward", ())]
    metadata_unavailable = sorted(paths.keys() - metadata_ids - roots)
    if specification.get("include_seeds") is not True:
        paths = {key: value for key, value in paths.items() if key not in roots}
    else:
        for key in metadata_roots:
            paths.setdefault(key, []).insert(0, {"seed_id": key, "depth": 0, "direction": "seed", "path": []})
    paths = {key: value for key, value in paths.items() if key in metadata_ids}
    for routes in paths.values():
        for route in routes:
            next_node = "to" if route["direction"] == "backward" else "from"
            missing = [edge[next_node] for edge in route["path"][:-1] if edge[next_node] not in metadata_ids]
            if missing:
                route["intermediate_metadata_unavailable"] = missing
    windows = [window for window in graph["source_windows"]
               if window["record_id"] in locations.get(window["direction"], ())]
    inventories = defaultdict(list)
    for window in windows:
        inventories[(window["record_id"], window["direction"])].append(window)
    incomplete = []
    for (root, side), pages in inventories.items():
        left, right = ("from", "to") if side == "backward" else ("to", "from")
        relationship = "provider_reference" if side == "backward" else "provider_citation"
        captured = {edge[right] for edge in all_citations if edge[left] == root
                    and any(source["relationship"] == relationship for source in edge["source_locations"])}
        reported = max(page["reported_total"] for page in pages)
        if len(captured) < reported:
            incomplete.append({"record_id": root, "direction": side, "reported_total": reported,
                               "distinct_documented_endpoints": len(captured), "source_windows": pages})
    return {"seed_ids": sorted(roots), "seed_metadata_unavailable": sorted(graph_only_roots),
            "unresolved_seeds": unresolved_seeds, "metadata_unavailable_works": metadata_unavailable,
            "direction": direction,
            "source_windows": windows, "incomplete_windows": incomplete,
            "max_depth": depth, "reachable_works": paths, "blocked_links": blocked,
            "require_connection": specification.get("require_connection", True) is not False}
