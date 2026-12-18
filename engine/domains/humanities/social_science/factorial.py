"""
SPAD-like exploratory analysis computed with NumPy (the same definitions as FactoMineR, so the two cross-check):

  ca(table)                 correspondence analysis of a contingency table: eigenvalues, row / column coordinates,
                            contributions, squared cosines
  mca(columns, active)      multiple correspondence analysis = CA of the complete disjunctive table: eigenvalues (and
                            Benzécri's corrected rates), categories with coordinates, contributions, cos2 and test
                            values (v-test), supplementary categories projected; individuals' coordinates
  pca(columns, active)      principal component analysis (standardised by default, population variance as
                            FactoMineR): eigenvalues, variables' correlations with the axes, contributions, cos2
  ward(coordinates)         Ward hierarchical clustering of the factor scores (nearest-neighbour chain, exact), the
                            cut suggested as FactoMineR's HCPC does (smallest ratio of within-inertia W(k) / W(k-1))
  describe_classes(...)     catdes-style description of the classes: categories over- / under-represented with
                            Cla/Mod, Mod/Cla, Global, p-value and v-test; numeric variables' mean v-tests;
                            chi-square of each variable with the classes

The signs of the axes are arbitrary (they may be the opposite of another program's): read the oppositions, not the
signs. HCPC's k-means consolidation is NOT applied (the result says so).
"""

from __future__ import annotations

import math
from collections import Counter

import numpy as np

from engine.domains.humanities.social_science.stats import chi2_table, vtest

MISSING = "NA"
MAX_INDIVIDUALS_WARD = 5000          # Ward on more individuals needs the R path (HCPC pre-clusters with k-means)
WARD_BLOCK_ROWS = 256                # rows of the distance matrix computed together (memory: one n x n matrix)
DIGITS = 4


def _r(value: float) -> float:
    return round(float(value), DIGITS)


def _svd(S: np.ndarray, dims: int):
    U, s, Vt = np.linalg.svd(S, full_matrices=False)
    eig = s ** 2
    keep = int(np.sum(eig > 1e-12))
    dims = max(1, min(dims, keep))
    return U[:, :dims], s[:dims], Vt[:dims].T, eig[:keep]


def _eigen_table(eig: np.ndarray) -> list[dict]:
    total = float(eig.sum()) or 1.0
    cumulative = 0.0
    rows = []
    for index, value in enumerate(eig, start=1):
        share = 100.0 * float(value) / total
        cumulative += share
        rows.append({"dim": index, "eigenvalue": _r(value), "percent": _r(share), "cumulative": _r(cumulative)})
    return rows


def _ca_core(N: np.ndarray, dims: int) -> dict:
    total = N.sum()
    if total <= 0:
        raise ValueError("the table is empty")
    P = N / total
    r, c = P.sum(axis=1), P.sum(axis=0)
    if np.any(r <= 0) or np.any(c <= 0):
        raise ValueError("a row or a column has no count: remove it first")
    S = (P - np.outer(r, c)) / np.sqrt(np.outer(r, c))
    U, s, V, eig = _svd(S, dims)
    F = U * s / np.sqrt(r)[:, None]              # row principal coordinates
    G = V * s / np.sqrt(c)[:, None]              # column principal coordinates
    row_d2 = ((P / r[:, None] - c) ** 2 / c).sum(axis=1)
    col_d2 = ((P / c[None, :] - r[:, None]) ** 2 / r[:, None]).sum(axis=0)
    return {"eig": eig, "s": s, "r": r, "c": c, "F": F, "G": G,
            "row_contrib": 100 * r[:, None] * F ** 2 / s ** 2, "col_contrib": 100 * c[:, None] * G ** 2 / s ** 2,
            "row_cos2": F ** 2 / np.where(row_d2 > 0, row_d2, 1)[:, None],
            "col_cos2": G ** 2 / np.where(col_d2 > 0, col_d2, 1)[:, None]}


def _points(labels, coords, contrib, cos2, extra: dict | None = None) -> list[dict]:
    points = []
    for index, label in enumerate(labels):
        point = {"label": label, "coord": [_r(v) for v in coords[index]],
                 "contrib": [_r(v) for v in contrib[index]] if contrib is not None else None,
                 "cos2": [_r(v) for v in cos2[index]]}
        for key, values in (extra or {}).items():
            point[key] = values[index]
        points.append(point)
    return points


def ca(table: list[list[float]], row_labels: list[str], column_labels: list[str], dims: int = 5) -> dict:
    N = np.asarray(table, dtype=float)
    if N.ndim != 2 or N.shape != (len(row_labels), len(column_labels)) or min(N.shape) < 2:
        raise ValueError("give a table of at least 2 x 2 counts with one label per row and per column")
    if np.any(N < 0):
        raise ValueError("counts cannot be negative")
    core = _ca_core(N, dims)
    independence = chi2_table(N.tolist())
    return {"method": "CA", "total": _r(N.sum()), "chi2": _r(independence["chi2"]), "df": independence["df"],
            "p_value": independence["p_value"], "total_inertia": _r(core["eig"].sum()),
            "eigenvalues": _eigen_table(core["eig"]),
            "rows": _points(row_labels, core["F"], core["row_contrib"], core["row_cos2"]),
            "columns": _points(column_labels, core["G"], core["col_contrib"], core["col_cos2"])}


# --------------------------------------------------------------------------- #
# MCA
# --------------------------------------------------------------------------- #

def _category(value, missing: str) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)) or str(value).strip() == "":
        return MISSING if missing == "category" else None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _disjunctive(columns: dict[str, list], names: list[str], rows: list[int], missing: str):
    labels, blocks = [], []
    for name in names:
        values = [_category(columns[name][i], missing) for i in rows]
        levels = sorted({v for v in values if v is not None}, key=lambda v: (v == MISSING, v))
        block = np.array([[1.0 if value == level else 0.0 for level in levels] for value in values])
        blocks.append(block)
        labels += [f"{name}={level}" for level in levels]
    return np.hstack(blocks), labels


def _rows_kept(columns: dict[str, list], names: list[str], missing: str) -> list[int]:
    length = len(next(iter(columns.values())))
    if missing == "category":
        return list(range(length))
    return [i for i in range(length) if all(_category(columns[name][i], missing) is not None for name in names)]


def mca(columns: dict[str, list], active: list[str], supplementary: list[str] | None = None, *, dims: int = 5,
        missing: str = "category") -> dict:
    """
    MCA of the `active` categorical variables (missing values = an "NA" category, or missing="drop" drops the
    individual); `supplementary` categorical variables are projected (barycentres of their individuals).
    """
    supplementary = [name for name in supplementary or [] if name not in active]
    unknown = [name for name in active + supplementary if name not in columns]
    if unknown:
        raise ValueError(f"unknown variables: {', '.join(unknown)}; available: {', '.join(columns)}")
    if len(active) < 2:
        raise ValueError("an MCA needs at least 2 active variables")
    rows = _rows_kept(columns, active, missing)
    n, Q = len(rows), len(active)
    if n < 3:
        raise ValueError("too few individuals")
    Z, labels = _disjunctive(columns, active, rows, missing)
    counts = Z.sum(axis=0)
    rare = [label for label, count in zip(labels, counts) if count / n < 0.05]
    core = _ca_core(Z, dims)
    nontrivial = core["eig"][: max(1, Z.shape[1] - Q)]
    s, F, G = core["s"], core["F"], core["G"]
    vt = G * np.sqrt(counts * (n - 1) / np.where(n - counts > 0, n - counts, 1))[:, None]
    benzecri = [((Q / (Q - 1)) * (value - 1 / Q)) ** 2 for value in nontrivial if value > 1 / Q]
    btotal = sum(benzecri) or 1.0
    result = {
        "method": "MCA", "individuals": n, "active_variables": active, "dims": len(s),
        "eigenvalues": _eigen_table(nontrivial),
        "benzecri_corrected_percent": [_r(100 * value / btotal) for value in benzecri],
        "categories": _points(labels, G, core["col_contrib"], core["col_cos2"],
                              {"count": [int(v) for v in counts], "v_test": [[_r(x) for x in row] for row in vt]}),
        "rare_categories": rare,
        "missing": "NA is a category" if missing == "category" else f"{len(_rows_kept(columns, active, 'category')) - n}"
                   " individuals with a missing value dropped",
        "note": "the signs of the axes are arbitrary; v-test |v| >= 2 ~ p <= 0.05"}
    if supplementary:
        Zs, slabels = _disjunctive(columns, supplementary, rows, missing="category")
        scount = Zs.sum(axis=0)
        coords = (Zs.T @ F) / np.where(scount > 0, scount, 1)[:, None] / s
        svt = coords * np.sqrt(scount * (n - 1) / np.where(n - scount > 0, n - scount, 1))[:, None]
        result["supplementary_categories"] = [
            {"label": label, "count": int(scount[i]), "coord": [_r(v) for v in coords[i]],
             "v_test": [_r(v) for v in svt[i]]} for i, label in enumerate(slabels)]
    result["_individual_coords"] = F
    result["_rows"] = rows
    return result


# --------------------------------------------------------------------------- #
# PCA
# --------------------------------------------------------------------------- #

def _number(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(str(value).replace(",", ".")) if isinstance(value, str) else float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) else number


def pca(columns: dict[str, list], active: list[str], supplementary: list[str] | None = None, *, dims: int = 5,
        scale: bool = True) -> dict:
    """PCA on the individuals with no missing value in the active variables (they are counted in the result)."""
    supplementary = [name for name in supplementary or [] if name not in active]
    unknown = [name for name in active + supplementary if name not in columns]
    if unknown:
        raise ValueError(f"unknown variables: {', '.join(unknown)}")
    if len(active) < 2:
        raise ValueError("a PCA needs at least 2 active variables")
    length = len(columns[active[0]])
    values = [[_number(columns[name][i]) for name in active] for i in range(length)]
    rows = [i for i, row in enumerate(values) if all(v is not None for v in row)]
    if len(rows) < 3:
        raise ValueError("too few individuals with numeric values in every active variable")
    X = np.array([values[i] for i in rows], dtype=float)
    mean, sd = X.mean(axis=0), X.std(axis=0)
    if scale and np.any(sd == 0):
        raise ValueError("constant variable: " + ", ".join(n for n, v in zip(active, sd) if v == 0))
    Zc = (X - mean) / (sd if scale else 1.0)
    n = len(rows)
    U, s, Vt = np.linalg.svd(Zc / math.sqrt(n), full_matrices=False)
    eig = s ** 2
    keep = max(1, min(dims, int(np.sum(eig > 1e-12))))
    loadings = Vt[:keep].T * s[:keep]                     # = correlations with the axes when scaled
    ind = Zc @ Vt[:keep].T
    contrib = 100 * Vt[:keep].T ** 2
    variance = (Zc ** 2).mean(axis=0)                     # 1 for every variable when scaled
    cos2 = loadings ** 2 / np.where(variance > 0, variance, 1)[:, None]
    result = {"method": "PCA", "individuals": n, "dropped_missing": length - n, "scaled": scale,
              "eigenvalues": _eigen_table(eig[eig > 1e-12]),
              "variables": [{"label": name, "coord": [_r(v) for v in loadings[j]],
                             "contrib": [_r(v) for v in contrib[j]], "cos2": [_r(v) for v in cos2[j]],
                             "mean": _r(mean[j]), "sd": _r(sd[j])} for j, name in enumerate(active)],
              "note": "the signs of the axes are arbitrary; Kaiser: eigenvalues > 1 on standardised data"}
    supp = []
    for name in supplementary:
        column = [_number(columns[name][i]) for i in rows]
        pairs = [(v, ind[k]) for k, v in enumerate(column) if v is not None]
        if len(pairs) < 3:
            continue
        x = np.array([p[0] for p in pairs])
        scores = np.array([p[1] for p in pairs])
        correlations = [float(np.corrcoef(x, scores[:, d])[0, 1]) if x.std() > 0 else 0.0 for d in range(keep)]
        supp.append({"label": name, "coord": [_r(v) for v in correlations]})
    if supp:
        result["supplementary_variables"] = supp
    result["_individual_coords"] = ind
    result["_rows"] = rows
    return result


# --------------------------------------------------------------------------- #
# Ward clustering of the factor scores
# --------------------------------------------------------------------------- #

def ward(coords: np.ndarray, weights: np.ndarray | None = None) -> list[tuple[int, int, float, int]]:
    """
    Ward merges (a, b, inertia increase, id of the new cluster), sorted by increase: individuals are 0..n-1, the
    clusters created get n, n+1... in the order they were formed. Nearest-neighbour chain on the Lance-Williams update
    of the Ward distance (exact; Ward is reducible, so the sorted merges form a valid tree).
    """
    X = np.asarray(coords, dtype=float)
    n = X.shape[0]
    if n < 2:
        raise ValueError("at least 2 individuals")
    if n > MAX_INDIVIDUALS_WARD:
        raise ValueError(f"more than {MAX_INDIVIDUALS_WARD} individuals: use engine='r' (FactoMineR HCPC)")
    w = np.ones(n) / n if weights is None else np.asarray(weights, dtype=float)
    D = np.empty((n, n))
    for start in range(0, n, WARD_BLOCK_ROWS):
        # one block of rows at a time: the n x n x d differences of all pairs at once took ~1 GB at n = 5000
        stop = min(n, start + WARD_BLOCK_ROWS)
        sq = ((X[start:stop, None, :] - X[None, :, :]) ** 2).sum(axis=2)
        wb = w[start:stop, None]
        D[start:stop] = (wb * w[None, :] / (wb + w[None, :])) * sq
    np.fill_diagonal(D, np.inf)
    active = np.ones(n, dtype=bool)
    size = w.copy()
    ident = list(range(n))                      # current cluster id held by each slot
    merges: list[tuple[int, int, float, int]] = []
    chain: list[int] = []
    while active.sum() > 1:
        if not chain:
            chain.append(int(np.flatnonzero(active)[0]))
        top = chain[-1]
        row = np.where(active, D[top], np.inf)
        row[top] = np.inf
        nearest = int(np.argmin(row))
        if len(chain) > 1 and row[chain[-2]] <= row[nearest]:
            nearest = chain[-2]
        if len(chain) < 2 or nearest != chain[-2]:
            chain.append(nearest)
            continue
        chain.pop()
        chain.pop()
        a, b = top, nearest
        height = float(D[a, b])
        merges.append((ident[a], ident[b], height, n + len(merges)))
        wa, wb = size[a], size[b]
        others = active.copy()
        others[[a, b]] = False
        k = np.flatnonzero(others)
        wk = size[k]
        new = ((wa + wk) * D[a, k] + (wb + wk) * D[b, k] - wk * height) / (wa + wb + wk)
        D[a, k] = new
        D[k, a] = new
        active[b] = False
        D[b, :] = np.inf
        D[:, b] = np.inf
        size[a] = wa + wb
        ident[a] = merges[-1][3]
    return sorted(merges, key=lambda item: (item[2], item[3]))


def cut(merges: list[tuple[int, int, float, int]], n: int, k: int) -> list[int]:
    """Class (1..k) of each individual when the tree is cut into k classes (numbered by their first individual)."""
    if not 1 <= k <= n:
        raise ValueError(f"k must be between 1 and {n}")
    parent = list(range(2 * n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b, _height, new in merges[: n - k]:
        parent[find(a)] = new
        parent[find(b)] = new
    roots: dict[int, int] = {}
    return [roots.setdefault(find(i), len(roots) + 1) for i in range(n)]


def suggested_k(merges: list[tuple[int, int, float, int]], min_k: int = 3, max_k: int = 10) -> int:
    """HCPC's rule: k minimising W(k) / W(k-1), W(k) = within-class inertia with k classes."""
    heights = [item[2] for item in merges]           # ascending
    n = len(heights) + 1
    max_k = min(max_k, n - 1)
    min_k = max(2, min(min_k, max_k))
    if max_k < 2:
        return 1

    def within(k: int) -> float:
        return float(sum(heights[: n - k]))

    best, best_ratio = min_k, math.inf
    for k in range(min_k, max_k + 1):
        previous = within(k - 1)
        ratio = within(k) / previous if previous > 0 else math.inf
        if ratio < best_ratio:
            best, best_ratio = k, ratio
    return best


# --------------------------------------------------------------------------- #
# Description of the classes (catdes)
# --------------------------------------------------------------------------- #

def describe_classes(classes: list, columns: dict[str, list], categorical: list[str], numeric: list[str] | None = None,
                     *, threshold: float = 2.0, top: int = 15) -> dict:
    """
    For each class: the categories significantly over- / under-represented (|v-test| >= threshold) with
    Cla/Mod (% of the category's individuals in the class), Mod/Cla (% of the class with the category), Global (% of
    everybody with it), p-value and v-test (hypergeometric, as FactoMineR's catdes); the numeric variables whose mean
    in the class differs (v-test of the mean). Also the chi-square of every categorical variable with the classes.
    """
    n = len(classes)
    unknown = [name for name in list(categorical) + list(numeric or []) if name not in columns]
    if unknown:
        raise ValueError(f"unknown variables: {', '.join(unknown)}")
    if any(len(columns[name]) != n for name in list(categorical) + list(numeric or [])):
        raise ValueError("every variable needs one value per individual of the classification")
    labels = [str(c) for c in classes]
    class_sizes = Counter(labels)
    links = []
    for name in categorical:
        values = [_category(v, "category") for v in columns[name]]
        levels = sorted(set(values))
        table = [[sum(1 for lab, val in zip(labels, values) if lab == c and val == lev) for lev in levels]
                 for c in sorted(class_sizes)]
        test = chi2_table(table)
        links.append({"variable": name, "chi2": _r(test["chi2"]), "df": test["df"], "p_value": test["p_value"],
                      "cramers_v": _r(test["cramers_v"])})
    links.sort(key=lambda row: row["p_value"])
    result = {"individuals": n, "classes": {}, "links": links, "threshold": threshold}
    for c in sorted(class_sizes, key=lambda x: (len(x), x)):
        nk = class_sizes[c]
        rows = []
        for name in categorical:
            values = [_category(v, "category") for v in columns[name]]
            for level, nj in Counter(values).items():
                nkj = sum(1 for lab, val in zip(labels, values) if lab == c and val == level)
                v, p = vtest(nkj, n, nj, nk)
                if abs(v) >= threshold:
                    rows.append({"category": f"{name}={level}", "cla_mod": _r(100 * nkj / nj),
                                 "mod_cla": _r(100 * nkj / nk), "global": _r(100 * nj / n), "p_value": p,
                                 "v_test": _r(v)})
        rows.sort(key=lambda row: row["v_test"], reverse=True)
        quanti = []
        for name in numeric or []:
            pairs = [(lab, _number(v)) for lab, v in zip(labels, columns[name])]
            pairs = [(lab, v) for lab, v in pairs if v is not None]
            m = len(pairs)
            inside = [v for lab, v in pairs if lab == c]
            mk = len(inside)
            if m < 3 or mk == 0 or mk == m:
                continue
            values = np.array([v for _lab, v in pairs])
            sd = float(values.std())
            if sd == 0:
                continue
            mean_k, mean = float(np.mean(inside)), float(values.mean())
            v = (mean_k - mean) / math.sqrt(sd ** 2 / mk * (m - mk) / (m - 1))
            if abs(v) >= threshold:
                p = 2 * (1 - _normal_cdf(abs(v)))
                quanti.append({"variable": name, "mean_in_class": _r(mean_k), "overall_mean": _r(mean),
                               "sd_in_class": _r(np.std(inside)), "overall_sd": _r(sd), "p_value": p,
                               "v_test": _r(v)})
        quanti.sort(key=lambda row: row["v_test"], reverse=True)
        result["classes"][c] = {"size": nk, "percent": _r(100 * nk / n),
                                "over": [row for row in rows if row["v_test"] > 0][:top],
                                "under": [row for row in rows if row["v_test"] < 0][-top:],
                                "numeric": quanti}
    return result


def _normal_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def classify(analysis: dict, k: int | None = None, *, dims: int | None = None, min_k: int = 3,
             max_k: int = 10) -> dict:
    """Ward clustering on the individuals' coordinates of an mca() / pca() result: classes + the tree's heights."""
    coords = analysis["_individual_coords"]
    if dims:
        coords = coords[:, :dims]
    n = coords.shape[0]
    merges = ward(coords)
    chosen = int(k) if k else suggested_k(merges, min_k, max_k)
    labels = cut(merges, n, chosen)
    heights = [item[2] for item in merges][::-1][:15]
    return {"k": chosen, "suggested": not k, "labels": labels, "sizes": dict(sorted(Counter(labels).items())),
            "top_heights": [_r(h) for h in heights], "dims_used": int(coords.shape[1]),
            "note": "Ward on the factor scores (HCPC without the k-means consolidation)"}


def public(result: dict) -> dict:
    """The result without its private arrays (what the tool reports)."""
    return {key: value for key, value in result.items() if not key.startswith("_")}
