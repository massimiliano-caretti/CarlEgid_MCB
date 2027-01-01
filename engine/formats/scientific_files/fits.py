"""
FITS files (plain or gzip): every HDU, read with CarlEgid's own parser of the 2880-byte header blocks (80-character
cards), so no library is needed to describe them:

  HDU list      kind (primary / IMAGE / BINTABLE / TABLE, tile-compressed images), shape and data type, EXTNAME,
                the key cards (OBJECT, TELESCOP, INSTRUME, DATE-OBS, EXPTIME, FILTER, BUNIT, RA / DEC...), whether a
                celestial / spectral WCS is present (CTYPEn, CRVALn, CDELTn / CDi_j / PCi_j)
  tables        rows, columns with their format and unit (TTYPEn, TFORMn, TUNITn)
  image preview the first 2-D image (a cube: its first plane) memory-mapped (a .gz: read when small enough),
                sub-sampled with a stride to the preview size, stretched with zscale (the IRAF algorithm: a line fit
                to the sorted sample with iterative rejection, as astropy's ZScaleInterval), drawn with the origin at
                the bottom left as astronomers display it
  1-D spectra   a 1-D image with its linear spectral WCS (CRVAL1 + (i + 1 - CRPIX1) x CDELT1, CUNIT1), or a table
                with wavelength / frequency and flux columns (SDSS loglam too): drawn as a line plot
Tile-compressed images (ZIMAGE) are drawn only through astropy when it is installed. The data part of each HDU is
skipped by its size computed from the header (BITPIX, NAXISn, PCOUNT, GCOUNT); counts and sizes are bounded.
"""

from __future__ import annotations

import gzip
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from engine.formats.scientific_files import ScienceError
from engine.formats.scientific_files.textio import human_bytes

BLOCK = 2880
CARD = 80
MAX_HEADER_BLOCKS = 2000                  # 5.7 MB of header cards per HDU at most
MAX_HDUS = 500
MAX_GZIP_PREVIEW_BYTES = 512 * 1024 * 1024
MAX_TABLE_BYTES = 128 * 1024 * 1024       # a table read whole for a spectrum
KEY_CARDS = ("OBJECT", "TELESCOP", "INSTRUME", "DATE-OBS", "EXPTIME", "FILTER", "BUNIT", "RA", "DEC", "EQUINOX",
             "RADESYS", "AIRMASS", "ORIGIN", "SPECSYS")
BITPIX_TYPES = {8: "u1", 16: ">i2", 32: ">i4", 64: ">i8", -32: ">f4", -64: ">f8"}
TFORM_TYPES = {"L": ("u1", 1), "B": ("u1", 1), "I": (">i2", 2), "J": (">i4", 4), "K": (">i8", 8), "A": ("S", 1),
               "E": (">f4", 4), "D": (">f8", 8), "C": (">c8", 8), "M": (">c16", 16), "P": (">i4", 8),
               "Q": (">i8", 16)}
WAVE_COLUMNS = ("wavelength", "wave", "lambda", "loglam", "wavelen", "freq", "frequency", "energy", "spectral_axis")
FLUX_COLUMNS = ("flux", "intensity", "counts", "spec", "fnu", "flam", "data")


@dataclass
class HDU:
    index: int
    cards: dict = field(default_factory=dict)
    header_offset: int = 0
    data_offset: int = 0
    data_size: int = 0

    @property
    def kind(self) -> str:
        if self.index == 0:
            return "PRIMARY"
        kind = str(self.cards.get("XTENSION", "?")).strip()
        if kind == "BINTABLE" and self.cards.get("ZIMAGE") is True:
            return "COMPRESSED_IMAGE"
        return kind

    @property
    def naxes(self) -> list[int]:
        return [card_int(self.cards, f"NAXIS{i}") for i in range(1, min(999, card_int(self.cards, "NAXIS")) + 1)]


def card_int(cards: dict, key: str, default: int = 0) -> int:
    """An integer card; the default when it is missing or not an integer (a damaged header is described, not fatal)."""
    value = cards.get(key, default)
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return default


def parse_value(text: str):
    text = text.strip()
    if text.startswith("'"):
        match = re.match(r"'((?:[^']|'')*)'", text)
        return match.group(1).replace("''", "'").rstrip() if match else text.strip("'")
    value = text.split("/", 1)[0].strip()
    if value == "T":
        return True
    if value == "F":
        return False
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value.replace("D", "E").replace("d", "e"))
    except ValueError:
        return value


def _read_header(handle, start: int) -> tuple[dict, int]:
    """(cards, offset of the data) of the header starting at `start` (handle positioned there)."""
    cards: dict = {}
    for number in range(MAX_HEADER_BLOCKS):
        block = handle.read(BLOCK)
        if len(block) < BLOCK:
            if number == 0 and not block:
                raise EOFError
            raise ScienceError("FITS header truncated (a 2880-byte block expected)")
        for at in range(0, BLOCK, CARD):
            card = block[at:at + CARD].decode("ascii", errors="replace")
            keyword = card[:8].strip()
            if keyword == "END":
                return cards, start + (number + 1) * BLOCK
            if card[8:10] == "= " and keyword and keyword not in cards:
                cards[keyword] = parse_value(card[10:])
            elif keyword in ("COMMENT", "HISTORY"):
                cards[f"_{keyword}"] = cards.get(f"_{keyword}", 0) + 1
    raise ScienceError(f"FITS header longer than {MAX_HEADER_BLOCKS} blocks refused")


def data_size(cards: dict, primary: bool) -> int:
    """Bytes of the data part (never negative: a hostile PCOUNT / GCOUNT cannot move the next header backwards)."""
    bitpix = abs(card_int(cards, "BITPIX", 8) or 8)
    naxis = min(999, card_int(cards, "NAXIS"))
    if naxis <= 0:
        return 0
    axes = [card_int(cards, f"NAXIS{i}") for i in range(1, naxis + 1)]
    groups = primary and cards.get("GROUPS") is True and axes and axes[0] == 0
    count = 1
    for value in (axes[1:] if groups else axes):
        count *= max(0, value)
    pcount = max(0, card_int(cards, "PCOUNT"))
    gcount = max(1, card_int(cards, "GCOUNT", 1))
    return bitpix // 8 * gcount * (pcount + count)


def _open(path: Path):
    with open(path, "rb") as probe:
        gz = probe.read(2) == b"\x1f\x8b"
    return (gzip.open(path, "rb") if gz else open(path, "rb")), gz


def read_hdus(path: Path, max_skip_gzip: int = MAX_GZIP_PREVIEW_BYTES * 4) -> tuple[list[HDU], bool, str]:
    """(the HDUs, gzip-compressed, note on HDUs not read)."""
    hdus: list[HDU] = []
    handle, gz = _open(path)
    note = ""
    try:
        offset = 0
        while len(hdus) < MAX_HDUS:
            try:
                handle.seek(offset)
                cards, data_offset = _read_header(handle, offset)
            except EOFError:
                break
            except ScienceError:
                if not hdus:
                    raise
                # bytes after the last HDU too short for a header: the HDUs read stand (review 2026-10-29)
                note = "(trailing bytes after the last HDU ignored: not a complete header)"
                break
            if not hdus and "SIMPLE" not in cards:
                raise ScienceError("not a FITS file (SIMPLE card missing)")
            hdu = HDU(len(hdus), cards, offset, data_offset, data_size(cards, not hdus))
            hdus.append(hdu)
            offset = data_offset + -(-hdu.data_size // BLOCK) * BLOCK
            if gz and offset > max_skip_gzip:
                note = "(further HDUs not listed: a large gzip-compressed file is not decompressed past this point)"
                break
            if not gz and offset >= path.stat().st_size:
                break
        else:
            note = f"(only the first {MAX_HDUS} HDUs listed)"
    finally:
        handle.close()
    return hdus, gz, note


# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #

def _scaled(array: np.ndarray, cards: dict, prefix: str = "B") -> np.ndarray:
    scale = cards.get(f"{prefix}SCALE", 1.0)
    zero = cards.get(f"{prefix}ZERO", 0.0)
    array = array.astype(np.float64)
    if isinstance(scale, (int, float)) and scale != 1:
        array = array * float(scale)
    if isinstance(zero, (int, float)) and zero != 0:
        array = array + float(zero)
    return array


def image_plane(path: Path, hdu: HDU, gz: bool, max_side: int) -> np.ndarray | None:
    """The first 2-D plane of an image HDU, sub-sampled to about max_side pixels on the longer side (float64)."""
    axes = hdu.naxes
    dtype = BITPIX_TYPES.get(card_int(hdu.cards, "BITPIX"))
    if dtype is None or len(axes) < 2 or axes[0] < 2 or axes[1] < 2:
        return None
    width, height = axes[0], axes[1]
    item = np.dtype(dtype).itemsize
    if gz:
        size = width * height * item
        if size > MAX_GZIP_PREVIEW_BYTES:
            return None
        with gzip.open(path, "rb") as handle:
            handle.seek(hdu.data_offset)
            raw = handle.read(size)
        if len(raw) < size:
            raise ScienceError("FITS image data truncated")
        plane = np.frombuffer(raw, dtype=dtype).reshape(height, width)
    else:
        if hdu.data_offset + width * height * item > path.stat().st_size:
            raise ScienceError("FITS image data truncated")
        plane = np.memmap(path, dtype=dtype, mode="r", offset=hdu.data_offset, shape=(height, width))
    stride = max(1, -(-max(width, height) // max(1, max_side)))
    sampled = np.array(plane[::stride, ::stride])
    raw_blank = hdu.cards.get("BLANK")
    result = _scaled(sampled, hdu.cards)
    if raw_blank is not None and dtype in (">i2", ">i4", ">i8", "u1"):
        result[sampled == int(raw_blank)] = np.nan
    return result


def zscale(values: np.ndarray, samples: int = 1000, contrast: float = 0.25, max_reject: float = 0.5,
           min_pixels: int = 5, krej: float = 2.5, max_iterations: int = 5) -> tuple[float, float]:
    """IRAF zscale limits of an image (the algorithm of astropy.visualization.ZScaleInterval)."""
    data = values[np.isfinite(values)].ravel()
    if data.size == 0:
        return 0.0, 1.0
    stride = max(1, data.size // samples)
    sample = np.sort(data[::stride][:samples])
    npix = sample.size
    vmin, vmax = float(sample[0]), float(sample[-1])
    minpix = max(min_pixels, int(npix * max_reject))
    x = np.arange(npix)
    good, last_good = npix, npix + 1
    bad = np.zeros(npix, dtype=bool)
    grow = max(1, int(npix * 0.01))
    kernel = np.ones(grow, dtype=bool)
    fit = (0.0, float(sample[npix // 2]))
    for _ in range(max_iterations):
        if good >= last_good or good < minpix:
            break
        fit = np.polyfit(x[~bad], sample[~bad], 1)
        flat = sample - np.polyval(fit, x)
        threshold = krej * flat[~bad].std()
        bad = bad | (flat < -threshold) | (flat > threshold)
        bad = np.convolve(bad, kernel, mode="same").astype(bool)
        last_good, good = good, int((~bad).sum())
    if good >= minpix:
        slope = fit[0] / contrast if contrast > 0 else fit[0]
        center = (npix - 1) // 2
        median = float(np.median(sample))
        vmin = max(vmin, median - (center - 1) * slope)
        vmax = min(vmax, median + (npix - center) * slope)
    if vmax <= vmin:
        vmin, vmax = float(sample[0]), float(sample[-1]) if sample[-1] > sample[0] else float(sample[0]) + 1
    return float(vmin), float(vmax)


def stretch(plane: np.ndarray) -> np.ndarray:
    low, high = zscale(plane)
    scaled = (np.nan_to_num(plane, nan=low) - low) / (high - low)
    return (np.clip(scaled, 0, 1) * 255).astype(np.uint8)[::-1]          # origin at the bottom left


def _table_dtype(hdu: HDU) -> tuple[np.dtype, list[str]]:
    names, formats = [], []
    for i in range(1, card_int(hdu.cards, "TFIELDS") + 1):
        form = str(hdu.cards.get(f"TFORM{i}", "")).strip()
        match = re.match(r"(\d*)([LXBIJKAEDCMPQ])", form)
        if not match:
            raise ScienceError(f"unknown table format {form!r}")
        repeat = int(match.group(1) or 1)
        code = match.group(2)
        name = str(hdu.cards.get(f"TTYPE{i}", f"col{i}")) or f"col{i}"
        while name in names:
            name += "_"
        names.append(name)
        if code == "X":
            formats.append(("u1", (-(-repeat // 8),)))
        elif code == "A":
            formats.append((f"S{repeat}", ()))
        elif code in "PQ":
            formats.append((TFORM_TYPES[code][0], (2,)))
        else:
            formats.append((TFORM_TYPES[code][0], (repeat,) if repeat != 1 else ()))
    dtype = np.dtype([(n, f, s) if s else (n, f) for n, (f, s) in zip(names, formats)])
    return dtype, names


def table_rows(path: Path, hdu: HDU, gz: bool) -> np.ndarray | None:
    if hdu.kind != "BINTABLE":
        return None
    width, rows = (hdu.naxes + [0, 0])[:2]
    size = width * rows
    if size == 0 or size > MAX_TABLE_BYTES:
        return None
    dtype, _ = _table_dtype(hdu)
    if dtype.itemsize != width:
        return None
    handle, _ = _open(path)
    try:
        handle.seek(hdu.data_offset)
        raw = handle.read(size)
    finally:
        handle.close()
    if len(raw) < size:
        raise ScienceError("FITS table data truncated")
    return np.frombuffer(raw, dtype=dtype, count=rows)


def _spectrum_from_table(path: Path, hdu: HDU, gz: bool) -> tuple[np.ndarray, np.ndarray, str, str] | None:
    columns = {str(hdu.cards.get(f"TTYPE{i}", "")).lower(): i for i in range(1, card_int(hdu.cards, "TFIELDS") + 1)}
    wave = next((c for c in WAVE_COLUMNS if c in columns), None)
    flux = next((c for c in FLUX_COLUMNS if c in columns), None)
    if wave is None or flux is None:
        return None
    rows = table_rows(path, hdu, gz)
    if rows is None:
        return None
    names = rows.dtype.names
    x = np.asarray(rows[names[columns[wave] - 1]], dtype=float).ravel()
    y = np.asarray(rows[names[columns[flux] - 1]], dtype=float).ravel()
    if x.size != y.size or x.size < 2:
        return None
    unit_x = str(hdu.cards.get(f"TUNIT{columns[wave]}", "") or "")
    if wave == "loglam":
        x, unit_x = 10 ** x, unit_x or "Angstrom"
    return x, y, f"{wave} {unit_x}".strip(), f"{flux} {hdu.cards.get(f'TUNIT{columns[flux]}', '') or ''}".strip()


def _spectrum_from_image(path: Path, hdu: HDU, gz: bool) -> tuple[np.ndarray, np.ndarray, str, str] | None:
    axes = hdu.naxes
    if not axes or axes[0] < 2 or any(a != 1 for a in axes[1:]):
        return None
    dtype = BITPIX_TYPES.get(card_int(hdu.cards, "BITPIX"))
    if dtype is None:
        return None
    count = axes[0]
    if count * np.dtype(dtype).itemsize > MAX_TABLE_BYTES:
        return None                                 # a 1-D "image" of gigabytes is not drawn as a spectrum
    handle, _ = _open(path)
    try:
        handle.seek(hdu.data_offset)
        raw = handle.read(count * np.dtype(dtype).itemsize)
    finally:
        handle.close()
    y = _scaled(np.frombuffer(raw, dtype=dtype, count=len(raw) // np.dtype(dtype).itemsize), hdu.cards)
    cards = hdu.cards
    delta = cards.get("CDELT1", cards.get("CD1_1", 1.0))
    start = cards.get("CRVAL1", 1.0)
    ref = cards.get("CRPIX1", 1.0)
    x = float(start) + (np.arange(y.size) + 1 - float(ref)) * float(delta)
    if str(cards.get("CTYPE1", "")).upper().startswith("LOG") or cards.get("DC-FLAG") == 1:
        x = 10 ** x
    label = f"{cards.get('CTYPE1', 'wavelength')} {cards.get('CUNIT1', '')}".strip()
    return x, y, label, f"{cards.get('BUNIT', 'flux')}"


def _compressed_plane(path: Path, index: int, max_side: int) -> np.ndarray | None:
    try:
        from astropy.io import fits as astrofits  # type: ignore
    except ImportError:
        return None
    with astrofits.open(path, memmap=True, lazy_load_hdus=True) as hdul:
        data = hdul[index].data
        if data is None or data.ndim < 2:
            return None
        while data.ndim > 2:
            data = data[0]
        stride = max(1, -(-max(data.shape) // max(1, max_side)))
        return np.asarray(data[::stride, ::stride], dtype=float)


# --------------------------------------------------------------------------- #
# Description
# --------------------------------------------------------------------------- #

def _wcs(cards: dict) -> str:
    types = [str(cards.get(f"CTYPE{i}", "")).strip() for i in range(1, min(999, card_int(cards, "NAXIS")) + 1)]
    types = [t for t in types if t]
    if not types and "ZNAXIS" in cards:
        types = [str(cards.get(f"CTYPE{i}", "")).strip() for i in (1, 2, 3) if cards.get(f"CTYPE{i}")]
    if not types:
        return "no WCS"
    celestial = any(t.startswith(("RA--", "DEC-", "GLON", "GLAT", "ELON", "ELAT")) for t in types)
    return f"WCS {'celestial ' if celestial else ''}({', '.join(types)})"


def _hdu_line(hdu: HDU) -> str:
    cards = hdu.cards
    name = cards.get("EXTNAME")
    head = f"HDU {hdu.index} {hdu.kind}" + (f" '{name}'" if name else "")
    if hdu.kind in ("PRIMARY", "IMAGE"):
        axes = hdu.naxes
        if not axes or hdu.data_size == 0:
            body = "no data"
        else:
            body = f"image {' x '.join(str(a) for a in axes)}, BITPIX {cards.get('BITPIX')}"
            body += f", {_wcs(cards)}"
    elif hdu.kind == "COMPRESSED_IMAGE":
        axes = [card_int(cards, f"ZNAXIS{i}") for i in range(1, min(999, card_int(cards, "ZNAXIS")) + 1)]
        body = (f"tile-compressed image {' x '.join(str(a) for a in axes)} ({cards.get('ZCMPTYPE', '?')}), "
                f"BITPIX {cards.get('ZBITPIX')}, {_wcs(cards)}")
    elif hdu.kind in ("BINTABLE", "TABLE"):
        rows = (hdu.naxes + [0, 0])[1]
        columns = []
        for i in range(1, card_int(cards, "TFIELDS") + 1):
            unit = cards.get(f"TUNIT{i}")
            columns.append(f"{cards.get(f'TTYPE{i}', f'col{i}')} [{cards.get(f'TFORM{i}', '?')}"
                           + (f", {unit}" if unit else "") + "]")
        shown = ", ".join(columns[:40]) + (f", ... {len(columns) - 40} more" if len(columns) > 40 else "")
        body = f"table {rows:,} rows x {len(columns)} columns: {shown}"
    else:
        body = f"{hdu.data_size:,} bytes of data"
    keys = [f"{k}={cards[k]}" for k in KEY_CARDS if k in cards and cards[k] not in ("", None)]
    return f"{head}: {body}" + (f"\n  {'; '.join(keys)}" if keys else "")


def describe(path: Path, outputs: Path | None, preview_px: int = 1200) -> tuple[str, list[Path]]:
    from engine.formats.scientific_files.plot import line_plot, save_image, unique_output

    hdus, gz, note = read_hdus(path)
    lines = [f"FITS file {path.name} ({human_bytes(path.stat().st_size)}{', gzip' if gz else ''}): {len(hdus)} HDUs"]
    lines += [_hdu_line(h) for h in hdus]
    if note:
        lines.append(note)
    files: list[Path] = []
    if outputs is None:
        return "\n".join(lines), files
    stem = re.sub(r"\.(fits?|fts|fz)(\.gz)?$", "", path.name, flags=re.IGNORECASE)
    for hdu in hdus:                                   # the first 2-D image
        try:
            if hdu.kind in ("PRIMARY", "IMAGE") and len([a for a in hdu.naxes if a > 1]) >= 2:
                plane = image_plane(path, hdu, gz, preview_px)
            elif hdu.kind == "COMPRESSED_IMAGE":
                plane = _compressed_plane(path, hdu.index, preview_px)
                if plane is None:
                    lines.append(f"(HDU {hdu.index}: tile-compressed image not drawn: astropy is not installed)")
                    continue
            else:
                continue
        except (ScienceError, OSError, ValueError, MemoryError) as exc:
            lines.append(f"(HDU {hdu.index}: image not drawn: {exc})")
            continue
        if plane is None:
            lines.append(f"(HDU {hdu.index}: image not drawn: not a 2-D plane, or too large to decompress for a preview)")
            break
        low, high = zscale(plane)
        target = save_image(stretch(plane), unique_output(outputs, f"{stem}_hdu{hdu.index}", ".png"), preview_px)
        files.append(target)
        lines.append(f"Image preview of HDU {hdu.index} (zscale {low:.4g} .. {high:.4g}, origin bottom left): {target}")
        break
    for hdu in hdus:                                   # the first 1-D spectrum
        try:
            spectrum = (_spectrum_from_image(path, hdu, gz) if hdu.kind in ("PRIMARY", "IMAGE")
                        else _spectrum_from_table(path, hdu, gz) if hdu.kind == "BINTABLE" else None)
        except (ScienceError, OSError, ValueError, MemoryError) as exc:
            lines.append(f"(HDU {hdu.index}: spectrum not read: {exc})")
            continue
        if spectrum is None or not np.isfinite(spectrum[0]).any():
            continue
        x, y, xlabel, ylabel = spectrum
        target = line_plot(x, y, unique_output(outputs, f"{stem}_spectrum", ".png"),
                           title=f"{path.name} HDU {hdu.index}", xlabel=xlabel, ylabel=ylabel)
        files.append(target)
        finite = np.isfinite(x)
        lines.append(f"Spectrum in HDU {hdu.index}: {y.size:,} points, {xlabel} {np.nanmin(x[finite]):.6g} .. "
                     f"{np.nanmax(x[finite]):.6g}; plot: {target}")
        break
    return "\n".join(lines), files


def short_description(path: Path) -> str:
    hdus, gz, _ = read_hdus(path)
    primary = hdus[0].cards if hdus else {}
    kinds = []
    for hdu in hdus[:6]:
        if hdu.kind in ("PRIMARY", "IMAGE") and hdu.data_size:
            kinds.append("image " + "x".join(str(a) for a in hdu.naxes))
        elif hdu.kind in ("BINTABLE", "TABLE"):
            kinds.append(f"table {(hdu.naxes + [0, 0])[1]:,} rows")
        elif hdu.kind == "COMPRESSED_IMAGE":
            kinds.append("compressed image")
    who = ", ".join(str(primary[k]) for k in ("OBJECT", "TELESCOP", "INSTRUME") if primary.get(k))
    return f"FITS: {len(hdus)} HDUs" + (f" ({'; '.join(kinds)})" if kinds else "") + (f", {who}" if who else "")
