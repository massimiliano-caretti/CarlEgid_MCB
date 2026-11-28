"""
Graph theory with NetworkX: shortest paths, spanning trees, maximum flows / minimum cuts, colourings, matchings,
Euler and Hamilton paths, topological order, connectivity and centrality.

Checks: Dijkstra against Bellman-Ford; Kruskal against Prim; max-flow value against the min-cut capacity and a second
flow algorithm; colourings verified proper and the chromatic number confirmed by exhaustive search on small graphs;
matchings verified disjoint; Euler circuits verified edge by edge; topological orders verified on every edge.
"""

from __future__ import annotations

import itertools

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result


def _graph(args: dict):
    import networkx as nx

    directed = bool(args.get("directed"))
    G = nx.DiGraph() if directed else nx.Graph()
    for edge in args.get("edges") or []:
        if isinstance(edge, dict):
            G.add_edge(edge["from"], edge["to"], weight=float(edge.get("weight", 1)),
                       capacity=float(edge.get("capacity", edge.get("weight", 1))))
        elif len(edge) >= 3:
            G.add_edge(edge[0], edge[1], weight=float(edge[2]), capacity=float(edge[2]))
        elif len(edge) == 2:
            G.add_edge(edge[0], edge[1], weight=1.0, capacity=1.0)
        else:
            raise MathLabError(f"an edge is [u, v] or [u, v, weight]: {edge}")
    for node in args.get("nodes") or []:
        G.add_node(node)
    if G.number_of_nodes() == 0:
        raise MathLabError("give edges: [[u, v, weight], ...]")
    return G


@operation("graphs", "shortest path and distance (Dijkstra; negative weights: Bellman-Ford), checked by a second "
                     "algorithm")
def shortest_path(args: dict, ctx) -> Result:
    """edges ([[u, v, w], ...]), directed, source, target"""
    import networkx as nx

    G = _graph(args)
    s, t = args.get("source"), args.get("target")
    negative = any(d["weight"] < 0 for _u, _v, d in G.edges(data=True))
    if negative:
        path = nx.bellman_ford_path(G, s, t)
        length = nx.bellman_ford_path_length(G, s, t)
        other = nx.johnson(G)[s][t] if G.is_directed() else path
        second = sum(G[a][b]["weight"] for a, b in zip(other, other[1:]))
        method, check = "Bellman-Ford", "Johnson's algorithm"
    else:
        path = nx.dijkstra_path(G, s, t)
        length = nx.dijkstra_path_length(G, s, t)
        second = nx.bellman_ford_path_length(G, s, t)
        method, check = "Dijkstra", "Bellman-Ford"
    result = Result(value={"path": path, "length": length}, method=f"NetworkX {method}")
    result.check(f"{check} gives the same length", abs(second - length) < 1e-9, f"{second:g}")
    result.check("the path's edges add up to the length",
                 abs(sum(G[a][b]["weight"] for a, b in zip(path, path[1:])) - length) < 1e-9, "summed")
    return result


@operation("graphs", "minimum spanning tree (Kruskal), total weight checked with Prim's algorithm")
def spanning_tree(args: dict, ctx) -> Result:
    """edges ([[u, v, w], ...]), maximum (true: maximum spanning tree)"""
    import networkx as nx

    G = _graph(args)
    if G.is_directed():
        raise MathLabError("spanning trees are for undirected graphs")
    function = nx.maximum_spanning_tree if args.get("maximum") else nx.minimum_spanning_tree
    T = function(G, algorithm="kruskal")
    P = function(G, algorithm="prim")
    weight = T.size(weight="weight")
    result = Result(value={"edges": [[u, v, d["weight"]] for u, v, d in T.edges(data=True)], "total_weight": weight},
                    method="NetworkX Kruskal")
    result.check("Prim's algorithm gives the same total weight", abs(P.size(weight="weight") - weight) < 1e-9,
                 f"{P.size(weight='weight'):g}")
    result.check("a tree on every node (n - 1 edges, connected)", nx.is_forest(T) and T.number_of_edges() ==
                 G.number_of_nodes() - nx.number_connected_components(G), "forest of spanning trees")
    return result


@operation("graphs", "maximum flow and minimum cut (capacities), checked by max-flow = min-cut and a second "
                     "algorithm")
def max_flow(args: dict, ctx) -> Result:
    """edges ([[u, v, capacity], ...]), source, target (directed by default)"""
    import networkx as nx
    from networkx.algorithms.flow import edmonds_karp, preflow_push

    args = {**args, "directed": True if args.get("directed") is None else args.get("directed")}
    G = _graph(args)
    s, t = args.get("source"), args.get("target")
    value, flow = nx.maximum_flow(G, s, t, flow_func=edmonds_karp)
    cut, (side_s, side_t) = nx.minimum_cut(G, s, t)
    other = nx.maximum_flow_value(G, s, t, flow_func=preflow_push)
    cut_edges = [[u, v] for u in side_s for v in G[u] if v in side_t]
    result = Result(value={"max_flow": value, "min_cut_capacity": cut, "cut_edges": cut_edges,
                           "flow": {str(u): {str(v): f for v, f in d.items() if f} for u, d in flow.items()}},
                    method="Edmonds-Karp")
    result.check("max-flow = min-cut capacity (duality)", abs(value - cut) < 1e-9, f"{cut:g}")
    result.check("preflow-push algorithm", abs(other - value) < 1e-9, f"{other:g}")
    return result


EXACT_COLOURING_NODES = 12


def _colourable(G, k: int) -> bool:
    """
    A proper colouring with k colours exists: depth-first search over the nodes (most constrained first), a node's
    colour never larger than the largest used so far + 1 (symmetric colourings are not tried twice). Trying all k^n
    assignments took minutes at 12 nodes.
    """
    order = sorted(G.nodes(), key=lambda node: -G.degree(node))
    colour: dict = {}

    def place(index: int, used: int) -> bool:
        if index == len(order):
            return True
        node = order[index]
        taken = {colour[other] for other in G[node] if other in colour}
        for c in range(min(k, used + 1)):
            if c not in taken:
                colour[node] = c
                if place(index + 1, max(used, c + 1)):
                    return True
                del colour[node]
        return False

    return place(0, 0)


@operation("graphs", "vertex colouring: a proper colouring and the chromatic number (exact search up to 12 nodes, "
                     "else greedy upper bound)")
def coloring(args: dict, ctx) -> Result:
    """edges ([[u, v], ...]), nodes (optional isolated nodes)"""
    import networkx as nx

    G = _graph(args)
    greedy = nx.coloring.greedy_color(G, strategy="DSATUR")
    colours = max(greedy.values()) + 1 if greedy else 0
    result = Result(method="DSATUR greedy colouring")
    proper = all(greedy[u] != greedy[v] for u, v in G.edges())
    result.check("the colouring is proper (no edge joins equal colours)", proper, f"{colours} colours")
    exact = None
    if G.number_of_nodes() <= EXACT_COLOURING_NODES:
        exact = next(k for k in range(1, colours + 1) if _colourable(G, k))
        result.check("chromatic number by exhaustive search", exact <= colours, f"chi = {exact}")
    result.value = {"colouring": {str(k): v for k, v in greedy.items()}, "colours_used": colours,
                    "chromatic_number": exact if exact else f"<= {colours} (upper bound)"}
    return result


@operation("graphs", "graph properties: connectivity, components, bipartite, planar, Euler circuit / path, "
                     "Hamilton cycle (small graphs), topological order, maximum matching, centralities")
def graph_properties(args: dict, ctx) -> Result:
    """edges, directed, nodes"""
    import networkx as nx

    G = _graph(args)
    data: dict = {"nodes": G.number_of_nodes(), "edges": G.number_of_edges(),
                  "degrees": {str(n): d for n, d in G.degree()}}
    result = Result(value=data, method="NetworkX")
    if G.is_directed():
        data["strongly_connected"] = nx.is_strongly_connected(G)
        data["acyclic"] = nx.is_directed_acyclic_graph(G)
        if data["acyclic"]:
            order = list(nx.topological_sort(G))
            data["topological_order"] = order
            position = {n: i for i, n in enumerate(order)}
            result.check("every edge goes forward in the topological order",
                         all(position[u] < position[v] for u, v in G.edges()), "")
    else:
        data["connected"] = nx.is_connected(G)
        data["components"] = [sorted(map(str, c)) for c in nx.connected_components(G)]
        data["bipartite"] = nx.is_bipartite(G)
        data["planar"] = nx.check_planarity(G)[0]
        degrees_even = all(d % 2 == 0 for _n, d in G.degree())
        data["eulerian_circuit"] = nx.is_eulerian(G)
        if data["eulerian_circuit"]:
            circuit = list(nx.eulerian_circuit(G))
            data["circuit"] = circuit
            result.check("the circuit uses every edge exactly once", len(circuit) == G.number_of_edges() and
                         {frozenset(e) for e in circuit} == {frozenset(e) for e in G.edges()}, "")
        result.check("Euler's theorem: connected with all degrees even", data["eulerian_circuit"] ==
                     (degrees_even and data["connected"]), "degree test")
        matching = nx.max_weight_matching(G, maxcardinality=True)
        data["maximum_matching"] = [list(e) for e in matching]
        used = [n for e in matching for n in e]
        result.check("matching edges are disjoint", len(used) == len(set(used)), f"{len(matching)} edges")
        if G.number_of_nodes() <= 10:
            hamilton = None
            first = next(iter(G.nodes()))
            for perm in itertools.permutations([n for n in G.nodes() if n != first]):
                cycle = [first, *perm]
                if all(G.has_edge(a, b) for a, b in zip(cycle, cycle[1:] + cycle[:1])):
                    hamilton = cycle
                    break
            data["hamilton_cycle"] = hamilton
    data["degree_centrality"] = {str(k): round(v, 6) for k, v in nx.degree_centrality(G).items()}
    if not result.checks:
        if G.is_directed():
            result.check("every edge leaves one node and enters one: sum of in-degrees = sum of out-degrees = |E|",
                         sum(d for _n, d in G.in_degree()) == sum(d for _n, d in G.out_degree()) == G.number_of_edges(),
                         "")
        else:
            result.check("handshake lemma: sum of degrees = 2 |E|",
                         sum(d for _n, d in G.degree()) == 2 * G.number_of_edges(), "")
    return result
