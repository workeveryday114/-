"""Bounded two-hop expansion with explicit pruning and stop reasons.

The expansion is a breadth-first walk over the directional citation graph.  It
never uses keyword similarity.  Every node that is not expanded records why:
no retained edge, endpoint without metadata, branch budget, depth limit, or a
direction that the retained corpus cannot support.
"""

from __future__ import annotations

from collections import deque

from core import clamp, plain


def expand(seeds, graph, work_index, direction="both", max_depth=2, max_nodes=240,
           max_children_per_node=80, min_confidence=0.35):
    seeds = [seed for seed in seeds if seed in work_index]
    max_depth = max(1, min(int(max_depth or 2), 2))
    steps = []
    if direction in ("both", "backward", "reference"):
        steps.append("reference")
    if direction in ("both", "forward", "citation"):
        steps.append("citation")
    visited = set(seeds)
    discovery = {
        seed: {
            "work_id": seed,
            "depth": 0,
            "step": "seed",
            "parent": None,
            "edge_id": None,
            "confidence": 1.0,
            "route": [],
            "expandable": True,
        } for seed in seeds
    }
    frontier = list(seeds)
    layers = []
    pruning = []
    stop_reasons = []
    truncated = False
    total_nodes = len(seeds)
    for depth in range(1, max_depth + 1):
        next_frontier = []
        layer = {"depth": depth, "expanded": len(frontier), "discovered_backward": [],
                 "discovered_forward": [], "skipped": [], "stop_reasons": []}
        for node in frontier:
            if node not in work_index:
                continue
            record = work_index[node]
            expandable = depth == 1 or record.get("metadata_completeness") != "reference_only"
            if not expandable:
                stop_reasons.append({"work_id": node, "step": None,
                                     "reason": "parent_metadata_incomplete", "depth": depth})
                continue
            for step in steps:
                edges = graph["outgoing"].get(node, []) if step == "reference" else graph["incoming"].get(node, [])
                if not edges:
                    reason = "no_retained_reference_edges" if step == "reference" else "no_retained_citation_edges"
                    layer["stop_reasons"].append({"work_id": node, "step": step, "reason": reason,
                                                  "depth": depth})
                    continue
                accepted = 0
                for edge in edges:
                    target = edge["to"] if step == "reference" else edge["from"]
                    if target == node:
                        continue
                    if target in visited:
                        layer["skipped"].append({"work_id": node, "step": step, "target": target,
                                                 "reason": "already_visited", "edge_id": edge["edge_id"]})
                        continue
                    if float(edge.get("confidence", 0.5)) < min_confidence:
                        layer["skipped"].append({"work_id": node, "step": step, "target": target,
                                                 "reason": "low_confidence", "edge_id": edge["edge_id"],
                                                 "confidence": edge.get("confidence")})
                        continue
                    if accepted >= max_children_per_node:
                        truncated = True
                        layer["skipped"].append({"work_id": node, "step": step, "target": target,
                                                 "reason": "branch_limit", "edge_id": edge["edge_id"]})
                        stop_reasons.append({"work_id": node, "step": step, "reason": "branch_limit"})
                        break
                    if total_nodes >= max_nodes:
                        truncated = True
                        layer["skipped"].append({"work_id": node, "step": step, "target": target,
                                                 "reason": "node_budget", "edge_id": edge["edge_id"]})
                        stop_reasons.append({"work_id": node, "step": step, "reason": "node_budget"})
                        break
                    visited.add(target)
                    total_nodes += 1
                    accepted += 1
                    route = list(discovery[node].get("route", [])) + [{
                        "from": node if step == "reference" else target,
                        "to": target if step == "reference" else node,
                        "step": step,
                        "edge_id": edge["edge_id"],
                        "source": edge.get("source", ""),
                        "source_path": edge.get("source_path", ""),
                        "locator": edge.get("locator", ""),
                        "evidence": edge.get("evidence", ""),
                        "confidence": edge.get("confidence", 0.5),
                    }]
                    discovery[target] = {
                        "work_id": target,
                        "depth": depth,
                        "step": step,
                        "parent": node,
                        "edge_id": edge["edge_id"],
                        "confidence": edge.get("confidence", 0.5),
                        "route": route,
                        "expandable": work_index.get(target, {}).get("metadata_completeness") != "reference_only",
                    }
                    (layer["discovered_backward"] if step == "reference"
                     else layer["discovered_forward"]).append(target)
                    if discovery[target]["expandable"]:
                        next_frontier.append(target)
                if accepted == 0 and not any(
                        item for item in layer["stop_reasons"] if item["work_id"] == node and item["step"] == step):
                    layer["stop_reasons"].append({"work_id": node, "step": step,
                                                  "reason": "all_edges_pruned", "depth": depth})
        layers.append(layer)
        frontier = sorted(set(next_frontier))
        if not frontier:
            stop_reasons.append({"work_id": None, "step": None, "reason": "frontier_empty", "depth": depth})
            break
    if max_depth >= 1 and not any(layer.get("discovered_backward") or layer.get("discovered_forward")
                                  for layer in layers):
        stop_reasons.append({"work_id": None, "step": None, "reason": "no_expansion", "depth": 1})
    return {
        "depth_reached": len([layer for layer in layers
                              if layer.get("discovered_backward") or layer.get("discovered_forward")]),
        "max_depth": max_depth,
        "direction": direction,
        "steps": steps,
        "visited": sorted(visited),
        "discovery": discovery,
        "layers": layers,
        "pruning": [item for layer in layers for item in layer.get("skipped", [])],
        "stop_reasons": stop_reasons,
        "truncated": truncated,
        "node_count": total_nodes,
    }


def direction_availability(materials):
    """Which directions can the retained material support at all?"""
    backward = forward = False
    for material in materials:
        directions = material.get("directions") or {}
        backward = backward or bool(directions.get("backward"))
        forward = forward or bool(directions.get("forward"))
        for edge in material.get("edges", []):
            if edge.get("direction") == "reference":
                backward = True
            elif edge.get("direction") == "citation":
                forward = True
        for window in material.get("windows", []):
            if window.get("direction") == "backward":
                backward = True
            elif window.get("direction") == "forward":
                forward = True
    return {"backward": backward, "forward": forward}
