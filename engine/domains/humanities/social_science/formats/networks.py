"""Networks: GEXF, GraphML and Pajek read / written, and graph metrics (Brandes betweenness, closeness, clustering)."""

from __future__ import annotations

import re
from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from engine.formats.common.safety import safe_xml

from engine.domains.humanities.social_science.formats.common import MAX_NODES_PATHS, _children, _iter, _local


# --------------------------------------------------------------------------- #
# Networks
# --------------------------------------------------------------------------- #

@dataclass
class Graph:
    directed: bool = False
    nodes: dict[str, str] = field(default_factory=dict)            # id -> label
    edges: list[tuple[str, str, float]] = field(default_factory=list)


def read_graph(path: Path) -> Graph:
    suffix = path.suffix.lower()
    if suffix == ".net":
        return _read_pajek(path.read_text(encoding="utf-8", errors="replace"))
    root = safe_xml(path.read_bytes())
    kind = _local(root.tag)
    if kind == "gexf":
        return _read_gexf(root)
    if kind == "graphml":
        return _read_graphml(root)
    raise ValueError(f"not a GEXF / GraphML / Pajek network: {path.name}")


def _weight(text) -> float:
    try:
        return float(text)
    except (TypeError, ValueError):
        return 1.0


def _read_gexf(root) -> Graph:
    graph_el = _iter(root, "graph")[0]
    graph = Graph(directed=(graph_el.get("defaultedgetype") or "undirected") == "directed")
    for node in _iter(graph_el, "node"):
        graph.nodes[node.get("id")] = node.get("label") or node.get("id")
    for edge in _iter(graph_el, "edge"):
        graph.edges.append((edge.get("source"), edge.get("target"), _weight(edge.get("weight", 1))))
    return graph


def _read_graphml(root) -> Graph:
    keys = {key.get("id"): (key.get("attr.name") or "").lower() for key in _iter(root, "key")}
    graph_el = _iter(root, "graph")[0]
    graph = Graph(directed=(graph_el.get("edgedefault") or "undirected") == "directed")
    for node in _iter(graph_el, "node"):
        label = next((d.text for d in _children(node, "data") if keys.get(d.get("key")) in ("label", "name")), None)
        graph.nodes[node.get("id")] = (label or node.get("id")).strip()
    for edge in _iter(graph_el, "edge"):
        weight = next((d.text for d in _children(edge, "data") if keys.get(d.get("key")) == "weight"), 1)
        graph.edges.append((edge.get("source"), edge.get("target"), _weight(weight)))
    return graph


def _read_pajek(text: str) -> Graph:
    graph, section = Graph(), ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("%"):
            continue
        if line.startswith("*"):
            section = line.split()[0].lower()
            if section == "*arcs":
                graph.directed = True
            continue
        if section == "*vertices":
            match = re.match(r'^(\S+)\s+"([^"]*)"|^(\S+)\s+(\S+)|^(\S+)$', line)
            if match:
                ident = match.group(1) or match.group(3) or match.group(5)
                graph.nodes[ident] = match.group(2) or match.group(4) or ident
        elif section in ("*edges", "*arcs"):
            parts = line.split()
            if len(parts) >= 2:
                graph.edges.append((parts[0], parts[1], _weight(parts[2]) if len(parts) > 2 else 1.0))
        elif section in ("*edgeslist", "*arcslist"):
            parts = line.split()
            graph.directed = graph.directed or section == "*arcslist"
            graph.edges += [(parts[0], other, 1.0) for other in parts[1:]]
    return graph


def _neighbours(graph: Graph, directed: bool) -> dict[str, set[str]]:
    result = {node: set() for node in graph.nodes}
    for source, target, _w in graph.edges:
        result.setdefault(source, set()).add(target)
        result.setdefault(target, set())
        if not directed:
            result[target].add(source)
    return result


def _bfs(adjacency, start) -> dict[str, int]:
    distance = {start: 0}
    queue = deque([start])
    while queue:
        node = queue.popleft()
        for other in adjacency[node]:
            if other not in distance:
                distance[other] = distance[node] + 1
                queue.append(other)
    return distance


def _betweenness(adjacency) -> dict[str, float]:
    """Brandes (unweighted). Undirected graphs: each pair counted once (halved), like networkx's default."""
    score = dict.fromkeys(adjacency, 0.0)
    for source in adjacency:
        stack, preds = [], {v: [] for v in adjacency}
        sigma = dict.fromkeys(adjacency, 0.0)
        sigma[source] = 1.0
        dist = {source: 0}
        queue = deque([source])
        while queue:
            v = queue.popleft()
            stack.append(v)
            for w in adjacency[v]:
                if w not in dist:
                    dist[w] = dist[v] + 1
                    queue.append(w)
                if dist[w] == dist[v] + 1:
                    sigma[w] += sigma[v]
                    preds[w].append(v)
        delta = dict.fromkeys(adjacency, 0.0)
        while stack:
            w = stack.pop()
            for v in preds[w]:
                delta[v] += sigma[v] / sigma[w] * (1 + delta[w])
            if w != source:
                score[w] += delta[w]
    return score


def graph_metrics(graph: Graph, top: int = 15) -> dict:
    nodes = list(graph.nodes)
    n, m = len(nodes), len(graph.edges)
    undirected = _neighbours(graph, False)
    directed = _neighbours(graph, True) if graph.directed else undirected
    components, seen = [], set()
    for node in undirected:
        if node not in seen:
            part = set(_bfs(undirected, node))
            seen |= part
            components.append(len(part))
    possible = n * (n - 1) if graph.directed else n * (n - 1) / 2
    degree = Counter()
    in_degree, out_degree, strength = Counter(), Counter(), Counter()
    for source, target, weight in graph.edges:
        degree[source] += 1
        degree[target] += 1
        out_degree[source] += 1
        in_degree[target] += 1
        strength[source] += weight
        strength[target] += weight

    def ranked(values: dict, digits: int = 4):
        return [{"node": graph.nodes.get(k, k), "value": round(float(v), digits)}
                for k, v in sorted(values.items(), key=lambda kv: (-kv[1], str(kv[0])))[:top]]

    result = {"directed": graph.directed, "nodes": n, "edges": m,
              "density": round(m / possible, 6) if possible else 0.0,
              "components": len(components), "largest_component": max(components) if components else 0,
              "top_degree": ranked({k: degree[k] for k in nodes}),
              "top_weighted_degree": ranked({k: strength[k] for k in nodes})}
    if graph.directed:
        result["top_in_degree"] = ranked({k: in_degree[k] for k in nodes})
        result["top_out_degree"] = ranked({k: out_degree[k] for k in nodes})
    clustering = {}
    for node, others in undirected.items():
        others = others - {node}
        k = len(others)
        if k < 2:
            clustering[node] = 0.0
            continue
        links = sum(1 for a in others for b in others if a < b and b in undirected[a])
        clustering[node] = 2 * links / (k * (k - 1))
    result["average_clustering"] = round(sum(clustering.values()) / n, 6) if n else 0.0
    if n <= MAX_NODES_PATHS:
        between = _betweenness(directed)
        scale = 1.0 / ((n - 1) * (n - 2)) if n > 2 else 0.0
        if not graph.directed:
            scale *= 2.0
            between = {k: v / 2 for k, v in between.items()}
        result["top_betweenness"] = ranked({k: v * scale for k, v in between.items()})
        closeness = {}
        for node in nodes:
            distances = _bfs(directed if not graph.directed else _reverse(directed), node)
            reach = len(distances) - 1
            total = sum(distances.values())
            closeness[node] = (reach / total) * (reach / (n - 1)) if total and n > 1 else 0.0
        result["top_closeness"] = ranked(closeness)
        result["centrality_note"] = "betweenness normalised, unweighted; closeness Wasserman-Faust (as networkx)"
    else:
        result["centrality_note"] = f"more than {MAX_NODES_PATHS} nodes: betweenness / closeness not computed here"
    return result


def _reverse(adjacency):
    reverse = {node: set() for node in adjacency}
    for node, others in adjacency.items():
        for other in others:
            reverse[other].add(node)
    return reverse


def write_graph(graph: Graph, kind: str) -> str:
    if kind == "gexf":
        nodes = "\n".join(f'      <node id={quoteattr(k)} label={quoteattr(v)}/>' for k, v in graph.nodes.items())
        edges = "\n".join(f'      <edge id="{i}" source={quoteattr(s)} target={quoteattr(t)} weight="{w:g}"/>'
                          for i, (s, t, w) in enumerate(graph.edges))
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<gexf xmlns="http://gexf.net/1.3" version="1.3">\n'
                f'  <graph defaultedgetype="{"directed" if graph.directed else "undirected"}">\n'
                f"    <nodes>\n{nodes}\n    </nodes>\n    <edges>\n{edges}\n    </edges>\n  </graph>\n</gexf>\n")
    if kind == "graphml":
        nodes = "\n".join(f'    <node id={quoteattr(k)}><data key="label">{escape(v)}</data></node>'
                          for k, v in graph.nodes.items())
        edges = "\n".join(f'    <edge source={quoteattr(s)} target={quoteattr(t)}><data key="weight">{w:g}</data></edge>'
                          for s, t, w in graph.edges)
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<graphml xmlns="http://graphml.graphdrawing.org/xmlns">\n'
                '  <key id="label" for="node" attr.name="label" attr.type="string"/>\n'
                '  <key id="weight" for="edge" attr.name="weight" attr.type="double"/>\n'
                f'  <graph edgedefault="{"directed" if graph.directed else "undirected"}">\n{nodes}\n{edges}\n'
                "  </graph>\n</graphml>\n")
    if kind == "net":
        index = {k: i for i, k in enumerate(graph.nodes, start=1)}
        # a double quote would end the label early: Pajek labels cannot hold one
        lines = [f"*Vertices {len(index)}"] + [f'{i} "{str(graph.nodes[k]).replace(chr(34), chr(39))}"'
                                                 for k, i in index.items()]
        lines.append("*Arcs" if graph.directed else "*Edges")
        lines += [f"{index[s]} {index[t]} {w:g}" for s, t, w in graph.edges if s in index and t in index]
        return "\n".join(lines) + "\n"
    raise ValueError("network format: gexf | graphml | net")
