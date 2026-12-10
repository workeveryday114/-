"""Select and account for seed-relative citation paths."""

from collections import defaultdict

from graph import citation_paths


def expand(seeds, graph, direction="both", max_depth=2, secondary_limit=240):
    steps = {"backward": ["reference"], "forward": ["citation"]}.get(
        direction, ["reference", "citation"])
    paths = citation_paths(seeds, graph, max_depth, directions=steps)
    retained = []
    pruning = []
    direct_targets = {path["to"] for path in paths if path["direct"]}
    secondary_targets = set()
    for path in paths:
        target = path["to"]
        if not path["direct"] and target not in direct_targets and target not in secondary_targets:
            if len(secondary_targets) >= secondary_limit:
                pruning.append({"reason": "secondary_candidate_limit", "seed": path["from"],
                                "target": target, "path_type": path["path_type"],
                                "edge_ids": [hop["edge_id"] for hop in path["hops"]]})
                continue
            secondary_targets.add(target)
        retained.append(path)

    discovery = {}
    by_layer = defaultdict(lambda: {"discovered_backward": [], "discovered_forward": []})
    for path in retained:
        target = path["to"]
        side = "backward" if path["path_type"] == "reference_chain" else "forward"
        by_layer[path["depth"]]["discovered_" + side].append(target)
        discovery.setdefault(target, path)

    stops = []
    for seed in seeds:
        for step in steps:
            adjacency = graph["outgoing"] if step == "reference" else graph["incoming"]
            if not adjacency.get(seed):
                stops.append({"work_id": seed, "step": step, "reason": "no_retained_edges", "depth": 1})
                continue
            if max_depth == 2:
                endpoint = "to" if step == "reference" else "from"
                for edge in adjacency[seed]:
                    middle = edge[endpoint]
                    if not any(candidate[endpoint] != seed and candidate["confidence"] >= 0.35
                               for candidate in adjacency.get(middle, ())):
                        stops.append({"work_id": middle, "seed": seed, "step": step,
                                      "reason": "no_retained_continuation", "depth": 2})
    stops.append({"reason": "depth_limit", "depth": max_depth})
    if pruning:
        stops.append({"reason": "secondary_candidate_limit", "limit": secondary_limit,
                      "omitted_paths": len(pruning)})
    return {
        "paths": retained,
        "discovery": discovery,
        "depth_reached": max(by_layer, default=0),
        "node_count": len(set(discovery) | set(seeds)),
        "layers": [{"depth": depth, **by_layer[depth]} for depth in sorted(by_layer)],
        "pruning": pruning,
        "stop_reasons": stops,
        "truncated": bool(pruning),
    }
