"""
Number theory: factorisation, primality, gcd / lcm with Bezout coefficients, modular arithmetic (inverse, power,
linear congruences, discrete logarithm, primitive roots, Legendre / Jacobi symbols), the Chinese remainder theorem,
Diophantine equations, arithmetic functions, continued fractions, and the mathematics of cryptography (toy RSA,
elliptic curves over F_p). PARI/GP (math_cas) is the second engine for very large numbers.

Checks: factorisations multiplied back; primality by a second, own Miller-Rabin; Bezout identities; every congruence
substituted; Diophantine solutions substituted; Legendre symbols by Euler's criterion; RSA by a round trip;
elliptic-curve points tested on the curve and n P = O by repeated addition.
"""

from __future__ import annotations

import math
import random

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, expr, integer, sympy


def _miller_rabin(n: int, rounds: int = 32) -> bool:
    if n < 2:
        return False
    for p in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        if n % p == 0:
            return n == p
    d, s = n - 1, 0
    while d % 2 == 0:
        d, s = d // 2, s + 1
    generator = random.Random(n)
    for _ in range(rounds):
        a = generator.randrange(2, n - 1)
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


@operation("numtheory", "factorisation, primality, divisors, totient, sigma, Moebius of an integer; checked by "
                        "multiplying back and by an independent Miller-Rabin test")
def integer_info(args: dict, ctx) -> Result:
    """n"""
    sp = sympy()
    n = integer(args.get("n"), "n")
    if n == 0:
        raise MathLabError("n must be non-zero")
    factors = sp.factorint(n)
    data = {"n": n, "prime": bool(sp.isprime(n)), "factorisation": " * ".join(f"{p}^{e}" if e > 1 else str(p)
                                                                              for p, e in factors.items()),
            "factors": {str(p): e for p, e in factors.items()}}
    if abs(n) < 10 ** 12:
        data.update({"divisors_count": int(sp.divisor_count(n)), "sigma": int(sp.divisor_sigma(abs(n))),
                     "totient": int(sp.totient(abs(n))), "moebius": int(sp.mobius(abs(n)))})
        if sp.divisor_count(n) <= 200:
            data["divisors"] = [int(d) for d in sp.divisors(n)]
    result = Result(value=data, method="SymPy factorint (trial division, Pollard rho / p-1, ECM)")
    product = 1
    for p, e in factors.items():
        product *= p ** e
    result.check("product of the prime powers = n", product == n, "multiplied back")
    result.check("every factor prime (own Miller-Rabin, 32 rounds)", all(_miller_rabin(abs(int(p))) for p in factors
                                                                         if p not in (-1,)), "independent test")
    return result


@operation("numtheory", "gcd and lcm with the Bezout coefficients (extended Euclid, steps shown)")
def gcd_lcm(args: dict, ctx) -> Result:
    """a, b"""
    a, b = integer(args.get("a"), "a"), integer(args.get("b"), "b")
    old_r, r, old_s, s, old_t, t = a, b, 1, 0, 0, 1
    result = Result(method="extended Euclidean algorithm")
    while r != 0:
        q = old_r // r
        result.step(f"{old_r} = {q} * {r} + {old_r - q * r}")
        old_r, r = r, old_r - q * r
        old_s, s = s, old_s - q * s
        old_t, t = t, old_t - q * t
    g = abs(old_r)
    sign = 1 if old_r >= 0 else -1
    x, y = sign * old_s, sign * old_t
    result.value = {"gcd": g, "lcm": abs(a * b) // g if g else 0, "bezout": {"x": x, "y": y}}
    result.check("Bezout identity a x + b y = gcd", a * x + b * y == g, f"{a}*{x} + {b}*{y} = {g}")
    result.check("math.gcd (second implementation)", math.gcd(a, b) == g, "same gcd")
    return result


@operation("numtheory", "modular arithmetic: inverse, power, linear congruence a x = b (mod m), discrete logarithm, "
                        "primitive root, Legendre / Jacobi symbol, square roots mod p; results substituted back")
def modular(args: dict, ctx) -> Result:
    """kind ('inverse' | 'power' | 'congruence' | 'discrete_log' | 'primitive_root' | 'legendre' | 'sqrt'),
    a, b, m (modulus), exponent"""
    sp = sympy()
    from sympy.functions.combinatorial.numbers import jacobi_symbol, legendre_symbol
    from sympy.ntheory import discrete_log, primitive_root, sqrt_mod

    kind = str(args.get("kind") or "")
    m = integer(args.get("m"), "m")
    a = integer(args.get("a") or 0, "a")
    result = Result(value={}, assumptions=[f"modulus m = {m}"])
    if kind == "inverse":
        if math.gcd(a, m) != 1:
            raise MathLabError(f"{a} has no inverse mod {m} (gcd = {math.gcd(a, m)})")
        value = sp.mod_inverse(a, m)
        result.value = {"inverse": value}
        result.check("a * a^-1 = 1 (mod m)", (a * value) % m == 1, "multiplied back")
        result.check("pow(a, -1, m) (Python)", pow(a, -1, m) == value, "second implementation")
    elif kind == "power":
        e = integer(args.get("exponent"), "exponent")
        if e < 0 and math.gcd(a, m) != 1:
            raise MathLabError(f"a negative power needs an inverse: gcd({a}, {m}) = {math.gcd(a, m)}")
        value = pow(a, e, m)                    # e < 0: Python raises the inverse to -e
        result.value = {"power": value}
        if math.gcd(a, m) == 1 and e > 0:
            reduced = pow(a, e % int(sp.totient(m)), m)
            result.check("exponent reduced modulo phi(m) (Euler)", reduced == value, f"{reduced}")
        else:
            base = sp.mod_inverse(a, m) if e < 0 else a
            result.check("repeated multiplication", value == _slow_power(base, abs(e), m) if abs(e) < 10 ** 6 else None,
                         "of the inverse" if e < 0 else "")
    elif kind == "congruence":
        b = integer(args.get("b"), "b")
        g = math.gcd(a, m)
        if b % g:
            result.value = {"solutions": [], "why": f"gcd({a}, {m}) = {g} does not divide {b}"}
            result.check("no solution", True, "gcd condition")
        else:
            x0 = (b // g) * sp.mod_inverse(a // g, m // g) % (m // g)
            solutions = [x0 + k * (m // g) for k in range(g)]
            result.value = {"solutions_mod_m": solutions, "general": f"x = {x0} (mod {m // g})"}
            result.check("a x = b (mod m) for every solution", all((a * x - b) % m == 0 for x in solutions), "substituted")
    elif kind == "discrete_log":
        b = integer(args.get("b"), "b")
        value = discrete_log(m, b, a)
        result.value = {"x": value, "meaning": f"{a}^x = {b} (mod {m})"}
        result.check("a^x = b (mod m)", pow(a, value, m) == b % m, "substituted")
    elif kind == "primitive_root":
        value = primitive_root(m)
        if value is None:
            raise MathLabError(f"{m} has no primitive root (only 1, 2, 4, p^k and 2 p^k with p an odd prime do)")
        result.value = {"primitive_root": value}
        order = next(k for k in sp.divisors(int(sp.totient(m))) if pow(value, k, m) == 1)
        result.check("its order is phi(m)", order == sp.totient(m), f"order {order}")
    elif kind == "legendre":
        if sp.isprime(m) and m > 2:
            value = legendre_symbol(a, m)
            euler = pow(a, (m - 1) // 2, m)
            euler = -1 if euler == m - 1 else euler
            result.check("Euler's criterion a^((p-1)/2) mod p", euler == value, f"{euler}")
        else:
            value = jacobi_symbol(a, m)
            result.check("Jacobi symbol as the product of Legendre symbols", value == sp.prod(
                [legendre_symbol(a, p) ** e for p, e in sp.factorint(m).items()]), "multiplicativity")
        result.value = {"symbol": value}
    elif kind == "sqrt":
        roots = sorted(sqrt_mod(a, m, all_roots=True) or [])
        result.value = {"square_roots": roots}
        result.check("x^2 = a (mod m) for every root", all((r * r - a) % m == 0 for r in roots) if roots else None,
                     f"{len(roots)} roots")
    else:
        raise MathLabError("kind: inverse, power, congruence, discrete_log, primitive_root, legendre, sqrt")
    return result


def _slow_power(a: int, e: int, m: int) -> int:
    value = 1 % m
    for _ in range(e):
        value = value * a % m
    return value


@operation("numtheory", "Chinese remainder theorem for x = r_i (mod m_i) (also non-coprime moduli), every "
                        "congruence substituted")
def crt(args: dict, ctx) -> Result:
    """residues (list), moduli (list)"""
    from sympy.ntheory.modular import crt as sympy_crt, solve_congruence

    residues = [integer(v, "residue") for v in args.get("residues") or []]
    moduli = [integer(v, "modulus") for v in args.get("moduli") or []]
    if len(residues) != len(moduli) or not moduli:
        raise MathLabError("one residue per modulus")
    answer = solve_congruence(*zip(residues, moduli))
    if answer is None:
        result = Result(value={"solution": None, "why": "the congruences are incompatible"}, method="SymPy")
        result.check("no solution", True, "incompatible residues on a common factor")
        return result
    x, modulus = answer
    result = Result(value={"x": int(x), "modulus": int(modulus), "general": f"x = {x} (mod {modulus})"},
                    method="SymPy solve_congruence")
    result.check("x = r_i (mod m_i) for every congruence", all((x - r) % m == 0 for r, m in zip(residues, moduli)),
                 "substituted")
    if all(math.gcd(a, b) == 1 for i, a in enumerate(moduli) for b in moduli[i + 1:]):
        other = sympy_crt(moduli, residues)
        result.check("Gauss's CRT construction (coprime moduli)", other is not None and int(other[0]) == int(x),
                     "second method")
    return result


@operation("numtheory", "Diophantine equations (linear, Pythagorean, Pell, sums of squares...) with SymPy diophantine; "
                        "solutions substituted back")
def diophantine(args: dict, ctx) -> Result:
    """equation (integer unknowns), limit (for Pell-type: how many solutions to list, default 5)"""
    sp = sympy()
    text = str(args.get("equation"))
    left, _, right = text.partition("=")
    e = sp.expand(expr(left) - (expr(right) if right else 0))
    variables = sorted(e.free_symbols, key=lambda s: s.name)
    solutions = sp.diophantine(e, syms=variables)
    listed = []
    for s in list(solutions)[:20]:
        listed.append(dict(zip([v.name for v in variables], s)))
    result = Result(value={"solutions": listed, "unknowns": [v.name for v in variables]},
                    method="SymPy diophantine", assumptions=["integer unknowns"])
    params = set()
    for s in solutions:
        for value in s:
            params |= getattr(value, "free_symbols", set())
    ok = all(sp.simplify(e.subs(dict(zip(variables, s)))) == 0 for s in list(solutions)[:20])
    result.check("solutions substituted into the equation", ok if solutions else None,
                 "parametric family: identity in the parameters" if params else f"{len(listed)} solutions")
    if params:
        samples = [dict(zip(variables, [v.subs({p: k for p in params}) for v in s])) for s in solutions for k in (0, 1, 2)]
        result.value["examples"] = [{k.name: int(v) for k, v in s.items() if v.is_integer} for s in samples[:6]]
    return result


@operation("numtheory", "continued fraction of a rational or quadratic irrational (or the first terms of any real), "
                        "with convergents; checked by evaluating them back")
def continued_fraction(args: dict, ctx) -> Result:
    """value ('415/93', 'sqrt(7)', 'pi'), terms (default 10)"""
    sp = sympy()
    from sympy.ntheory.continued_fraction import continued_fraction_convergents, continued_fraction_iterator

    x = expr(args.get("value"))
    terms = int(args.get("terms") or 10)
    coefficients = []
    for k, c in enumerate(continued_fraction_iterator(x)):
        if k >= terms:
            break
        coefficients.append(int(c))
    convergents = list(continued_fraction_convergents(coefficients))
    result = Result(value={"coefficients": coefficients, "convergents": [sp.sstr(c) for c in convergents]},
                    method="SymPy continued fractions")
    if x.is_rational and len(coefficients) < terms:
        result.check("last convergent = the number", convergents[-1] == x, "exact")
    else:
        errors = [abs(float(sp.N(c - x, 30))) for c in convergents]
        bound = all(errors[k] <= 1.0 / (sp.denom(c) ** 2) + 1e-30 for k, c in enumerate(convergents))
        result.check("|x - p/q| < 1/q^2 for every convergent (Dirichlet)", bound, f"last error {errors[-1]:.2e}")
    return result


@operation("numtheory", "toy RSA: keys from p, q, e (or given n, e, d), encryption / decryption of an integer "
                        "message, checked by the round trip and d e = 1 mod lambda(n)")
def rsa(args: dict, ctx) -> Result:
    """p, q (primes), e (default 65537), message (integer < n)"""
    sp = sympy()
    p, q = integer(args.get("p"), "p"), integer(args.get("q"), "q")
    if not (sp.isprime(p) and sp.isprime(q)) or p == q:
        raise MathLabError("p and q must be distinct primes")
    e = integer(args.get("e") or 65537, "e")
    n, phi = p * q, (p - 1) * (q - 1)
    carmichael = math.lcm(p - 1, q - 1)
    if math.gcd(e, carmichael) != 1:
        raise MathLabError(f"e = {e} is not coprime with lambda(n) = {carmichael}")
    d = pow(e, -1, carmichael)
    data = {"n": n, "phi": phi, "lambda": carmichael, "public_key": [n, e], "private_exponent_d": d}
    result = Result(value=data, method="RSA (textbook, no padding: for learning only)")
    result.check("d e = 1 (mod lambda(n))", (d * e) % carmichael == 1, "inverse")
    if args.get("message") is not None:
        m = integer(args["message"], "message")
        if not 0 <= m < n:
            raise MathLabError("the message must be an integer 0 <= m < n")
        c = pow(m, e, n)
        back = pow(c, d, n)
        crt_back = _rsa_crt(c, d, p, q)
        data.update({"ciphertext": c, "decrypted": back})
        result.check("decrypt(encrypt(m)) = m", back == m, "round trip")
        result.check("decryption by the CRT method (second method)", crt_back == m, "Garner recombination")
    result.notes.append("textbook RSA without padding is insecure: real systems use OAEP / PSS and >= 2048-bit n")
    return result


def _rsa_crt(c: int, d: int, p: int, q: int) -> int:
    mp, mq = pow(c, d % (p - 1), p), pow(c, d % (q - 1), q)
    h = (pow(q, -1, p) * (mp - mq)) % p
    return mq + h * q


@operation("numtheory", "elliptic curve y^2 = x^3 + a x + b over F_p: point addition, scalar multiple, order of a "
                        "point, number of points; checked on the curve, n P = O and Hasse's bound")
def elliptic_curve(args: dict, ctx) -> Result:
    """a, b, p (prime), P ([x, y]), Q (optional, for addition), k (optional scalar)"""
    sp = sympy()
    a, b, p = integer(args.get("a"), "a"), integer(args.get("b"), "b"), integer(args.get("p"), "p")
    if not sp.isprime(p) or p < 3:
        raise MathLabError("p must be an odd prime")
    if (4 * a ** 3 + 27 * b ** 2) % p == 0:
        raise MathLabError("singular curve (4a^3 + 27b^2 = 0 mod p)")

    def on_curve(P):
        return P is None or (P[1] ** 2 - P[0] ** 3 - a * P[0] - b) % p == 0

    def add(P, Q):
        if P is None:
            return Q
        if Q is None:
            return P
        if P[0] == Q[0] and (P[1] + Q[1]) % p == 0:
            return None
        if P == Q:
            slope = (3 * P[0] ** 2 + a) * pow(2 * P[1], -1, p) % p
        else:
            slope = (Q[1] - P[1]) * pow(Q[0] - P[0], -1, p) % p
        x = (slope ** 2 - P[0] - Q[0]) % p
        return x, (slope * (P[0] - x) - P[1]) % p

    def multiply(k, P):
        if k < 0:                               # (-k) P = k (-P); the shift loop never ends on a negative k
            k, P = -k, (P if P is None else (P[0], -P[1] % p))
        R, base = None, P
        while k:
            if k & 1:
                R = add(R, base)
            base = add(base, base)
            k >>= 1
        return R

    P = tuple(integer(v, "P") % p for v in args.get("P") or [])
    if not P or not on_curve(P):
        raise MathLabError(f"P = {P} is not on the curve")
    data: dict = {"curve": f"y^2 = x^3 + {a}x + {b} over F_{p}"}
    result = Result(value=data, method="affine group law (chord and tangent)")
    if args.get("Q"):
        Q = tuple(integer(v, "Q") % p for v in args["Q"])
        if not on_curve(Q):
            raise MathLabError("Q is not on the curve")
        S = add(P, Q)
        data["P+Q"] = list(S) if S else "O (point at infinity)"
        result.check("P + Q lies on the curve", on_curve(S), "")
        result.check("commutativity P + Q = Q + P", add(Q, P) == S, "")
    if args.get("k") is not None:
        k = integer(args["k"], "k")
        kP = multiply(k, P)
        data["kP"] = list(kP) if kP else "O"
        slow, step = None, P if k >= 0 else (P[0], -P[1] % p)
        for _ in range(abs(k) if abs(k) < 100000 else 0):
            slow = add(slow, step)
        result.check("double-and-add vs repeated addition", slow == kP if abs(k) < 100000 else None, "")
    if p < 200000:
        count = 1                               # the point at infinity, then the points of each x (Euler's criterion)
        for x in range(p):
            rhs = (x ** 3 + a * x + b) % p
            count += 1 if rhs == 0 else (2 if pow(rhs, (p - 1) // 2, p) == 1 else 0)
        data["number_of_points"] = count
        result.check("Hasse bound |N - (p + 1)| <= 2 sqrt(p)", abs(count - (p + 1)) <= 2 * math.sqrt(p), f"N = {count}")
        order = next(d for d in sp.divisors(count) if multiply(d, P) is None)
        data["order_of_P"] = order
        result.check("ord(P) divides N and ord(P) P = O (Lagrange)", count % order == 0 and multiply(order, P) is None,
                     f"order {order}")
    return result
