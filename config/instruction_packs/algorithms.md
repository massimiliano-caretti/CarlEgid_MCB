---
name: algorithms
description: Choosing data structures and complexity; checking an optimized version against a naive oracle
coding: true
triggers: algorithm|algoritm|алгоритм|算法|アルゴリズム|complexit|complessit|komplexität|complejidad|complexidade|сложност|复杂度|計算量|\bbig[- ]?o\b|\bo\(n|too slow|faster|optimi[sz]e|time limit|troppo lent|più veloce|ottimizz|trop lent|plus rapide|zu langsam|schneller|demasiado lent|más rápido|muito lent|mais rápido|медленн|быстрее|太慢|更快|遅すぎ|高速化|shortest path|percorso minimo|dijkstra|\bbfs\b|\bdfs\b|dynamic programming|programmazione dinamica|memoi[sz]|knapsack|top[- ]?k\b|sliding window|binary search|ricerca binaria
---
Procedure for algorithmic code:
1. Size first: estimate n (input sizes in the request, tests, data files). n <= 1e3: O(n^2) is fine; n ~ 1e5-1e6
   needs O(n log n) or O(n); keep the simplest code that fits.
2. Pick the structure for the operation that repeats:
   - membership / counting / lookup by key: set, dict, collections.Counter (never `x in list` inside a loop);
   - "closest / pair with sum / merge ranges": sort once, then two pointers or bisect (binary search);
   - top-k, running minimum, scheduling: heapq (heappush/heappop, nlargest); FIFO: collections.deque;
   - range sums: prefix sums; "longest/shortest window with property": sliding window with two indices;
   - graphs: BFS (deque) for unweighted shortest paths, DFS for reachability/components (iterative for deep
     graphs), Dijkstra (heapq) for non-negative weights, topological sort for dependencies;
   - overlapping subproblems: dynamic programming, top-down with functools.lru_cache or a bottom-up table.
3. Avoid hidden quadratic costs: string building in a loop (use "".join(parts) / array.join), list.pop(0) / insert(0)
   (use deque), repeated sorting inside a loop, slicing copies in recursion, nested scans over the same list.
4. Naive oracle (always for non-trivial optimizations): first write a brute-force version that is obviously correct,
   then the optimized one, and compare them on many random small inputs (fixed seed, include empty and duplicates)
   until they agree; keep the comparison as a test. Use probe_function to measure how the running time grows with n.
5. Say the final complexity (time and memory) in one line of the answer.
