"""
Operation catalogues of phys_analyze, phys_extract, phys_plot and phys_check (engine/domains/science/physics/tools/
and the sandboxed helper engine/sandbox/helpers/physics_engine.py), read by the strict argument check and by
find_tools (engine/tools/framework/operations.py). These operations read the keys of `args` they know and ignore the
others, so the schemas stay open; phys_compute's catalogue is ComputeCatalogue (the functions' signatures).
"""

from __future__ import annotations

from engine.domains.framework.operation_specs import obj
from engine.tools.framework.operations import OperationSpec

NUMBERS = {"type": "array", "items": {"type": "number"}}
POINTS = {"type": "array", "items": {"type": "array", "items": {"type": "number"}}}
COLUMN = {"type": ["string", "integer"]}


def num(description: str, **extra) -> dict:
    return {"type": "number", "description": description, **extra}


def text(description: str, **extra) -> dict:
    return {"type": "string", "description": description, **extra}


PATH = {"path": text("The file (or the tool's path argument)")}
FIT_MODEL = {
    "model": text("Model", default="linear", enum=["linear", "proportional", "polynomial", "expression", "exponential",
                                                  "exponential_growth", "power", "sine", "damped", "gaussian"]),
    "degree": {"type": "integer", "description": "Polynomial degree", "default": 2},
    "expression": text("model expression: the function of x with the named parameters"),
    "parameters": {"type": "array", "items": {"type": "string"}, "description": "Names of the custom parameters"},
    "p0": {**NUMBERS, "description": "Starting values of the custom parameters"},
}
FILE_COLUMNS = {
    "x": {**COLUMN, "description": "x column (name or 0-based index)", "default": 0},
    "y": {**COLUMN, "description": "y column (name or 0-based index)", "default": 1},
    "sigma_y": {**COLUMN, "description": "Column of the y uncertainties"},
    "sigma_x": {**COLUMN, "description": "Column of the x uncertainties"},
    "sigma_y_value": num("One y uncertainty for every point"),
    "sigma_x_value": num("One x uncertainty for every point"),
}

ANALYZE_SPECS = {
    "columns": OperationSpec("CSV / TSV / Excel table: column names, rows, first rows", obj(PATH)),
    "fit_file": OperationSpec("Weighted fit of two columns with error bars: parameters, chi^2, p-value, residuals",
                              obj({**PATH, **FILE_COLUMNS, **FIT_MODEL})),
    "audio": OperationSpec("WAV recording: frequencies, beats, echo", obj({
        **PATH, "start_s": num("Start, s", default=0.0), "duration_s": num("Duration, s (to the end when absent)"),
        "peaks": {"type": "integer", "description": "Spectral peaks reported", "default": 6},
        "min_frequency_Hz": num("Lowest frequency considered, Hz", default=20.0)})),
    "fringes": OperationSpec("Photographed interference fringes: spacing (and wavelength or distance)", obj({
        **PATH, "direction": text("Direction across the fringes: 'horizontal', anything else vertical",
                                  default="horizontal"),
        "band": {**NUMBERS, "description": "Pixel band to read [start, end]"},
        "metres_per_pixel": num("Image scale, m per pixel"), "wavelength_nm": num("Light wavelength, nm"),
        "screen_m": num("Slit-screen distance, m")})),
    "measure": OperationSpec("Distances on a photo from a reference of known length", obj({
        "points_px": {**POINTS, "description": "Points to measure [[x, y], ...], pixels"},
        "reference_px": {**POINTS, "description": "Reference segment [[x, y], [x, y]], pixels"},
        "reference_length": num("Length of the reference", default=1.0),
        "unit": text("Unit of the reference length", default="m")})),
    "digitize": OperationSpec("Data from a photo of a plot (show it and have it confirmed)", obj({
        **PATH, "x_calibration": {**POINTS, "description": "[[px, value], [px, value]] on the x axis"},
        "y_calibration": {**POINTS, "description": "[[px, value], [px, value]] on the y axis"},
        "points_px": {**POINTS, "description": "Points to read [[x, y], ...], pixels"},
        "colour": {**NUMBERS, "description": "Curve colour [r, g, b] (instead of points_px)"},
        "tolerance": {"type": "integer", "description": "Colour tolerance", "default": 40},
        "x_log": {"type": "boolean", "description": "Logarithmic x axis", "default": False},
        "y_log": {"type": "boolean", "description": "Logarithmic y axis", "default": False},
        "samples": {"type": "integer", "description": "Points sampled along the curve", "default": 100}})),
    "tracker": OperationSpec("Tracker (.trk) project", obj(PATH)),
    "fits": OperationSpec("FITS headers, HDUs, WCS", obj(PATH)),
    "data_file": OperationSpec("Arrays and statistics of .h5 .nxs .nc .mat .ibw .pxp .sNp .root files (helper)",
                               obj(PATH)),
}

EXTRACT_SPECS = {
    "video_track": OperationSpec("One object tracked in a video (OpenCV): t, x, y, vx, vy, ax, ay as CSV", obj({
        "method": text("How the object is found: colour, bright, anything else dark", default="colour"),
        "colour": {**NUMBERS, "description": "Object colour [r, g, b] (method colour)"},
        "tolerance": num("Colour tolerance", default=40), "roi": {**NUMBERS, "description": "Region [x, y, w, h]"},
        "start_s": num("Start, s"), "end_s": num("End, s"),
        "fps": num("Frame rate (from the video when absent)"),
        "metres_per_pixel": num("Scale, m per pixel"),
        "reference": {"type": "object", "description": "Scale from a segment of known length", "properties": {
            "points": {**POINTS, "description": "[[x1, y1], [x2, y2]], pixels"},
            "length_m": num("Its length, m")}}})),
    "datasets": OperationSpec("Named arrays of a data file as CSV columns", obj({
        "datasets": {"type": "array", "items": {"type": "string"},
                     "description": "Dataset names (as listed by phys_analyze data_file)"}}, ("datasets",))),
}

LABELS = {"title": text("Chart title"), "xlabel": text("x axis label", default="x"),
          "ylabel": text("y axis label", default="y"), "filename": text("File name without extension "
                                                                        "(physics_<operation> when absent)")}
DATA = {"x": {**NUMBERS, "description": "x values (or path + columns)"},
        "y": {**NUMBERS, "description": "y values"},
        "sigma_y": {"type": ["number", "array"], "items": {"type": "number"}, "description": "y uncertainties"},
        "sigma_x": {"type": ["number", "array"], "items": {"type": "number"}, "description": "x uncertainties"},
        "path": text("Table file instead of x / y"), **{k: v for k, v in FILE_COLUMNS.items() if k not in ("x", "y")},
        "data_label": text("Legend of the data", default="data")}
VALUES = {"values": {"type": "object", "additionalProperties": {"type": "number"},
                     "description": "Named numbers used in the expressions"}}
GRID = {"x_min": num("First x", default=0.0), "x_max": num("Last x", default=1.0),
        "points": {"type": "integer", "description": "Points (clamped to 10-20000)", "default": 500}}
SERIES = {"type": "array", "description": "Series", "items": {"type": "object", "properties": {
    "x": {**NUMBERS, "description": "x values"}, "y": {**NUMBERS, "description": "y values"},
    "sy": {**NUMBERS, "description": "y error bars"}, "sx": {**NUMBERS, "description": "x error bars"},
    "label": text("Legend label"), "style": text("'points' draws markers, anything else a line")}, "required": ["x", "y"]}}

PLOT_SPECS = {
    "fit": OperationSpec("Points with error bars, fitted curve, normalised residuals",
                         obj({**DATA, **FIT_MODEL, **LABELS})),
    "theory_vs_data": OperationSpec("Data with a theory curve: chi^2, deviations in sigmas",
                                    obj({**DATA, "expression": text("Theory in x"), **VALUES, **LABELS},
                                        ("expression",))),
    "function": OperationSpec("Curves of expressions in x", obj({
        "expression": text("An expression in x"),
        "expressions": {"type": "array", "items": {"type": "string"}, "description": "Several expressions in x"},
        **VALUES, **GRID, **LABELS})),
    "wavefunctions": OperationSpec("Lowest bound states of a 1D potential between hard walls", obj({
        "potential": text("V(x) in eV, x in nm", default="0*x"), "x_min_nm": num("Left edge, nm", default=-5),
        "x_max_nm": num("Right edge, nm", default=5), "mass_me": num("Mass in electron masses", default=1.0),
        "states": {"type": "integer", "description": "States drawn", "default": 4}, **LABELS})),
    "diffraction": OperationSpec("Fraunhofer pattern of one or more slits", obj({
        "wavelength_nm": num("Wavelength, nm"), "slit_width_um": num("Slit width, µm"),
        "slits": {"type": "integer", "description": "Number of slits", "default": 1},
        "spacing_um": num("Slit spacing, µm"), "screen_m": num("Screen distance, m", default=1.0),
        "half_width_mm": num("Half width of the screen shown, mm"), **LABELS},
        ("wavelength_nm", "slit_width_um"))),
    "xy": OperationSpec("Any series with error bars", obj({"series": SERIES, **LABELS}, ("series",))),
    "fits_image": OperationSpec("Preview (zscale) and spectrum of a FITS file", obj({**PATH, **LABELS}, ("path",))),
}

CHECK_SPECS = {
    "units": OperationSpec("Unit conversion checked with pint", obj({
        "value": num("The value"), "from_unit": text("Its unit"), "to_unit": text("The target unit")},
        ("value", "from_unit", "to_unit"))),
    "constants": OperationSpec("CODATA values checked with scipy.constants", obj({
        "names": {"type": ["array", "string"], "items": {"type": "string"}, "description": "Constant names"}},
        ("names",))),
    "cosmology": OperationSpec("Distances and ages checked with astropy", obj({
        "z": num("Redshift", default=0.0), "H0": num("Hubble constant, km/s/Mpc"), "Om0": num("Matter density"),
        "Ode0": num("Dark energy density")})),
}


COMPUTE_HINTS = {      # phys_compute: argument hints of some operations (the others: their signature)
    "constants": "names: ['h', 'k_B', 'G'] | 'list' (CODATA 2022)",
    "convert": 'value, from_unit, to_unit',
    "dimensions": 'unit',
    "check_dimensions": "expression ('a = b' allowed), variables: {name: unit}, expected",
    "lorentz": 'beta | velocity_m_s | gamma',
    "relativistic_particle": 'mass_MeV, momentum_MeV | kinetic_MeV | total_MeV | beta',
    "two_body_decay": 'parent_MeV, daughter1_MeV, daughter2_MeV',
    "invariant_mass": 'particles: [{E, px, py, pz}]',
    "doppler_relativistic": 'beta | redshift, angle_deg',
    "schwarzschild": 'mass_kg | mass_solar, radius_m',
    "photon": 'energy_eV | wavelength_nm | frequency_Hz',
    "compton": 'angle_deg, wavelength_pm | energy_keV',
    "decay": (
        'time, time_unit: s|min|h|d|yr, half_life | mean_life | decay_constant, n0 | activity0_Bq | mass_g + '
        'molar_mass_g_mol; dose of a point source: gamma_constant_uSv_m2_MBq_h (the nuclide\'s), distance_m, '
        'shield_mm + hvl_mm'),
    "binding_energy": 'Z, A, atomic_mass_u',
    "thin_lens": 'focal_length, object_distance | image_distance',
    "lensmaker": 'n, r1, r2, thickness',
    "refraction": 'n1, n2, angle_deg',
    "gaussian_beam": 'wavelength_nm, waist_mm, z_mm, m2',
    "interference": (
        'kind: double_slit|single_slit|grating|thin_film, wavelength_nm, screen_m, slit_spacing_mm, '
        'slit_width_mm, lines_per_mm, thickness_nm, n_film'),
    "malus": 'intensity0, angle_deg, unpolarised',
    "ray_matrices": (
        'elements: [{type: space, d} | {type: lens, f} | {type: mirror, R} | {type: interface, n1, n2, R}], '
        'object_distance'),
    "diffraction": 'wavelength_nm, slit_width_um, slits, spacing_um, screen_m',
    "infinite_well": 'width_nm, mass_me, levels',
    "harmonic_oscillator": 'omega_rad_s | spring_N_m + mass_kg',
    "hydrogen_like": 'Z, n_upper, n_lower',
    "de_broglie": 'mass_kg | mass_me, velocity_m_s | kinetic_eV',
    "tunnelling": 'energy_eV, barrier_eV, width_nm, mass_me',
    "spin_precession": 'field_T, particle',
    "schroedinger_1d": (
        "potential (eV, of x in nm: '0.5*x**2', '-1*step(0.5-abs(x))'), x_min_nm, x_max_nm, mass_me, states"),
    "qubits": 'count, circuit: [{gate: H|X|Y|Z|S|T|RX|RY|RZ|CNOT|CZ|SWAP, target, control, theta}]',
    "ideal_gas_process": 'kind: isothermal|adiabatic|isochoric|isobaric, moles, T1_K, V1, V2 | T2_K, gamma',
    "carnot": 'T_hot_K, T_cold_K, heat_in_J',
    "blackbody": (
        'temperature_K, wavelength_nm, area_m2; quantum statistics at temperature_K instead: energy_eV + mu_eV '
        '(Fermi-Dirac / Bose-Einstein / Boltzmann occupations), electron_density_m3 (Fermi energy, mu(T)), '
        'boson_density_m3 + mass_u (Bose condensation temperature)'),
    "ising_2d": 'size, temperature, field, sweeps',
    "point_charges": 'charges: [{q, x, y, z}], point',
    "circuit": 'kind: rc|rl|rlc, R_ohm, L_H, C_F, frequency_Hz',
    "magnetic_field": 'kind: wire|solenoid|loop, current_A, distance_m | turns_per_m | radius_m',
    "capacitor": 'area_m2, gap_m, eps_r, voltage_V',
    "cyclotron": 'field_T, charge_e, mass_kg | mass_MeV, speed_m_s | kinetic_eV',
    "sound_speed": 'temperature_C',
    "standing_waves": 'kind: string|open_pipe|closed_pipe, length_m, speed_m_s | tension_N + linear_density_kg_m',
    "beats": 'f1_Hz, f2_Hz',
    "plasma": 'density_m3, temperature_eV, field_T',
    "stokes_einstein": 'radius_m',
    "bragg": 'wavelength_nm, d_nm | lattice_nm + hkl',
    "tight_binding": 'hopping_eV, lattice_nm',
    "kepler_orbit": (
        'planet | central_mass_kg | central_mass_solar, semi_major_axis_m | period_s, radius_m, eccentricity'),
    "magnitudes": 'apparent, absolute, distance_pc | parallax_mas, extinction, flux_ratio',
    "cosmology": 'z, H0, Om0, Ode0 (Planck 2018 default)',
    "fit": (
        'x, y, sigma_y, sigma_x, model: '
        'linear|proportional|polynomial|exponential|exponential_growth|power|sine|damped|gaussian|expression,'
        ' degree, expression (in x), parameters, p0'),
    "compatibility": 'a, ua, b, ub',
    "weighted_mean": 'values, uncertainties',
    "chauvenet": 'values',
    "grubbs": 'values',
    "describe": 'values',
    "propagate": 'expression, inputs: {name: {value, u}} (GUM + Monte Carlo)',
    "round": 'value, uncertainty',
    "design": 'kind: slope|mean, sigma_y, x_min, x_max, points, target_uncertainty, sd',
}
