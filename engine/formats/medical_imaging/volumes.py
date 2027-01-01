"""
Research volumes: NIfTI-1 / NIfTI-2 (.nii, .nii.gz, .hdr/.img pairs) and Analyze 7.5 through nibabel; NRRD
(.nrrd, .nhdr with a detached data file) and MetaImage (.mha, .mhd + .raw / .zraw) with own readers.

read_volume(path, budget) -> (Volume, header lines). The header is read first and the size of the data checked
against the memory budget BEFORE anything is decompressed or loaded; a volume above the budget is read with a stride
(every n-th voxel on each spatial axis). Detached data files (NRRD "data file:", MetaImage ElementDataFile) must be
in the header's folder or below it; LIST / pattern data files are refused. Compressed data (gzip, bzip2, zlib) is
decompressed in a bounded way (at most the expected number of bytes).

Orientation: NIfTI's sform (else qform, else the pixdim diagonal), NRRD's "space directions" + "space origin"
(space RAS / LPS / LAS... converted to RAS), MetaImage's TransformMatrix + Offset (ITK: LPS). nibabel gives the
axis codes (Volume.orientation).
"""

from __future__ import annotations

import bz2
import zlib
from pathlib import Path

import numpy as np

from engine.formats.medical_imaging import MedImagingError
from engine.formats.medical_imaging.detect import compound_suffix
from engine.formats.medical_imaging.volume import LPS_TO_RAS, Volume, stride_for
from engine.formats.common.budget import check_size

MAX_HEADER_BYTES = 1024 * 1024
NRRD_TYPES = {
    "signed char": "i1", "int8": "i1", "int8_t": "i1", "uchar": "u1", "unsigned char": "u1", "uint8": "u1",
    "uint8_t": "u1", "short": "i2", "short int": "i2", "signed short": "i2", "signed short int": "i2", "int16": "i2",
    "int16_t": "i2", "ushort": "u2", "unsigned short": "u2", "unsigned short int": "u2", "uint16": "u2",
    "uint16_t": "u2", "int": "i4", "signed int": "i4", "int32": "i4", "int32_t": "i4", "uint": "u4",
    "unsigned int": "u4", "uint32": "u4", "uint32_t": "u4", "longlong": "i8", "long long": "i8",
    "long long int": "i8", "signed long long": "i8", "signed long long int": "i8", "int64": "i8", "int64_t": "i8",
    "ulonglong": "u8", "unsigned long long": "u8", "unsigned long long int": "u8", "uint64": "u8", "uint64_t": "u8",
    "float": "f4", "double": "f8",
}
MET_TYPES = {"MET_CHAR": "i1", "MET_UCHAR": "u1", "MET_SHORT": "i2", "MET_USHORT": "u2", "MET_INT": "i4",
             "MET_UINT": "u4", "MET_LONG": "i4", "MET_ULONG": "u4", "MET_LONG_LONG": "i8", "MET_ULONG_LONG": "u8",
             "MET_FLOAT": "f4", "MET_DOUBLE": "f8"}
NRRD_SPACES = {  # space name -> signs that turn its axes into RAS
    "right-anterior-superior": (1, 1, 1), "ras": (1, 1, 1), "left-posterior-superior": (-1, -1, 1), "lps": (-1, -1, 1),
    "left-anterior-superior": (-1, 1, 1), "las": (-1, 1, 1), "scanner-xyz": (1, 1, 1), "3d-right-handed": (1, 1, 1),
}


def format_name(path: Path) -> str:
    suffix = compound_suffix(path)
    return {".nii": "NIfTI", ".nii.gz": "NIfTI (gzip)", ".nrrd": "NRRD", ".nhdr": "NRRD (detached header)",
            ".mha": "MetaImage", ".mhd": "MetaImage (detached data)", ".hdr": "Analyze / NIfTI pair",
            ".img": "Analyze / NIfTI pair"}.get(suffix, suffix)


def read_volume(path: Path, budget: int, max_bytes: int) -> tuple[Volume, list[str]]:
    path = Path(path)
    check_size(path, max_bytes, MedImagingError, "{name} is above medimaging.max_file_mb")
    suffix = compound_suffix(path)
    if suffix in (".nrrd", ".nhdr"):
        return read_nrrd(path, budget, max_bytes)
    if suffix in (".mha", ".mhd"):
        return read_metaimage(path, budget, max_bytes)
    return read_nibabel(path, budget)


# --------------------------------------------------------------------------- #
# NIfTI / Analyze (nibabel)
# --------------------------------------------------------------------------- #

NIFTI_UNITS = {0: "unknown", 1: "m", 2: "mm", 3: "micron", 8: "s", 16: "ms", 24: "us", 32: "Hz", 40: "ppm", 48: "rad/s"}


def read_nibabel(path: Path, budget: int) -> tuple[Volume, list[str]]:
    import nibabel

    if compound_suffix(path) == ".img":
        path = path.with_suffix(".hdr")
    try:
        image = nibabel.load(str(path))
    except Exception as exc:
        raise MedImagingError(f"{path.name} could not be read by nibabel: {exc}") from exc
    header = image.header
    if type(image).__name__.startswith("Cifti") or not hasattr(header, "get_data_dtype"):
        # a .dconn / .dtseries .nii (HCP): a matrix over brain surfaces and parcels, with no voxel grid (T43: it
        # failed with an AttributeError)
        raise MedImagingError(f"{path.name} is CIFTI-2 (a matrix over brain surfaces / parcels, not a voxel volume): "
                              "not shown as an image")
    shape = tuple(int(s) for s in image.shape)
    if len(shape) < 2:
        raise MedImagingError("fewer than two dimensions: not an image")
    kind = type(image).__name__.replace("Image", "")              # Nifti1, Nifti2, Nifti1Pair, Analyze, Spm2Analyze...
    version = {"Nifti1": "NIfTI-1", "Nifti2": "NIfTI-2", "Nifti1Pair": "NIfTI-1 pair (.hdr/.img)",
               "Nifti2Pair": "NIfTI-2 pair", "Analyze": "Analyze 7.5", "Spm2Analyze": "Analyze 7.5 (SPM2)",
               "Spm99Analyze": "Analyze 7.5 (SPM99)"}.get(kind, kind)
    lines = [f"Format {version}, data type {header.get_data_dtype()}, dimensions {' x '.join(map(str, shape))}"]
    zooms = [float(z) for z in header.get_zooms()]
    try:
        space_unit, time_unit = header.get_xyzt_units()
    except Exception:
        space_unit, time_unit = "unknown", "unknown"
    lines.append("Voxel size " + " x ".join(f"{z:.4g}" for z in zooms[:3]) + f" {space_unit}"
                 + (f", time step {zooms[3]:.4g} {time_unit}" if len(zooms) > 3 else ""))
    if hasattr(header, "get_sform"):
        sform_code, qform_code = int(header["sform_code"]), int(header["qform_code"])
        lines.append(f"sform code {sform_code}, qform code {qform_code}"
                     + (" (no orientation stored: the voxel grid is shown as is)" if not sform_code and not qform_code else ""))
        description = header["descrip"].tobytes().split(b"\0")[0].decode("latin-1", "replace").strip() \
            if "descrip" in header else ""
        if description:
            lines.append(f"Description: {description[:80]}")
        try:
            intent = header.get_intent()[0]
            if intent and intent != "none":
                lines.append(f"Intent: {intent}")
        except Exception:
            pass
        slope, intercept = header.get_slope_inter()
        if slope not in (None, 1.0) or intercept not in (None, 0.0):
            lines.append(f"Scaling: value x {slope} + {intercept}")
    stride = stride_for(shape, budget)
    try:
        if stride == 1:
            data = np.asanyarray(image.dataobj)
        else:
            index = (slice(None, None, stride),) * 3 + (slice(None),) * (len(shape) - 3)
            data = np.asanyarray(image.dataobj[index[:len(shape)]])
    except Exception as exc:
        raise MedImagingError(f"the data of {path.name} could not be read: {exc}") from exc
    if data.ndim == 2:
        data = data[:, :, None]
    if data.ndim > 4:
        data = data.reshape(data.shape[:4] + (-1,))[..., 0]
        lines.append("more than four dimensions: the first element of the extra ones is shown")
    affine = np.array(image.affine, dtype=float)
    if stride > 1:
        affine[:3, :3] = affine[:3, :3] * stride
    if np.issubdtype(data.dtype, np.complexfloating):
        data = np.abs(data)
        lines.append("complex data: the magnitude is shown")
    volume = Volume(_as_float_if_scaled(data), affine, stride=stride)
    return volume, lines


def _as_float_if_scaled(data: np.ndarray) -> np.ndarray:
    return data if data.dtype.kind in "iuf" else data.astype(np.float32)


# --------------------------------------------------------------------------- #
# NRRD
# --------------------------------------------------------------------------- #

def _read_header(path: Path, magic: bytes | None) -> tuple[list[str], int]:
    """The header lines and the offset of the data that follows them (the first empty line ends the header)."""
    with open(path, "rb") as handle:
        head = handle.read(MAX_HEADER_BYTES)
    if magic is not None and not head.startswith(magic):
        raise MedImagingError(f"{path.name}: not a {magic.decode()} file")
    lines, offset = [], 0
    for raw in head.split(b"\n"):
        offset += len(raw) + 1
        line = raw.rstrip(b"\r").decode("latin-1")
        if magic is not None and not line.strip():
            return lines, offset
        lines.append(line)
        if magic is None and line.split("=", 1)[0].strip() == "ElementDataFile":
            return lines, offset
    if offset >= MAX_HEADER_BYTES:
        raise MedImagingError(f"{path.name}: header larger than 1 MB")
    return lines, len(head)


def _data_file(header_path: Path, name: str) -> Path:
    """A detached data file, in the header's folder or below it (never elsewhere)."""
    import os

    root = header_path.parent.resolve()
    target = Path(os.path.realpath(root / name.strip()))
    if root not in target.parents:
        raise MedImagingError(f"the data file {name!r} is outside the header's folder: refused")
    if not target.is_file():
        raise MedImagingError(f"the data file {name!r} is missing")
    return target


def _decode(raw_source, encoding: str, expected: int) -> bytes:
    """At most `expected` bytes of the (compressed) data."""
    if encoding in ("raw",):
        data = raw_source(expected)
    elif encoding in ("gzip", "gz"):
        data = _bounded(zlib.decompressobj(16 + zlib.MAX_WBITS), raw_source, expected)
    elif encoding in ("zlib",):
        data = _bounded(zlib.decompressobj(), raw_source, expected)
    elif encoding in ("bzip2", "bz2"):
        decompressor = bz2.BZ2Decompressor()
        chunks, total = [], 0
        while total < expected and not decompressor.eof:
            chunk = raw_source(1 << 20)
            if not chunk:
                break
            piece = decompressor.decompress(chunk, max_length=expected - total)
            chunks.append(piece)
            total += len(piece)
            while total < expected and not decompressor.needs_input and not decompressor.eof:
                piece = decompressor.decompress(b"", max_length=expected - total)
                chunks.append(piece)
                total += len(piece)
        data = b"".join(chunks)
    else:
        raise MedImagingError(f"encoding {encoding!r} not supported")
    if len(data) < expected:
        raise MedImagingError(f"the data is shorter than the header says ({len(data)} of {expected} bytes)")
    return data[:expected]


def _bounded(decompressor, raw_source, expected: int) -> bytes:
    chunks, total = [], 0
    pending = b""
    while total < expected:
        chunk = pending or raw_source(1 << 20)
        pending = b""
        if not chunk:
            break
        piece = decompressor.decompress(chunk, expected - total)
        chunks.append(piece)
        total += len(piece)
        pending = decompressor.unconsumed_tail
        if decompressor.eof:
            break
    return b"".join(chunks)


def _source(path: Path, offset: int):
    handle = open(path, "rb")
    handle.seek(offset)
    return handle


def _array(data: bytes, dtype: str, sizes: list[int], big_endian: bool) -> np.ndarray:
    """Bytes of a fastest-first grid as an array indexed (i, j, k, ...)."""
    numpy_type = np.dtype(dtype).newbyteorder(">" if big_endian else "<") if np.dtype(dtype).itemsize > 1 else np.dtype(dtype)
    array = np.frombuffer(data, dtype=numpy_type).astype(np.dtype(dtype).newbyteorder("="))
    return array.reshape(sizes[::-1]).transpose(tuple(range(len(sizes) - 1, -1, -1)))


def _strided(sizes: list[int], budget: int) -> int:
    return stride_for(tuple(sizes[:3]) + tuple(sizes[3:]), budget)


def read_nrrd(path: Path, budget: int, max_bytes: int) -> tuple[Volume, list[str]]:
    lines, offset = _read_header(path, b"NRRD000")
    fields: dict[str, str] = {}
    keyvalues: dict[str, str] = {}
    for line in lines[1:]:
        if line.startswith("#") or not line.strip():
            continue
        if ":=" in line:
            key, value = line.split(":=", 1)
            keyvalues[key.strip()] = value.strip()
        elif ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip().lower()] = value.strip()
    try:
        dtype = NRRD_TYPES[fields["type"].lower()]
        sizes = [int(v) for v in fields["sizes"].split()]
    except (KeyError, ValueError) as exc:
        raise MedImagingError(f"NRRD header without a valid type / sizes: {exc}") from exc
    if _integer(fields.get("dimension"), len(sizes)) != len(sizes) or not 2 <= len(sizes) <= 5:
        raise MedImagingError("NRRD dimension and sizes disagree, or not 2-5 dimensions")
    if any(size < 1 for size in sizes):
        raise MedImagingError(f"NRRD sizes must be positive: {fields['sizes']}")
    encoding = fields.get("encoding", "raw").lower()
    if encoding in ("txt", "text", "ascii"):
        encoding = "text"
    kinds = fields.get("kinds", "").split()
    # a leading non-spatial axis (vector / RGB / list) is moved last
    channels_first = bool(kinds) and kinds[0].lower() in ("vector", "covariant-vector", "rgb-color", "rgba-color",
                                                          "3-color", "4-color", "list", "point", "complex")
    expected = int(np.prod(sizes, dtype=np.int64)) * np.dtype(dtype).itemsize
    if expected > max_bytes or expected > budget * 8:
        raise MedImagingError(f"the NRRD data would need {expected // (1024 * 1024)} MB: above the memory budget")
    data_name = fields.get("data file") or fields.get("datafile")
    if data_name:
        if data_name.upper().startswith("LIST") or "%" in data_name:
            raise MedImagingError("NRRD with a list / pattern of data files: not supported")
        source_path, source_offset = _data_file(path, data_name), 0
    else:
        source_path, source_offset = path, offset
    big_endian = fields.get("endian", "little").lower() == "big"
    skip = _integer(fields.get("byte skip"), 0)
    line_skip = _integer(fields.get("line skip"), 0)
    with _source(source_path, source_offset) as handle:
        for _ in range(min(line_skip, 1_000_000)):
            handle.readline()
        if encoding == "text":
            try:
                values = np.array(handle.read(min(max_bytes, expected * 32)).split(), dtype=np.float64)
            except ValueError as exc:
                raise MedImagingError(f"the NRRD text data is not a list of numbers: {exc}") from exc
            if values.size < np.prod(sizes):
                raise MedImagingError("the NRRD text data is shorter than the header says")
            array = values[: int(np.prod(sizes))].astype(dtype).reshape(sizes[::-1]).transpose(
                tuple(range(len(sizes) - 1, -1, -1)))
        else:
            if skip == -1 and encoding == "raw":
                handle.seek(-expected, 2)
            elif skip > 0:
                handle.seek(skip, 1)
            array = _array(_decode(handle.read, encoding, expected), dtype, sizes, big_endian)
    if channels_first:
        array = np.moveaxis(array, 0, -1)
        sizes = sizes[1:] + sizes[:1]
    spatial = sum(1 for k in kinds if k.lower() in ("domain", "space")) if kinds else min(len(sizes), 3)
    lines_out = [f"Format NRRD ({lines[0].strip()}), type {fields['type']}, encoding {encoding}, sizes "
                 f"{' x '.join(fields['sizes'].split())}" + (f", kinds {fields.get('kinds')}" if kinds else "")]
    affine = _nrrd_affine(fields, min(spatial or 3, 3))
    if fields.get("space"):
        lines_out.append(f"Space {fields['space']}")
    for key, value in list(keyvalues.items())[:8]:
        lines_out.append(f"{key}: {value[:80]}")
    if array.ndim == 2:
        array = array[:, :, None]
    stride = _strided(list(array.shape), budget)
    if stride > 1:
        array = array[::stride, ::stride, ::stride]
        affine[:3, :3] *= stride
    if array.ndim == 4 and array.shape[3] in (3, 4) and channels_first:
        array = array[..., :3].mean(axis=-1)
        lines_out.append("colour / vector data: the mean of the components is shown")
    return Volume(array, affine, stride=stride), lines_out


def _integer(value: str | None, default: int) -> int:
    """An integer header field (MedImagingError when it is not one)."""
    if value is None or not str(value).strip():
        return default
    try:
        return int(str(value).strip())
    except ValueError:
        raise MedImagingError(f"header field is not an integer: {value!r}") from None


def _floats(value: str | None) -> list[float]:
    """The numbers of a header field (MedImagingError when one is not a number)."""
    try:
        return [float(v) for v in (value or "").split()]
    except ValueError:
        raise MedImagingError(f"header field is not a list of numbers: {value!r}") from None


def _nrrd_affine(fields: dict[str, str], spatial: int) -> np.ndarray:
    affine = np.eye(4)
    space = fields.get("space", "").lower()
    signs = np.array(NRRD_SPACES.get(space, (1, 1, 1)), dtype=float)
    directions = fields.get("space directions", "")
    vectors = []
    for part in directions.split(")"):
        part = part.strip().lstrip("(").strip()
        if not part or part.lower() == "none":
            continue
        try:
            vectors.append([float(v) for v in part.split(",")])
        except ValueError:
            continue
    if len(vectors) >= spatial and all(len(v) == 3 for v in vectors[:3]) and spatial == 3:
        for axis in range(3):
            affine[:3, axis] = np.array(vectors[axis]) * signs
        origin = fields.get("space origin", "").strip().strip("()")
        try:
            affine[:3, 3] = np.array([float(v) for v in origin.split(",")]) * signs if origin else 0.0
        except ValueError:
            pass
        return affine
    spacings = fields.get("spacings", "").split()
    for axis, value in enumerate(spacings[:3]):
        try:
            if value.lower() != "nan":
                affine[axis, axis] = float(value)
        except ValueError:
            pass
    return affine


# --------------------------------------------------------------------------- #
# MetaImage
# --------------------------------------------------------------------------- #

def read_metaimage(path: Path, budget: int, max_bytes: int) -> tuple[Volume, list[str]]:
    lines, offset = _read_header(path, None)
    fields: dict[str, str] = {}
    for line in lines:
        if "=" in line:
            key, value = line.split("=", 1)
            fields[key.strip()] = value.strip()
    try:
        ndims = int(fields.get("NDims", "3"))
        sizes = [int(v) for v in fields["DimSize"].split()][:ndims]
        dtype = MET_TYPES[fields["ElementType"].upper()]
    except (KeyError, ValueError) as exc:
        raise MedImagingError(f"MetaImage header without a valid DimSize / ElementType: {exc}") from exc
    channels = _integer(fields.get("ElementNumberOfChannels"), 1)
    if not 2 <= len(sizes) <= 4:
        raise MedImagingError("MetaImage with fewer than 2 or more than 4 dimensions: not supported")
    if any(size < 1 for size in sizes) or channels < 1:
        raise MedImagingError(f"MetaImage sizes must be positive: {fields['DimSize']}")
    grid = ([channels] if channels > 1 else []) + sizes
    expected = int(np.prod(grid, dtype=np.int64)) * np.dtype(dtype).itemsize
    if expected > max_bytes or expected > budget * 8:
        raise MedImagingError(f"the MetaImage data would need {expected // (1024 * 1024)} MB: above the memory budget")
    data_name = fields.get("ElementDataFile", "")
    if not data_name:
        raise MedImagingError("MetaImage header without ElementDataFile")
    if data_name.upper() == "LOCAL":
        source_path, source_offset = path, offset
    elif data_name.upper().startswith("LIST") or "%" in data_name or " " in data_name.strip():
        raise MedImagingError("MetaImage with a list / pattern of data files: not supported")
    else:
        source_path, source_offset = _data_file(path, data_name), 0
    header_size = _integer(fields.get("HeaderSize"), 0)
    compressed = fields.get("CompressedData", "False").lower() == "true"
    big_endian = (fields.get("BinaryDataByteOrderMSB") or fields.get("ElementByteOrderMSB") or "False").lower() == "true"
    with _source(source_path, source_offset) as handle:
        if header_size == -1 and not compressed:
            handle.seek(-expected, 2)
        elif header_size > 0:
            handle.seek(header_size, 1)
        raw = _decode(handle.read, "zlib" if compressed else "raw", expected)
    array = _array(raw, dtype, grid, big_endian)
    if channels > 1:
        array = np.moveaxis(array, 0, -1)[..., :3].astype(np.float32).mean(axis=-1)
    lines_out = [f"Format MetaImage, {fields.get('ElementType')}, dimensions {' x '.join(map(str, sizes))}"
                 + (f", {channels} channels (their mean is shown)" if channels > 1 else "")
                 + (", zlib compressed" if compressed else "")]
    if fields.get("AnatomicalOrientation"):
        lines_out.append(f"AnatomicalOrientation {fields['AnatomicalOrientation']}")
    if fields.get("Modality"):
        lines_out.append(f"Modality {fields['Modality']}")
    affine = np.eye(4)
    spacing = _floats(fields.get("ElementSpacing") or fields.get("ElementSize"))[:3]
    matrix = _floats(fields.get("TransformMatrix") or fields.get("Rotation") or fields.get("Orientation"))
    offset_values = _floats(fields.get("Offset") or fields.get("Position") or fields.get("Origin"))[:3]
    dims = min(len(sizes), 3)
    rotation = np.array(matrix[: dims * dims]).reshape(dims, dims) if len(matrix) >= dims * dims else np.eye(dims)
    for axis in range(dims):
        # ITK (itkMetaImageIO: SetDirection(ii, TransformMatrix[ii * n + jj])): each consecutive group of n values is
        # the direction cosine of one axis, so the axes are the ROWS of the row-major reshape (review 2026-10-29)
        affine[:dims, axis] = rotation[axis, :] * (spacing[axis] if axis < len(spacing) else 1.0)
    if offset_values:
        affine[: len(offset_values), 3] = offset_values
    if dims == 3:
        affine = LPS_TO_RAS @ affine
    if array.ndim == 2:
        array = array[:, :, None]
    stride = _strided(list(array.shape), budget)
    if stride > 1:
        array = array[::stride, ::stride, ::stride]
        affine[:3, :3] *= stride
    modality = fields.get("Modality", "").replace("MET_MOD_", "").upper()
    return Volume(array, affine, modality=modality, stride=stride), lines_out


def short_description(path: Path, budget: int, max_bytes: int) -> str:
    """One line for an upload."""
    volume, lines = read_volume(path, min(budget, 8_000_000), max_bytes)
    shape = " x ".join(str(s) for s in volume.data.shape)
    spacing = " x ".join(f"{v:.3g}" for v in volume.spacing)
    return f"{format_name(path)} volume {shape}, voxel {spacing} mm, orientation {volume.orientation()}. " \
           "Medical data: not a medical device, kept local"


__all__ = ["format_name", "read_volume", "short_description"]
