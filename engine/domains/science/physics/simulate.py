"""
Numerical models of the Physics agent, in CarlEgid's process with numpy (bounded sizes so that a turn stays short;
larger studies go to run_python with QuTiP / MEEP / Numba when the user installed them):

  schroedinger_1d  bound states of any potential V(x) (eV, x in nm) by finite differences; the check repeats the
                   computation on a grid twice as fine (the levels must agree: discretisation error shown)
  ising_2d         Metropolis Monte Carlo of the square-lattice Ising model (checkerboard updates); energy,
                   magnetisation, heat capacity, susceptibility; checked against Onsager's exact critical
                   temperature and spontaneous magnetisation
  ray_matrices     paraxial ABCD optics (free space, thin lenses, mirrors, interfaces): system matrix, effective
                   focal length, image of an object; check det(M) = n1 / n2
  qubits           a small state-vector simulator (H, X, Y, Z, S, T, RX / RY / RZ, CNOT, CZ, SWAP) with outcome
                   probabilities; check: the norm stays 1
  tight_binding    the band E(k) of a 1D chain with nearest-neighbour hopping, checked by diagonalising a finite
                   ring of N sites
  diffraction      the far-field intensity of N slits of width a (and spacing d): pattern, maxima, minima
"""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from engine.domains.science.physics.expressions import compile_expression
from engine.domains.science.physics.constants import value

HBAR = value("hbar")
ME = value("m_e")
QE = value("e")
MAX_GRID = 8000
MAX_SPINS = 256 * 256
MAX_QUBITS = 12


class SimulationError(ValueError):
    """A model that cannot run as asked (the message says why)."""


# --------------------------------------------------------------------------- #
# Schroedinger equation in 1D
# --------------------------------------------------------------------------- #

def _sturm_count(main: np.ndarray, off2: np.ndarray, shifts: np.ndarray) -> np.ndarray:
    """Number of eigenvalues below each shift of the symmetric tridiagonal matrix (Sturm sequence, vectorised)."""
    q = main[0] - shifts
    count = (q < 0).astype(int)
    with np.errstate(over="ignore", divide="ignore"):
        for i in range(1, main.size):
            q = np.where(q == 0, 1e-300, q)
            q = main[i] - shifts - off2[i - 1] / q
            count += q < 0
    return count


def _tridiagonal_lowest(main: np.ndarray, off: np.ndarray, states: int) -> tuple[np.ndarray, np.ndarray]:
    """
    The lowest eigenpairs of a symmetric tridiagonal matrix with numpy only (no SciPy in the engine): bisection on
    the Sturm count, then one inverse iteration per eigenvalue (Thomas algorithm).
    """
    off2 = off ** 2
    radius = np.abs(np.concatenate([[0.0], off])) + np.abs(np.concatenate([off, [0.0]]))
    low = np.full(states, float(np.min(main - radius)))
    high = np.full(states, float(np.max(main + radius)))
    target = np.arange(1, states + 1)
    for _ in range(64):                                           # 2^-64 of the Gershgorin interval
        middle = (low + high) / 2
        below = _sturm_count(main, off2, middle) >= target
        high = np.where(below, middle, high)
        low = np.where(below, low, middle)
    energies = (low + high) / 2
    vectors = np.empty((main.size, states))
    rng = np.random.default_rng(0)
    for k, energy in enumerate(energies):
        shift = energy - 1e-10 * max(abs(energy), 1e-30)
        b = rng.random(main.size)
        for _ in range(3):
            diag = main - shift
            c_prime = np.empty(main.size - 1)
            d_prime = np.empty(main.size)
            c_prime[0] = off[0] / diag[0]
            d_prime[0] = b[0] / diag[0]
            for i in range(1, main.size):
                denominator = diag[i] - off[i - 1] * c_prime[i - 1]
                denominator = denominator if denominator != 0 else 1e-300
                if i < main.size - 1:
                    c_prime[i] = off[i] / denominator
                d_prime[i] = (b[i] - off[i - 1] * d_prime[i - 1]) / denominator
            x = np.empty(main.size)
            x[-1] = d_prime[-1]
            for i in range(main.size - 2, -1, -1):
                x[i] = d_prime[i] - c_prime[i] * x[i + 1]
            b = x / np.linalg.norm(x)
        vectors[:, k] = b * (1 if b[np.argmax(np.abs(b))] > 0 else -1)
    return energies, vectors


def _levels(potential, x_min: float, x_max: float, points: int, mass_me: float, states: int):
    x = np.linspace(x_min, x_max, points + 2)[1:-1]                  # psi = 0 at both ends (hard walls)
    dx = (x_max - x_min) / (points + 1) * 1e-9
    v = np.broadcast_to(np.asarray(potential({"x": x}), dtype=float), x.shape)            # eV
    t = HBAR ** 2 / (2 * mass_me * ME * dx ** 2) / QE                 # in eV
    main = v + 2 * t
    off = -t * np.ones(points - 1)
    try:
        from scipy.linalg import eigh_tridiagonal

        energies, vectors = eigh_tridiagonal(main, off, select="i", select_range=(0, states - 1))
    except ImportError:
        energies, vectors = _tridiagonal_lowest(main, off, states)
    return x, energies, vectors / math.sqrt(dx * 1e9)                 # psi normalised over x in nm


def schroedinger_1d(potential: str, x_min_nm: float, x_max_nm: float, mass_me: float = 1.0, states: int = 5,
                    points: int = 2000) -> dict:
    """
    Lowest bound states of H = -hbar^2/2m d^2/dx^2 + V(x) between hard walls at x_min and x_max. `potential`: an
    expression of x (nm) giving eV, e.g. "0.5*x**2", "-1*step(0.5-abs(x))" (a finite well 1 eV deep, 1 nm wide).
    """
    points = int(min(max(points, 200), MAX_GRID // 2))
    states = int(min(max(states, 1), 20))
    function = compile_expression(potential)
    x, energies, vectors = _levels(function, float(x_min_nm), float(x_max_nm), points, float(mass_me), states)
    _, fine, _ = _levels(function, float(x_min_nm), float(x_max_nm), 2 * points + 1, float(mass_me), states)
    error = np.abs(fine - energies)
    edges = np.asarray(function({"x": np.array([float(x_min_nm), float(x_max_nm)])}), dtype=float)
    notes = ["walls at x_min and x_max (psi = 0): widen the box until the levels stop changing"]
    if np.any(energies > float(np.min(np.broadcast_to(edges, (2,))))):
        notes.append("some levels lie above the potential at the box edges: they are box states, not bound states")
    sample = np.linspace(0, x.size - 1, min(400, x.size)).astype(int)
    return {"potential_eV": potential, "mass_me": float(mass_me), "grid_points": points, "levels_eV": energies.tolist(),
            "spacings_eV": np.diff(energies).tolist(), "notes": notes,
            "wavefunctions": {"x_nm": x[sample].tolist(),
                              "psi": [vectors[sample, i].tolist() for i in range(min(states, 5))]},
            "check": {"levels_fine_grid_eV": fine.tolist(), "max_difference_eV": float(error.max()),
                      "agrees": bool(np.all(error <= 1e-3 * np.maximum(np.abs(energies), 1e-3)))}}


# --------------------------------------------------------------------------- #
# Ising model
# --------------------------------------------------------------------------- #

TC_ONSAGER = 2 / math.log(1 + math.sqrt(2))                       # J / k_B


def ising_2d(size: int = 32, temperature: float = 2.0, field: float = 0.0, sweeps: int = 2000,
             equilibration: int = 500, seed: int = 1) -> dict:
    """Square-lattice Ising model, J = 1, k_B = 1, periodic boundaries, Metropolis with checkerboard updates."""
    size = int(size)
    if size < 4 or size * size > MAX_SPINS:
        raise SimulationError(f"size between 4 and {int(math.sqrt(MAX_SPINS))}")
    if size % 2:
        size += 1
    T, h = float(temperature), float(field)
    if T <= 0:
        raise SimulationError("temperature must be > 0")
    rng = np.random.default_rng(int(seed))
    spins = np.ones((size, size), dtype=np.int8) if T < TC_ONSAGER else rng.choice(np.array([-1, 1], np.int8),
                                                                                   (size, size))
    i, j = np.indices((size, size))
    masks = [(i + j) % 2 == 0, (i + j) % 2 == 1]
    energies, magnetisations = [], []
    total = int(sweeps) + int(equilibration)
    if total > 200_000:
        raise SimulationError("at most 200000 sweeps")
    for sweep in range(total):
        for mask in masks:
            neighbours = (np.roll(spins, 1, 0) + np.roll(spins, -1, 0) + np.roll(spins, 1, 1)
                          + np.roll(spins, -1, 1)).astype(float)
            delta = 2 * spins * (neighbours + h)
            flip = mask & ((delta <= 0) | (rng.random(spins.shape) < np.exp(-np.clip(delta, 0, None) / T)))
            spins = np.where(flip, -spins, spins).astype(np.int8)
        if sweep >= equilibration:
            s = spins.astype(float)
            e = -float(np.sum(s * (np.roll(s, 1, 0) + np.roll(s, 1, 1)))) - h * float(s.sum())
            energies.append(e)
            magnetisations.append(float(s.sum()))
    n = size * size
    e_arr, m_arr = np.array(energies), np.abs(np.array(magnetisations))
    exact = (1 - math.sinh(2 / T) ** -4) ** 0.125 if T < TC_ONSAGER else 0.0
    blocks = np.array_split(m_arr / n, 10)
    return {"size": size, "temperature": T, "field": h, "sweeps": int(sweeps),
            "energy_per_spin": float(e_arr.mean() / n),
            "abs_magnetisation_per_spin": float(m_arr.mean() / n),
            "magnetisation_error": float(np.std([b.mean() for b in blocks], ddof=1) / math.sqrt(len(blocks))),
            "heat_capacity_per_spin": float(e_arr.var() / (T ** 2 * n)),
            "susceptibility_per_spin": float(m_arr.var() / (T * n)),
            "units": "J = 1, k_B = 1 (temperature in J / k_B)",
            "check": {"onsager_Tc": TC_ONSAGER, "onsager_spontaneous_magnetisation": exact if h == 0 else None,
                      "note": "finite size: agreement is only approximate near Tc; a larger lattice gets closer"}}


# --------------------------------------------------------------------------- #
# Paraxial optics: ray transfer matrices
# --------------------------------------------------------------------------- #

def _element(item: dict, n_before: float) -> tuple[np.ndarray, float]:
    """(matrix, refractive index after the element); only an interface changes the medium."""
    kind = str(item.get("type") or "").lower()
    if kind in ("space", "free"):
        return np.array([[1.0, float(item["d"])], [0.0, 1.0]]), float(item.get("n", n_before))
    if kind == "lens":
        return np.array([[1.0, 0.0], [-1 / float(item["f"]), 1.0]]), float(item.get("n", n_before))
    if kind == "mirror":
        return np.array([[1.0, 0.0], [-2 / float(item["R"]), 1.0]]), float(item.get("n", n_before))
    if kind == "interface":
        n1, n2 = float(item["n1"]), float(item["n2"])
        radius = item.get("R")
        power = 0.0 if radius in (None, 0, "inf") else (n2 - n1) / float(radius)
        return np.array([[1.0, 0.0], [-power / n2, n1 / n2]]), n2
    raise SimulationError("element type: space {d}, lens {f}, mirror {R}, interface {n1, n2, R}")


def ray_matrices(elements: Sequence[dict], object_distance: float | None = None, n_start: float = 1.0) -> dict:
    """System matrix of the elements in the order light meets them (lengths in one unit, the same everywhere)."""
    system = np.eye(2)
    n_end = float(n_start)
    for item in elements:
        matrix, n_end = _element(item, n_end)
        system = matrix @ system
    a, b, c, d = system.ravel()
    data = {"matrix": system.tolist(), "n_end": n_end}
    if abs(c) > 1e-15:
        data.update(effective_focal_length=-1 / c, back_focal_distance=-a / c, front_focal_distance=d / c)
    if object_distance is not None:
        total = np.array([[1.0, float(object_distance)], [0.0, 1.0]])
        full = system @ total
        if abs(full[1, 1]) > 1e-15 or abs(full[0, 1]) > 1e-15:
            # image distance s after the last element: B + s D = 0 for the object + system + s of free space
            if abs(full[1, 1]) > 1e-15:
                s = -full[0, 1] / full[1, 1]
                image = np.array([[1.0, s], [0.0, 1.0]]) @ full
                data.update(image_distance_after_last=s, magnification=float(image[0, 0]))
            else:
                data["image"] = "at infinity"
    det = float(np.linalg.det(system))
    data["check"] = {"determinant": det, "n_start_over_n_end": float(n_start) / n_end,
                     "agrees": abs(det - float(n_start) / n_end) < 1e-9}
    return data


# --------------------------------------------------------------------------- #
# Qubits
# --------------------------------------------------------------------------- #

_S2 = 1 / math.sqrt(2)
GATES = {"H": np.array([[_S2, _S2], [_S2, -_S2]]), "X": np.array([[0, 1], [1, 0]], complex),
         "Y": np.array([[0, -1j], [1j, 0]]), "Z": np.array([[1, 0], [0, -1]], complex),
         "S": np.array([[1, 0], [0, 1j]]), "T": np.array([[1, 0], [0, np.exp(1j * math.pi / 4)]]),
         "I": np.eye(2, dtype=complex)}


def _rotation(axis: str, theta: float) -> np.ndarray:
    c, s = math.cos(theta / 2), math.sin(theta / 2)
    return {"RX": np.array([[c, -1j * s], [-1j * s, c]]), "RY": np.array([[c, -s], [s, c]], complex),
            "RZ": np.array([[np.exp(-1j * theta / 2), 0], [0, np.exp(1j * theta / 2)]])}[axis]


def qubits(count: int, circuit: Sequence[dict], initial: str | None = None) -> dict:
    """
    circuit: [{"gate": "H", "target": 0}, {"gate": "CNOT", "control": 0, "target": 1}, {"gate": "RY", "target": 1,
    "theta": 1.57}]; qubit 0 is the leftmost bit of the basis labels. initial: a bit string ("00" by default).
    """
    n = int(count)
    if not 1 <= n <= MAX_QUBITS:
        raise SimulationError(f"1 to {MAX_QUBITS} qubits")
    state = np.zeros(2 ** n, complex)
    start = str(initial or "0" * n)
    if len(start) != n or set(start) - {"0", "1"}:
        raise SimulationError(f"initial: a string of {n} bits")
    state[int(start, 2)] = 1
    tensor = state.reshape([2] * n)
    for step in circuit:
        gate = str(step.get("gate") or "").upper()
        target = int(step.get("target", 0))
        if not 0 <= target < n:
            raise SimulationError(f"target {target} out of range")
        if gate in GATES or gate in ("RX", "RY", "RZ"):
            matrix = GATES[gate] if gate in GATES else _rotation(gate, float(step.get("theta", 0.0)))
            tensor = np.moveaxis(np.tensordot(matrix, tensor, axes=([1], [target])), 0, target)
        elif gate in ("CNOT", "CX", "CZ"):
            control = int(step.get("control", 0))
            if control == target or not 0 <= control < n:
                raise SimulationError("control and target must be different qubits")
            index = [slice(None)] * n
            index[control] = 1
            sub = tensor[tuple(index)]
            axis = target - (1 if target > control else 0)
            op = GATES["X"] if gate in ("CNOT", "CX") else GATES["Z"]
            sub = np.moveaxis(np.tensordot(op, sub, axes=([1], [axis])), 0, axis)
            tensor = tensor.copy()
            tensor[tuple(index)] = sub
        elif gate == "SWAP":
            other = int(step.get("control", step.get("other", 0)))
            if not 0 <= other < n:
                raise SimulationError(f"qubit {other} out of range")
            tensor = np.swapaxes(tensor, target, other)
        else:
            raise SimulationError(f"unknown gate {gate!r}: H X Y Z S T I RX RY RZ CNOT CZ SWAP")
    state = tensor.reshape(-1)
    probabilities = np.abs(state) ** 2
    shown = {format(i, f"0{n}b"): float(p) for i, p in enumerate(probabilities) if p > 1e-12}
    amplitudes = {format(i, f"0{n}b"): [float(a.real), float(a.imag)] for i, a in enumerate(state)
                  if abs(a) > 1e-9}
    return {"qubits": n, "probabilities": shown, "amplitudes": amplitudes if n <= 6 else "omitted (> 6 qubits)",
            "check": {"norm": float(probabilities.sum()), "agrees": abs(float(probabilities.sum()) - 1) < 1e-9}}


# --------------------------------------------------------------------------- #
# Tight binding and diffraction
# --------------------------------------------------------------------------- #

def tight_binding(hopping_eV: float = 1.0, onsite_eV: float = 0.0, lattice_nm: float = 0.3, sites: int = 40) -> dict:
    """E(k) = eps - 2 t cos(k a) of a 1D chain; checked against the eigenvalues of a ring of N sites."""
    t, eps, a, n = float(hopping_eV), float(onsite_eV), float(lattice_nm), int(sites)
    if not 2 <= n <= 2000:
        raise SimulationError("sites between 2 and 2000")
    k = np.linspace(-math.pi / a, math.pi / a, 201)
    band = eps - 2 * t * np.cos(k * a)
    ring = np.diag(np.full(n, eps)) - t * (np.eye(n, k=1) + np.eye(n, k=-1))
    ring[0, -1] = ring[-1, 0] = -t
    numeric = np.sort(np.linalg.eigvalsh(ring))
    allowed = np.sort(eps - 2 * t * np.cos(2 * math.pi * np.arange(n) / n))
    return {"band_width_eV": 4 * abs(t), "band_bottom_eV": eps - 2 * abs(t), "band_top_eV": eps + 2 * abs(t),
            "effective_mass_me_at_band_bottom": (HBAR ** 2 / (2 * abs(t) * QE * (a * 1e-9) ** 2)) / ME,
            "k_per_nm": k[::20].tolist(), "E_eV": band[::20].tolist(),
            "check": {"ring_eigenvalues_match": bool(np.allclose(numeric, allowed, atol=1e-9)), "sites": n,
                      "agrees": bool(np.allclose(numeric, allowed, atol=1e-9))}}


def diffraction(wavelength_nm: float, slit_width_um: float, slits: int = 1, spacing_um: float | None = None,
                screen_m: float = 1.0, half_width_mm: float | None = None, points: int = 2001) -> dict:
    """Fraunhofer intensity I(y)/I0 of N slits of width a and spacing d on a screen at distance L."""
    lam, a, n = float(wavelength_nm) * 1e-9, float(slit_width_um) * 1e-6, int(slits)
    d = float(spacing_um) * 1e-6 if spacing_um is not None else None
    if n > 1 and d is None:
        raise SimulationError("several slits need spacing_um")
    width = float(half_width_mm) * 1e-3 if half_width_mm else 3 * lam * float(screen_m) / a
    y = np.linspace(-width, width, int(min(max(points, 101), 20001)))
    theta = np.arctan(y / float(screen_m))
    beta = math.pi * a * np.sin(theta) / lam
    envelope = np.sinc(beta / math.pi) ** 2
    if n > 1:
        alpha = math.pi * d * np.sin(theta) / lam
        with np.errstate(all="ignore"):
            array = np.where(np.abs(np.sin(alpha)) < 1e-12, float(n ** 2), (np.sin(n * alpha) / np.sin(alpha)) ** 2)
        intensity = envelope * array / n ** 2
    else:
        intensity = envelope
    minima = [float(1e3 * float(screen_m) * math.tan(math.asin(m * lam / a))) for m in range(1, 6) if m * lam / a < 1]
    step = max(1, y.size // 400)
    return {"y_mm": (y[::step] * 1e3).tolist(), "relative_intensity": intensity[::step].tolist(),
            "envelope_minima_mm": minima,
            "principal_maxima_mm": [float(1e3 * float(screen_m) * math.tan(math.asin(m * lam / d)))
                                    for m in range(0, 6) if d and m * lam / d < 1] if d else [0.0],
            "check": {"central_intensity": float(intensity[y.size // 2]),
                      "agrees": abs(float(intensity[y.size // 2]) - 1) < 1e-6}}
