"""
Helper of the Physics agent run in the AGENT's Python (agent.python_executable, where the user installed OpenCV,
SciPy, pint, astropy, h5py, igor2, scikit-rf, uproot...), inside the task sandbox with the network off:
python -I physics_engine.py '<json request>'.

Request: {"operation", "args", "outputs"}. Answer: one line "CARLEGID_PHYS_RESULT {json}" with
{"ok", "result", "files", "notes", "error", "missing"} ("missing" = the module that is not installed).

Operations:
  read_data        a data file of the field -> its arrays (name, shape, dtype, statistics, first values); with
                   args.datasets, those 1-D arrays written side by side as a NEW CSV in the outputs folder.
                   HDF5 / NeXus / netCDF (.h5 .hdf5 .nxs .nc: CarlEgid's pylib/carlegid_arrays, h5py), MATLAB .mat
                   (scipy.io; v7.3 through h5py), Igor Pro .ibw / .pxp (igor2), Touchstone .sNp (scikit-rf), ROOT
                   .root (uproot: TTree branches and histograms)
  video_track      motion of ONE object in a video (OpenCV): by colour, or the brightest / darkest blob, frame by
                   frame; positions converted to metres with a scale (metres_per_pixel, or a reference segment);
                   velocities and accelerations by central differences; a NEW CSV t, x, y, vx, vy, ax, ay
  units_check      a conversion recomputed with pint (the independent check of CarlEgid's own units)
  constants_check  CODATA values from scipy.constants (the independent check of CarlEgid's table)
  cosmology_check  flat / curved Lambda-CDM distances and ages with astropy.cosmology (Tcmb0 = 0 to compare with
                   CarlEgid's matter + Lambda integrals, and with Tcmb0 = 2.7255 K for the full value)
Nothing is written outside the outputs folder; nothing replaces an existing file.
"""

from __future__ import annotations

import csv
import json
import math
import os
import re
import sys
from pathlib import Path

MARKER = "CARLEGID_PHYS_RESULT "
MAX_ARRAYS = 200
MAX_FRAMES = 20_000
PYLIB = Path(__file__).resolve().parent / "pylib"


def reply(payload: dict) -> None:
    print(MARKER + json.dumps(payload, ensure_ascii=False, default=_plain))


def _plain(value):
    try:
        import numpy as np

        if isinstance(value, np.generic):
            return value.item()
        if isinstance(value, np.ndarray):
            return value.tolist()
    except ImportError:
        pass
    return str(value)


def unique(folder: Path, stem: str, suffix: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^\w.-]+", "_", stem).strip("._")[:60] or "data"
    candidate = folder / f"{stem}{suffix}"
    number = 2
    while candidate.exists():
        candidate = folder / f"{stem}_{number}{suffix}"
        number += 1
    return candidate


class Missing(Exception):
    def __init__(self, module: str):
        super().__init__(module)
        self.module = module


def need(module: str):
    import importlib

    try:
        return importlib.import_module(module)
    except ImportError:
        raise Missing(module.split(".")[0]) from None


# --------------------------------------------------------------------------- #
# read_data
# --------------------------------------------------------------------------- #

def _summary(name: str, array) -> dict:
    np = need("numpy")
    data = np.asarray(array)
    row = {"name": name, "shape": list(data.shape), "dtype": str(data.dtype)}
    if data.dtype.kind in "biufc" and data.size:
        values = data.real.astype(float).ravel() if data.dtype.kind == "c" else data.astype(float).ravel()
        finite = values[np.isfinite(values)]
        if finite.size:
            row.update(min=float(finite.min()), max=float(finite.max()), mean=float(finite.mean()))
        row["first"] = values[:8].tolist()
    return row


def _arrays(path: Path) -> tuple[dict, list[str]]:
    """name -> numpy array (or nested dicts flattened), notes."""
    np = need("numpy")
    suffix = path.suffix.lower()
    notes = []
    if suffix == ".mat":
        try:
            sio = need("scipy.io")
            raw = sio.loadmat(str(path), squeeze_me=True, struct_as_record=False)
            arrays = {k: v for k, v in raw.items() if not k.startswith("__")}
            notes.append("MATLAB v4-v7 read with scipy.io.loadmat")
        except NotImplementedError:                                     # v7.3 = HDF5
            h5py = need("h5py")
            arrays = {}
            with h5py.File(path, "r") as handle:
                handle.visititems(lambda k, v: arrays.__setitem__(k, v[()]) if isinstance(v, h5py.Dataset) else None)
            notes.append("MATLAB v7.3 (HDF5) read with h5py: arrays are transposed with respect to MATLAB")
        flat = {}
        for key, value in arrays.items():
            if hasattr(value, "_fieldnames"):
                for field in value._fieldnames:
                    flat[f"{key}.{field}"] = getattr(value, field)
            else:
                flat[key] = value
        return flat, notes
    if suffix in (".ibw", ".pxp"):
        igor = need("igor2")
        from igor2 import binarywave, packed

        if suffix == ".ibw":
            wave = binarywave.load(str(path))["wave"]
            name = wave["wave_header"].get("bname", b"wave")
            name = name.decode(errors="replace") if isinstance(name, bytes) else str(name)
            notes.append(f"Igor binary wave read with igor2 {getattr(igor, '__version__', '')}")
            return {name or "wave": np.asarray(wave["wData"])}, notes
        records, _ = packed.load(str(path))
        arrays = {}
        for number, record in enumerate(records):
            wave = getattr(record, "wave", None)
            if isinstance(wave, dict) and "wave" in wave:
                header = wave["wave"]["wave_header"]
                name = header.get("bname", f"wave{number}".encode())
                name = name.decode(errors="replace") if isinstance(name, bytes) else str(name)
                arrays[name] = np.asarray(wave["wave"]["wData"])
        notes.append("Igor packed experiment: only the waves are read")
        return arrays, notes
    if re.fullmatch(r"\.s\d+p", suffix):
        rf = need("skrf")
        network = rf.Network(str(path))
        arrays = {"frequency_Hz": network.f}
        ports = network.nports
        for i in range(ports):
            for j in range(ports):
                arrays[f"S{i + 1}{j + 1}_dB"] = network.s_db[:, i, j]
                arrays[f"S{i + 1}{j + 1}_deg"] = network.s_deg[:, i, j]
        notes.append(f"Touchstone {ports}-port network, Z0 = {float(np.real(network.z0[0, 0])):g} ohm (scikit-rf)")
        return arrays, notes
    if suffix == ".root":
        uproot = need("uproot")
        arrays = {}
        with uproot.open(str(path)) as handle:
            for key, classname in handle.classnames().items():
                obj = handle[key]
                if classname.startswith("TTree"):
                    for branch in list(obj.keys())[:MAX_ARRAYS]:
                        try:
                            arrays[f"{key}/{branch}"] = obj[branch].array(library="np", entry_stop=1_000_000)
                        except Exception as exc:                       # jagged branches need awkward
                            notes.append(f"{key}/{branch}: not read as a flat array ({type(exc).__name__})")
                elif classname.startswith("TH1"):
                    values, edges = obj.to_numpy()
                    arrays[f"{key}/counts"] = values
                    arrays[f"{key}/bin_centres"] = (edges[1:] + edges[:-1]) / 2
        notes.append("ROOT file read with uproot")
        return arrays, notes
    # HDF5 / NeXus / netCDF: CarlEgid's own array reader (signature sniffing)
    sys.path.insert(0, str(PYLIB))
    try:
        import carlegid_arrays

        data = carlegid_arrays.load_arrays(str(path))
    except ImportError as exc:
        raise Missing(str(getattr(exc, "name", "") or "h5py").split(".")[0]) from None
    notes.append(f"{getattr(data, 'format', '') or 'HDF5 / netCDF'} read with CarlEgid's array reader")
    flat = {}

    def walk(prefix: str, value):
        if isinstance(value, dict):
            for k, v in value.items():
                walk(f"{prefix}/{k}" if prefix else str(k), v)
        else:
            flat[prefix] = value

    walk("", dict(data))
    return flat, notes


def read_data(args: dict, outputs: Path) -> dict:
    np = need("numpy")
    path = Path(args["path"])
    arrays, notes = _arrays(path)
    summary = [_summary(name, value) for name, value in list(arrays.items())[:MAX_ARRAYS]]
    files = []
    wanted = [str(n) for n in args.get("datasets") or []]
    if wanted:
        columns = []
        for name in wanted:
            if name not in arrays:
                raise ValueError(f"dataset {name!r} not found; available: {', '.join(list(arrays)[:40])}")
            column = np.asarray(arrays[name]).ravel()
            if column.dtype.kind == "c":
                column = np.abs(column)
            columns.append(column.astype(float))
        length = min(c.size for c in columns)
        target = unique(outputs, path.stem + "_data", ".csv")
        with open(target, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)                  # quoted: HDF5 / ROOT names may hold commas
            writer.writerow(wanted)
            for i in range(length):
                writer.writerow([repr(float(c[i])) for c in columns])
        files.append(str(target))
        if any(c.size != length for c in columns):
            notes.append(f"datasets of different lengths: cut to the shortest ({length})")
    return {"arrays": summary, "count": len(arrays), "notes": notes, "files": files}


# --------------------------------------------------------------------------- #
# video_track
# --------------------------------------------------------------------------- #

def video_track(args: dict, outputs: Path) -> dict:
    cv2 = need("cv2")
    np = need("numpy")
    path = Path(args["path"])
    capture = cv2.VideoCapture(str(path))
    if not capture.isOpened():
        raise ValueError(f"OpenCV cannot open {path.name}")
    fps = float(args.get("fps") or capture.get(cv2.CAP_PROP_FPS) or 0)
    if fps <= 0:
        raise ValueError("the frame rate is unknown: give fps")
    start, end = float(args.get("start_s") or 0), args.get("end_s")
    method = str(args.get("method") or "colour")
    colour = args.get("colour")
    tolerance = float(args.get("tolerance") or 40)
    roi = args.get("roi")                                  # [x, y, w, h]
    if method == "colour" and not colour:
        raise ValueError("method colour needs colour [r, g, b] of the object")
    capture.set(cv2.CAP_PROP_POS_MSEC, start * 1000)
    rows, frame_number = [], int(round(start * fps))
    width = height = 0
    while len(rows) < MAX_FRAMES:
        ok, frame = capture.read()
        if not ok:
            break
        t = frame_number / fps
        frame_number += 1
        if end is not None and t > float(end):
            break
        height, width = frame.shape[:2]
        x0 = y0 = 0
        if roi:
            x0, y0, w, h = (int(v) for v in roi)
            frame = frame[y0:y0 + h, x0:x0 + w]
        if method == "colour":
            bgr = np.array([colour[2], colour[1], colour[0]], float)
            mask = (np.sqrt(((frame.astype(float) - bgr) ** 2).sum(axis=2)) <= tolerance).astype(np.uint8)
        else:
            grey = cv2.GaussianBlur(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (9, 9), 0)
            level = np.percentile(grey, 99.5 if method == "bright" else 0.5)
            mask = (grey >= level).astype(np.uint8) if method == "bright" else (grey <= level).astype(np.uint8)
        count, labels, stats, centroids = cv2.connectedComponentsWithStats(mask, 8)
        if count <= 1:
            rows.append((t, math.nan, math.nan))
            continue
        biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        cx, cy = centroids[biggest]
        rows.append((t, float(cx + x0), float(cy + y0)))
    capture.release()
    if len(rows) < 3:
        raise ValueError("fewer than 3 frames read")
    data = np.array(rows)
    found = np.isfinite(data[:, 1])
    if found.sum() < 3:
        raise ValueError("the object was not found in the frames: check the colour / method / roi")
    scale = args.get("metres_per_pixel")
    reference = args.get("reference")                      # {"points": [[x1, y1], [x2, y2]], "length_m": L}
    if scale is None and reference:
        (a, b), (c, d) = reference["points"][:2]
        scale = float(reference["length_m"]) / math.hypot(c - a, d - b)
    unit = "m" if scale else "px"
    k = float(scale or 1.0)
    t = data[found, 0]
    x = (data[found, 1]) * k
    y = (height - data[found, 2]) * k                       # y up, origin at the bottom of the frame
    vx, vy = np.gradient(x, t), np.gradient(y, t)
    ax, ay = np.gradient(vx, t), np.gradient(vy, t)
    target = unique(outputs, path.stem + "_track", ".csv")
    with open(target, "w", encoding="utf-8") as handle:
        handle.write(f"t_s,x_{unit},y_{unit},vx_{unit}_s,vy_{unit}_s,ax_{unit}_s2,ay_{unit}_s2\n")
        for row in zip(t, x, y, vx, vy, ax, ay):
            handle.write(",".join(f"{v:.9g}" for v in row) + "\n")
    notes = ["y points up, origin at the bottom-left of the frame", "derivatives by central differences amplify "
             "noise: fit x(t), y(t) (e.g. a parabola for a projectile) instead of reading accelerations directly"]
    if not scale:
        notes.append("no scale given: positions in pixels (give metres_per_pixel or a reference of known length)")
    return {"fps": fps, "frames": int(len(rows)), "found": int(found.sum()), "unit": unit, "frame_size": [width,
                                                                                                         height],
            "t_first": float(t[0]), "t_last": float(t[-1]), "x_first": float(x[0]), "y_first": float(y[0]),
            "mean_ay": float(np.nanmean(ay)), "files": [str(target)], "notes": notes, "program": "OpenCV " +
            cv2.__version__}


# --------------------------------------------------------------------------- #
# Checks with the reference libraries
# --------------------------------------------------------------------------- #

def units_check(args: dict) -> dict:
    pint = need("pint")
    registry = pint.UnitRegistry()
    source = str(args["from"]).replace("µ", "u").replace("°C", "degC").replace("°F", "degF").replace("Ω", "ohm")
    target = str(args["to"]).replace("µ", "u").replace("°C", "degC").replace("°F", "degF").replace("Ω", "ohm")
    quantity = registry.Quantity(float(args["value"]), source).to(target)
    return {"result": float(quantity.magnitude), "program": f"pint {pint.__version__}"}


def constants_check(args: dict) -> dict:
    constants = need("scipy.constants")
    import scipy

    rows = {}
    for key, name in (args.get("names") or {}).items():
        if name in constants.physical_constants:
            value, unit, uncertainty = constants.physical_constants[name]
            rows[key] = {"value": value, "unit": unit, "uncertainty": uncertainty}
    return {"constants": rows, "program": f"scipy {scipy.__version__} (scipy.constants)"}


def cosmology_check(args: dict) -> dict:
    need("astropy")
    import astropy
    from astropy.cosmology import LambdaCDM

    z = float(args["z"])
    h0, om, ode = float(args["H0"]), float(args["Om0"]), float(args["Ode0"])
    rows = {}
    for label, tcmb in (("matter_lambda_only", 0.0), ("with_radiation", 2.7255)):
        model = LambdaCDM(H0=h0, Om0=om, Ode0=ode, Tcmb0=tcmb)
        rows[label] = {"comoving_distance_Mpc": float(model.comoving_distance(z).value),
                       "luminosity_distance_Mpc": float(model.luminosity_distance(z).value),
                       "angular_diameter_distance_Mpc": float(model.angular_diameter_distance(z).value),
                       "lookback_time_Gyr": float(model.lookback_time(z).value),
                       "age_at_z_Gyr": float(model.age(z).value), "age_now_Gyr": float(model.age(0).value)}
    return {**rows, "program": f"astropy {astropy.__version__} (astropy.cosmology.LambdaCDM)"}


OPERATIONS = {"read_data": read_data, "video_track": video_track, "units_check": units_check,
              "constants_check": constants_check, "cosmology_check": cosmology_check}


def main() -> None:
    try:
        request = json.loads(sys.argv[1])
    except (IndexError, ValueError):
        reply({"ok": False, "error": "no request"})
        return
    operation = request.get("operation")
    args = request.get("args") or {}
    outputs = Path(request.get("outputs") or os.getcwd())
    function = OPERATIONS.get(operation)
    if function is None:
        reply({"ok": False, "error": f"unknown operation {operation!r}"})
        return
    try:
        result = function(args, outputs) if operation in ("read_data", "video_track") else function(args)
    except Missing as missing:
        reply({"ok": False, "missing": missing.module, "error": f"{missing.module} is not installed"})
        return
    except Exception as exc:                                     # the message goes back to the model
        reply({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        return
    files = result.pop("files", []) if isinstance(result, dict) else []
    notes = result.pop("notes", []) if isinstance(result, dict) else []
    reply({"ok": True, "result": result, "files": files, "notes": notes})


if __name__ == "__main__":
    main()
