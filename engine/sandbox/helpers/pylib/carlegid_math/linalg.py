"""
Linear algebra: determinant, rank, inverse, linear systems, Gaussian elimination step by step (row operations shown),
kernel / image, change of basis, eigenvalues / eigenvectors, diagonalisation, Jordan form, SVD, LU / QR / Cholesky,
quadratic forms, Gram-Schmidt; large sparse systems from Matrix Market files with an ill-conditioning warning.

Exact work is SymPy (rational arithmetic); the second way is NumPy / SciPy floating point (LAPACK) or a
reconstruction (P D P^-1 = A, Q R = A, L L^T = A, A A^-1 = I, A v = lambda v). The condition number is always
reported for numeric results: cond > 1e8 means digits are lost (about log10(cond) of them).
"""

from __future__ import annotations

import math

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, close, expr, latex, matrix, roots_match, sympy

ILL_CONDITIONED = 1e8


def _numeric(A):
    import numpy as np

    if A.free_symbols:
        return None
    return np.array(A.evalf(30).tolist(), dtype=complex if any(not x.is_real for x in A) else float)


def _condition(result: Result, M) -> None:
    import numpy as np

    if M is None or M.shape[0] != M.shape[1]:
        return
    cond = float(np.linalg.cond(M))
    result.value["condition_number"] = cond if math.isfinite(cond) else "infinite (singular)"
    if not math.isfinite(cond) or cond > ILL_CONDITIONED:
        result.notes.append(f"ILL-CONDITIONED matrix (cond = {cond:.2e}): numeric results lose about "
                            f"{int(math.log10(cond)) if math.isfinite(cond) else 16} digits; trust the exact ones")


def _A(args: dict, key: str = "matrix"):
    return matrix(args.get(key))


@operation("linalg", "determinant, rank, trace, inverse, transpose of a matrix: exact (SymPy) and floating point "
                     "(NumPy / LAPACK), with the condition number")
def matrix_properties(args: dict, ctx) -> Result:
    """matrix (list of rows; entries may be formulas)"""
    import numpy as np

    sp = sympy()
    A = _A(args)
    data: dict = {"shape": list(A.shape), "rank": A.rank()}
    result = Result(value=data, method="SymPy exact arithmetic")
    M = _numeric(A)
    if A.is_square:
        det = sp.simplify(A.det())
        data["determinant"] = det
        data["trace"] = A.trace()
        data["invertible"] = det != 0
        if det != 0:
            inverse = sp.simplify(A.inv())
            data["inverse"] = inverse
            check = sp.simplify(A * inverse - sp.eye(A.rows))
            result.check("A * A^-1 = I", check.is_zero_matrix, "reconstruction")
        result.latex = f"\\det {latex(A)} = {latex(det)}"
    if M is not None:
        if A.is_square:
            result.check("determinant by LU (NumPy / LAPACK)", close(sp.N(data["determinant"]), np.linalg.det(M), 8),
                         f"{np.linalg.det(M):.12g}")
        numeric_rank = int(np.linalg.matrix_rank(M))
        result.check("rank by SVD (NumPy)", numeric_rank == data["rank"], f"numeric rank {numeric_rank}")
        _condition(result, M)
    else:
        result.assumptions.append("symbolic entries: generic values of the parameters (rank may drop for special ones)")
    return result


@operation("linalg", "Gaussian elimination step by step (row operations, echelon and reduced echelon form, pivots), "
                     "for a matrix or an augmented system")
def gaussian_elimination(args: dict, ctx) -> Result:
    """matrix, rhs (optional column: solves A x = rhs and classifies the system), reduced (default true)"""
    sp = sympy()
    A = _A(args)
    augmented = A
    if args.get("rhs") is not None:
        b = matrix(args["rhs"])
        if b.rows != A.rows:
            raise MathLabError("rhs needs one entry per row")
        augmented = A.row_join(b)
    M = augmented.copy()
    rows, cols = M.shape
    limit = cols - (1 if args.get("rhs") is not None else 0)
    result = Result(method="Gauss-Jordan elimination with exact fractions (SymPy)")
    result.step("starting matrix", latex(M))
    pivot_row, pivots = 0, []
    reduced = args.get("reduced", True)
    for col in range(cols):                    # the augmented column too: a pivot there = inconsistent system
        found = next((r for r in range(pivot_row, rows) if sp.simplify(M[r, col]) != 0), None)
        if found is None:
            continue
        if found != pivot_row:
            M.row_swap(found, pivot_row)
            result.step(f"R{pivot_row + 1} <-> R{found + 1}", latex(M))
        pivot = M[pivot_row, col]
        if reduced and pivot != 1:
            M[pivot_row, :] = M[pivot_row, :] / pivot
            result.step(f"R{pivot_row + 1} -> R{pivot_row + 1} / ({sp.sstr(pivot)})", latex(M))
            pivot = 1
        for r in range(rows):
            if r == pivot_row or (not reduced and r < pivot_row):
                continue
            factor = sp.simplify(M[r, col] / pivot)
            if factor != 0:
                M[r, :] = (M[r, :] - factor * M[pivot_row, :]).applyfunc(sp.simplify)
                result.step(f"R{r + 1} -> R{r + 1} - ({sp.sstr(factor)}) R{pivot_row + 1}", latex(M))
        pivots.append(col)
        pivot_row += 1
        if pivot_row == rows:
            break
    data = {"result_matrix": M, "pivot_columns": [p + 1 for p in pivots if p < limit],
            "rank": len([p for p in pivots if p < limit])}
    result.value = data
    rref, sympy_pivots = augmented.rref()
    if reduced:
        result.check("SymPy rref gives the same reduced matrix", (rref - M).applyfunc(sp.simplify).is_zero_matrix,
                     f"pivots {list(p + 1 for p in sympy_pivots)}")
    else:
        result.check("rank by SymPy", augmented.rank() == len(pivots), "same number of pivots")
    if args.get("rhs") is not None:
        rank_a, rank_ab = A.rank(), augmented.rank()
        n = A.cols
        if rank_a < rank_ab:
            data["system"] = "inconsistent (Rouche-Capelli: rank A < rank [A|b]): no solution"
        elif rank_a == n:
            data["system"] = "one solution"
            x = A.solve(matrix(args["rhs"])) if A.is_square else A.gauss_jordan_solve(matrix(args["rhs"]))[0]
            data["solution"] = x
            residual = (A * x - matrix(args["rhs"])).applyfunc(sp.simplify)
            result.check("A x = b substituted back", residual.is_zero_matrix, "exact residual 0")
        else:
            x, params = A.gauss_jordan_solve(matrix(args["rhs"]))
            data["system"] = f"infinitely many solutions ({n - rank_a} free parameters)"
            data["solution"] = x
            data["parameters"] = list(params)
            residual = (A * x - matrix(args["rhs"])).applyfunc(sp.simplify)
            result.check("A x = b for every value of the parameters", residual.is_zero_matrix, "exact residual 0")
    return result


@operation("linalg", "kernel (null space), image (column space), row space and their dimensions; rank-nullity "
                     "checked, kernel vectors multiplied back")
def subspaces(args: dict, ctx) -> Result:
    """matrix"""
    sp = sympy()
    A = _A(args)
    kernel = A.nullspace()
    image = A.columnspace()
    row = A.rowspace()
    data = {"kernel_basis": [list(v) for v in kernel], "image_basis": [list(v) for v in image],
            "row_space_basis": [list(r) for r in row], "dim_kernel": len(kernel), "dim_image": len(image)}
    result = Result(value=data, method="SymPy (rref)")
    result.check("rank-nullity: dim ker + dim im = number of columns", len(kernel) + len(image) == A.cols,
                 f"{len(kernel)} + {len(image)} = {A.cols}")
    result.check("A v = 0 for every kernel vector", all((A * v).applyfunc(sp.simplify).is_zero_matrix for v in kernel),
                 f"{len(kernel)} vectors")
    return result


@operation("linalg", "eigenvalues (with algebraic / geometric multiplicity), eigenvectors, characteristic polynomial; "
                     "checked by A v = lambda v and NumPy's LAPACK eigenvalues")
def eigen(args: dict, ctx) -> Result:
    """matrix"""
    import numpy as np

    sp = sympy()
    A = _A(args)
    if not A.is_square:
        raise MathLabError("eigenvalues need a square matrix")
    lam = sp.Symbol("lamda")
    poly = A.charpoly(lam).as_expr()
    triples = A.eigenvects()
    data = {"characteristic_polynomial": sp.factor(poly), "eigen": [
        {"value": v, "algebraic_multiplicity": m, "geometric_multiplicity": len(vs), "vectors": [list(x) for x in vs]}
        for v, m, vs in triples]}
    result = Result(value=data, method="SymPy (characteristic polynomial, null spaces)",
                    latex=f"p(\\lambda) = {latex(sp.factor(poly))}")
    ok = all(((A - v * sp.eye(A.rows)) * x).applyfunc(sp.simplify).is_zero_matrix for v, _m, vs in triples for x in vs)
    result.check("A v = lambda v for every eigenvector", ok, "exact")
    M = _numeric(A)
    if M is not None:
        numeric = sorted((complex(z) for z in np.linalg.eigvals(M)), key=lambda z: (z.real, z.imag))
        agree = roots_match([(complex(sp.N(v)), m) for v, m, _ in triples], numeric)
        result.check("NumPy eigenvalues (LAPACK)", agree, ", ".join(f"{z.real:.8g}{z.imag:+.8g}i" for z in numeric))
        _condition(result, M)
    return result


@operation("linalg", "diagonalisation A = P D P^-1 (or the reason it is impossible) and the Jordan form "
                     "A = P J P^-1, checked by multiplying back")
def diagonalize(args: dict, ctx) -> Result:
    """matrix, jordan (true: Jordan form even when diagonalisable)"""
    sp = sympy()
    A = _A(args)
    if not A.is_square:
        raise MathLabError("a square matrix please")
    data: dict = {"diagonalizable": A.is_diagonalizable()}
    result = Result(value=data, method="SymPy")
    if data["diagonalizable"] and not args.get("jordan"):
        P, D = A.diagonalize()
        data.update({"P": P, "D": D})
        result.latex = f"A = {latex(P)}{latex(D)}{latex(P)}^{{-1}}"
        result.check("P D P^-1 = A", (P * D * P.inv() - A).applyfunc(sp.simplify).is_zero_matrix, "multiplied back")
    else:
        P, J = A.jordan_form()
        data.update({"P": P, "J": J})
        result.latex = f"A = P {latex(J)} P^{{-1}}"
        result.check("P J P^-1 = A", (P * J * P.inv() - A).applyfunc(sp.simplify).is_zero_matrix, "multiplied back")
        if not data["diagonalizable"]:
            result.notes.append("not diagonalisable: some eigenvalue has geometric multiplicity < algebraic")
    return result


@operation("linalg", "factorisations: LU (with pivoting), QR, Cholesky, SVD; each reconstructed, exact factors "
                     "compared with SciPy / NumPy")
def factorize(args: dict, ctx) -> Result:
    """matrix, kind ('lu' | 'qr' | 'cholesky' | 'svd')"""
    import numpy as np
    import scipy.linalg as sl

    sp = sympy()
    A = _A(args)
    kind = str(args.get("kind") or "lu").lower()
    M = _numeric(A)
    result = Result(value={})
    if kind == "lu":
        L, U, perm = A.LUdecomposition()
        P = sp.eye(A.rows).permute_rows(perm) if perm else sp.eye(A.rows)
        result.value = {"L": L, "U": U, "row_swaps": perm}
        result.method = "SymPy LU (exact, row swaps when a pivot is 0)"
        result.check("P^-1 L U = A", (P.inv() * L * U - A).applyfunc(sp.simplify).is_zero_matrix if perm else
                     (L * U - A).applyfunc(sp.simplify).is_zero_matrix, "multiplied back")
        if M is not None:
            p_, l_, u_ = sl.lu(M)
            result.check("SciPy LU (partial pivoting) reconstructs A", np.allclose(p_ @ l_ @ u_, M), "LAPACK getrf")
    elif kind == "qr":
        Q, R = A.QRdecomposition()
        result.value = {"Q": Q, "R": R}
        result.method = "SymPy QR (Gram-Schmidt, exact)"
        result.check("Q R = A", (Q * R - A).applyfunc(sp.simplify).is_zero_matrix, "multiplied back")
        result.check("Q^T Q = I", (Q.T * Q - sp.eye(Q.cols)).applyfunc(sp.simplify).is_zero_matrix, "orthonormal")
        if M is not None:
            q_, r_ = np.linalg.qr(M)
            result.check("NumPy QR: |R| diagonal equal", np.allclose(np.abs(np.diag(r_)),
                                                                     np.abs(np.array(R.evalf().tolist(), dtype=float)
                                                                            .diagonal())), "Householder")
    elif kind == "cholesky":
        if not A.is_symmetric():
            raise MathLabError("Cholesky needs a symmetric (positive definite) matrix")
        if A.is_positive_definite is False:     # SymPy would return a complex L for [[1, 2], [2, 1]]
            raise MathLabError("not positive definite: Cholesky needs every eigenvalue > 0 (try LU or LDL^T)")
        try:
            L = A.cholesky(hermitian=False)
        except ValueError as exc:
            raise MathLabError(f"not positive definite: {exc}") from None
        result.value = {"L": L}
        result.method = "SymPy Cholesky (exact)"
        result.check("L L^T = A", (L * L.T - A).applyfunc(sp.simplify).is_zero_matrix, "multiplied back")
        if M is not None:
            try:
                numeric = np.linalg.cholesky(M)
                result.check("NumPy Cholesky", np.allclose(numeric, np.array(L.evalf().tolist(), dtype=float)),
                             "LAPACK potrf")
            except np.linalg.LinAlgError as exc:
                result.check("NumPy Cholesky", False, str(exc))
    elif kind == "svd":
        if M is None:
            raise MathLabError("SVD of symbolic matrices: give numbers")
        U, s, Vt = np.linalg.svd(M)
        result.value = {"U": U, "singular_values": s, "Vt": Vt}
        result.method = "NumPy SVD (LAPACK gesdd)"
        S = np.zeros(M.shape)
        S[:len(s), :len(s)] = np.diag(s)
        result.check("U S V^T = A", bool(np.allclose(U @ S @ Vt, M)), "reconstructed")
        # A^H A (conjugate transpose): A^T A is wrong for complex entries; its eigenvalues are real and >= 0
        gram = [complex(sp.N(v, 30)).real for v, m in (A.H * A).eigenvals().items() for _ in range(m)]
        exact = sorted((math.sqrt(max(v, 0.0)) for v in gram), reverse=True)[:len(s)]
        result.check("singular values = sqrt(eigenvalues of A^T A) (SymPy)",
                     bool(np.allclose(sorted(s, reverse=True), exact, atol=1e-8)), f"{exact}")
        _condition(result, M)
    else:
        raise MathLabError("kind: lu, qr, cholesky or svd")
    return result


@operation("linalg", "quadratic form x^T A x: classification (definite / semidefinite / indefinite) by eigenvalue "
                     "signs and by Sylvester's leading minors, canonical form")
def quadratic_form(args: dict, ctx) -> Result:
    """matrix (symmetric) or expression (quadratic polynomial) + variables"""
    sp = sympy()
    if args.get("expression"):
        q = expr(args["expression"])
        variables = [sp.Symbol(v) for v in (args.get("variables") or sorted(s.name for s in q.free_symbols))]
        A = sp.hessian(q, variables) / 2
    else:
        A = _A(args)
        variables = sp.symbols(f"x1:{A.rows + 1}")
    if not A.is_symmetric():
        A = (A + A.T) / 2
    eigenvalues = [v for v, m in A.eigenvals().items() for _ in range(m)]
    signs = [sp.sign(sp.N(v)) for v in eigenvalues]
    pos, neg = signs.count(1), signs.count(-1)
    n = A.rows
    if pos == n:
        kind = "positive definite"
    elif neg == n:
        kind = "negative definite"
    elif neg == 0:
        kind = "positive semidefinite"
    elif pos == 0:
        kind = "negative semidefinite"
    else:
        kind = "indefinite"
    x = sp.Matrix(variables)
    data = {"matrix": A, "classification": kind, "eigenvalues": eigenvalues, "signature": [pos, neg, n - pos - neg],
            "canonical_form": sum(v * sp.Symbol(f"y{i + 1}") ** 2 for i, v in enumerate(eigenvalues))}
    data["form"] = sp.expand((x.T * A * x)[0])
    result = Result(value=data, method="eigenvalue signs (spectral theorem)")
    minors = [A[:k, :k].det() for k in range(1, n + 1)]
    data["leading_minors"] = minors
    if all(sp.N(m) > 0 for m in minors):
        sylvester = "positive definite"
    elif all(sp.N(m) * (-1) ** k > 0 for k, m in enumerate(minors, 1)):
        sylvester = "negative definite"
    elif sp.N(minors[-1]) != 0:
        sylvester = "indefinite"               # nonsingular and neither sign pattern
    elif n <= 8:                                # singular: every principal minor (not only the leading ones)
        from itertools import combinations

        principal = [A.extract(list(c), list(c)).det() for k in range(1, n + 1) for c in combinations(range(n), k)]
        if all(sp.N(m) >= 0 for m in principal):
            sylvester = "positive semidefinite"
        elif all(sp.N(m) * (-1) ** len(c) >= 0 for m, c in zip(
                principal, [c for k in range(1, n + 1) for c in combinations(range(n), k)])):
            sylvester = "negative semidefinite"
        else:
            sylvester = "indefinite"
    else:
        sylvester = None
    result.check("Sylvester's criterion (principal minors)", sylvester == kind if sylvester else None,
                 f"leading minors {[sp.sstr(m) for m in minors]} -> {sylvester or 'undecided'}")
    return result


@operation("linalg", "Gram-Schmidt orthogonalisation / orthonormalisation of vectors, checked by inner products")
def gram_schmidt(args: dict, ctx) -> Result:
    """vectors (list of vectors), normalize (default true)"""
    sp = sympy()
    vectors = [sp.Matrix([expr(c) for c in v]) for v in (args.get("vectors") or [])]
    if not vectors:
        raise MathLabError("give vectors")
    normalize = args.get("normalize", True)
    basis = sp.GramSchmidt(vectors, normalize)
    result = Result(value=[list(v) for v in basis], method="SymPy GramSchmidt")
    ok = all(sp.simplify(basis[i].dot(basis[j])) == 0 for i in range(len(basis)) for j in range(i))
    result.check("pairwise inner products = 0", ok, f"{len(basis)} vectors")
    if normalize:
        result.check("unit lengths", all(sp.simplify(v.norm() - 1) == 0 for v in basis), "|v| = 1")
    span = sp.Matrix.hstack(*vectors).rank() == sp.Matrix.hstack(*vectors, *basis).rank()
    result.check("same span as the input", span, "rank unchanged when joined")
    return result


@operation("linalg", "change of basis: coordinates of a vector in a new basis and the change-of-basis matrix, "
                     "checked by recombining")
def change_of_basis(args: dict, ctx) -> Result:
    """basis (list of vectors, the new basis in old coordinates), vector (optional), matrix (optional: a linear map
    in the old basis, rewritten as P^-1 A P)"""
    sp = sympy()
    basis = [sp.Matrix([expr(c) for c in v]) for v in (args.get("basis") or [])]
    P = sp.Matrix.hstack(*basis)
    if not P.is_square or P.det() == 0:
        raise MathLabError("the new basis must be n independent vectors of length n")
    data = {"P (new basis as columns)": P, "P_inverse": P.inv()}
    result = Result(value=data, method="SymPy")
    if args.get("vector") is not None:
        v = sp.Matrix([expr(c) for c in args["vector"]])
        coordinates = P.inv() * v
        data["coordinates"] = list(coordinates)
        result.check("sum of coordinates x basis vectors = vector", (P * coordinates - v).is_zero_matrix, "recombined")
    if args.get("matrix") is not None:
        A = _A(args)
        B = sp.simplify(P.inv() * A * P)
        data["matrix_in_new_basis"] = B
        result.check("same trace and determinant (invariants)", sp.simplify(A.trace() - B.trace()) == 0
                     and sp.simplify(A.det() - B.det()) == 0, "similar matrices")
    return result


@operation("linalg", "large sparse linear system from a Matrix Market (.mtx) file or lists: SciPy sparse solve, "
                     "residual and condition estimate")
def sparse_solve(args: dict, ctx) -> Result:
    """file (.mtx) or rows/cols/values + shape, rhs (list or 'ones'), method ('direct' | 'cg' | 'gmres')"""
    import numpy as np
    import scipy.io as sio
    import scipy.sparse as ss
    import scipy.sparse.linalg as sla

    if args.get("file"):
        A = ss.csr_matrix(sio.mmread(str(args["file"])))
    else:
        shape = tuple(int(v) for v in args.get("shape") or [])
        A = ss.csr_matrix((args.get("values") or [], (args.get("rows") or [], args.get("cols") or [])), shape=shape)
    n = A.shape[0]
    rhs = np.ones(n) if args.get("rhs") in (None, "ones") else np.asarray(args["rhs"], dtype=float)
    method = str(args.get("method") or "direct")
    if method == "cg":
        x, info = sla.cg(A, rhs, rtol=1e-12, maxiter=10 * n)
    elif method == "gmres":
        x, info = sla.gmres(A, rhs, rtol=1e-12, maxiter=10 * n)
    else:
        x, info = sla.spsolve(A.tocsc(), rhs), 0
    residual = float(np.linalg.norm(A @ x - rhs) / max(np.linalg.norm(rhs), 1e-300))
    result = Result(value={"shape": list(A.shape), "nonzeros": int(A.nnz), "solution_head": x[:20].tolist(),
                           "relative_residual": residual, "converged": info == 0}, method=f"SciPy sparse ({method})")
    result.check("relative residual |Ax - b| / |b|", residual < 1e-8, f"{residual:.2e}")
    try:
        norm_a = sla.onenormest(A)
        norm_inv = sla.onenormest(sla.LinearOperator(A.shape, matvec=lambda v: sla.spsolve(A.tocsc(), v),
                                                     rmatvec=lambda v: sla.spsolve(A.T.tocsc(), v)))
        cond = float(norm_a * norm_inv)
        result.value["condition_estimate_1norm"] = cond
        if cond > ILL_CONDITIONED:
            result.notes.append(f"ILL-CONDITIONED (cond ~ {cond:.1e}): about {int(math.log10(cond))} digits lost")
    except Exception as exc:                    # singular matrix or operator not invertible
        result.notes.append(f"condition number not estimated: {exc}")
    if n <= 400:
        dense = np.linalg.solve(A.toarray(), rhs)
        result.check("dense LAPACK solve gives the same solution", bool(np.allclose(dense, x, rtol=1e-6, atol=1e-9)),
                     "second method")
    return result
