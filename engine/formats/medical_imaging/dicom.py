"""
One DICOM file (pydicom): metadata, pixel data, geometry.

Metadata (describe_dataset): patient / study / series / equipment / image attributes in words. The patient's
identifiers (IDENTIFIER_KEYWORDS: name, ID, birth date, other IDs, address, telephone, accession number, the
institution and the physicians' names) are written as "PatientName: present" unless the user asked to see them
(show_identifiers=True); sex and age are shown (they are needed to read an image and identify nobody alone).

Pixel data: decoded by pydicom's pixel handlers. What decodes here depends on what is installed (decoder_status asks
pydicom's decoder registry, so installing pylibjpeg later just works): uncompressed (implicit / explicit VR, big
endian, deflated), RLE Lossless (pydicom), JPEG baseline / extended and JPEG 2000 (Pillow). JPEG-LS, JPEG Lossless
(process 14, SV1) and HTJ2K need pylibjpeg with pylibjpeg-libjpeg / pylibjpeg-openjpeg or python-gdcm: such a file
is described from its metadata and the result says which decoder is missing. The size of the decoded pixels is
checked BEFORE decoding (rows x columns x frames x samples), never more than the memory budget.

Values: the modality LUT (RescaleSlope / RescaleIntercept, also from the functional groups of an enhanced
multi-frame file) gives physical units (Hounsfield units for CT); a PALETTE COLOR image is converted to RGB and a
YBR image to RGB by pydicom. The window of the file is WindowCenter / WindowWidth (the first one when several).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from engine.formats.medical_imaging import MedImagingError
from engine.formats.health.privacy import dicom_year

IDENTIFIER_KEYWORDS = (
    "PatientName", "PatientID", "PatientBirthDate", "PatientBirthTime", "OtherPatientIDs", "OtherPatientNames",
    "OtherPatientIDsSequence", "PatientBirthName", "PatientMotherBirthName", "PatientAddress",
    "PatientTelephoneNumbers", "MedicalRecordLocator", "IssuerOfPatientID", "AccessionNumber", "InstitutionName",
    "InstitutionAddress", "ReferringPhysicianName", "PerformingPhysicianName", "OperatorsName",
    "NameOfPhysiciansReadingStudy", "RequestingPhysician", "PhysiciansOfRecord", "StudyID",
)
MODALITIES = {
    "CT": "computed tomography", "MR": "magnetic resonance", "US": "ultrasound", "CR": "computed radiography",
    "DX": "digital X-ray", "XA": "X-ray angiography", "RF": "radio fluoroscopy", "MG": "mammography",
    "PT": "PET", "NM": "nuclear medicine", "OT": "other", "SC": "secondary capture", "ES": "endoscopy",
    "IO": "intra-oral X-ray", "PX": "panoramic X-ray", "OP": "ophthalmic photography", "OPT": "ophthalmic tomography",
    "XC": "external camera photography", "SR": "structured report", "SEG": "segmentation", "RTSTRUCT": "RT structure set",
    "RTDOSE": "RT dose", "RTPLAN": "RT plan", "KO": "key object selection", "PR": "presentation state", "DOC": "document",
    "BMD": "bone densitometry", "IVUS": "intravascular ultrasound", "OCT": "optical coherence tomography",
}
CINE_MODALITIES = ("US", "XA", "RF", "ES", "IVUS", "XC")
NATIVE_SYNTAXES = {"1.2.840.10008.1.2", "1.2.840.10008.1.2.1", "1.2.840.10008.1.2.2", "1.2.840.10008.1.2.1.99"}
MISSING_DECODER_HINT = ("pylibjpeg with pylibjpeg-libjpeg / pylibjpeg-openjpeg, or python-gdcm, would decode it "
                        "(not installed)")


def read_dataset(path: Path, max_bytes: int, pixels: bool = False):
    """A DICOM file read by pydicom (only the header unless pixels=True); MedImagingError when it is not one."""
    import pydicom
    from pydicom.errors import InvalidDicomError

    path = Path(path)
    size = path.stat().st_size
    if size > max_bytes:
        raise MedImagingError(f"{path.name} is {size // (1024 * 1024)} MB: above medimaging.max_file_mb")
    try:
        return pydicom.dcmread(path, stop_before_pixels=not pixels, force=path.suffix.lower() in (".dcm", ".dicom"))
    except InvalidDicomError as exc:
        raise MedImagingError(f"{path.name} is not a DICOM file: {exc}") from exc
    except (OSError, ValueError, EOFError, KeyError, TypeError, AttributeError, IndexError) as exc:
        raise MedImagingError(f"{path.name} could not be read as DICOM: {exc}") from exc


def text(ds, keyword: str, default: str = "") -> str:
    """An attribute as plain text ("" when absent or empty); multi-valued ones joined with "\\"."""
    try:
        value = ds.get(keyword, None)
    except Exception:
        return default
    if value is None:
        return default
    if hasattr(value, "__iter__") and not isinstance(value, (str, bytes)) and not hasattr(value, "family_name"):
        try:
            return "\\".join(str(v) for v in value)
        except TypeError:
            pass
    return str(value).strip() or default


def number(ds, keyword: str, default: float | None = None) -> float | None:
    try:
        value = ds.get(keyword, None)
        if value is None or value == "":
            return default
        if hasattr(value, "__len__") and not isinstance(value, str):
            value = value[0]
        return float(value)
    except (TypeError, ValueError, IndexError):
        return default


def numbers(ds, keyword: str) -> list[float]:
    try:
        value = ds.get(keyword, None)
        if value is None or value == "":
            return []
        if not hasattr(value, "__len__") or isinstance(value, str):
            value = [value]
        return [float(v) for v in value]
    except (TypeError, ValueError):
        return []


# --------------------------------------------------------------------------- #
# Transfer syntax and decoders
# --------------------------------------------------------------------------- #

def transfer_syntax(ds) -> str:
    meta = getattr(ds, "file_meta", None)
    return str(getattr(meta, "TransferSyntaxUID", "") or "1.2.840.10008.1.2")


def syntax_name(uid: str) -> str:
    from pydicom.uid import UID

    try:
        name = UID(uid).name
    except Exception:
        name = ""
    return name if name and name != uid else f"transfer syntax {uid}"


def decoder_status(uid: str) -> tuple[bool, str]:
    """(pixels decodable here, the explanation when not)."""
    if uid in NATIVE_SYNTAXES:
        return True, ""
    try:
        from pydicom.pixels import get_decoder

        decoder = get_decoder(uid)
    except Exception:
        return False, f"{syntax_name(uid)} ({uid}): pydicom has no decoder for it"
    if decoder.is_available:
        return True, ""
    return False, f"{syntax_name(uid)} ({uid}): no decoder installed here; {MISSING_DECODER_HINT}"


def decodable_syntaxes() -> tuple[list[str], list[str]]:
    """(names that decode here, names that do not), for the doctor-like line of the results."""
    import pydicom.pixels.decoders as decoders

    yes, no = [], []
    for name in dir(decoders):
        decoder = getattr(decoders, name)
        if name.endswith("Decoder") and hasattr(decoder, "UID"):
            (yes if decoder.UID in NATIVE_SYNTAXES or decoder.is_available else no).append(syntax_name(decoder.UID))
    return sorted(set(yes)), sorted(set(no))


# --------------------------------------------------------------------------- #
# Geometry, frames, window
# --------------------------------------------------------------------------- #

def frame_count(ds) -> int:
    try:
        return max(1, int(ds.get("NumberOfFrames", 1) or 1))
    except (TypeError, ValueError):
        return 1


def pixel_bytes(ds) -> int:
    rows, columns = int(ds.get("Rows", 0) or 0), int(ds.get("Columns", 0) or 0)
    samples = int(ds.get("SamplesPerPixel", 1) or 1)
    return rows * columns * samples * frame_count(ds) * 4            # float32 after the rescale


def _functional(ds, frame: int, sequence: str, item: str):
    """An item of the per-frame functional groups (then the shared ones) of an enhanced multi-frame file."""
    for groups, index in (("PerFrameFunctionalGroupsSequence", frame), ("SharedFunctionalGroupsSequence", 0)):
        try:
            group = ds.get(groups)[index]
            found = group.get(sequence)
            if found:
                return found[0].get(item)
        except (TypeError, IndexError, AttributeError, KeyError):
            continue
    return None


def orientation(ds, frame: int = 0) -> list[float]:
    values = numbers(ds, "ImageOrientationPatient")
    if len(values) != 6:
        found = _functional(ds, frame, "PlaneOrientationSequence", "ImageOrientationPatient")
        values = [float(v) for v in found] if found is not None and len(found) == 6 else []
    return values


def position(ds, frame: int = 0) -> list[float]:
    values = numbers(ds, "ImagePositionPatient") if frame == 0 or "PerFrameFunctionalGroupsSequence" not in ds else []
    if len(values) != 3:
        found = _functional(ds, frame, "PlanePositionSequence", "ImagePositionPatient")
        values = [float(v) for v in found] if found is not None and len(found) == 3 else []
    return values


def pixel_spacing(ds, frame: int = 0) -> tuple[float, float] | None:
    """(row spacing = between rows, column spacing) in mm, or None when the file does not say."""
    values = numbers(ds, "PixelSpacing")
    if len(values) != 2:
        found = _functional(ds, frame, "PixelMeasuresSequence", "PixelSpacing")
        values = [float(v) for v in found] if found is not None and len(found) == 2 else numbers(ds, "ImagerPixelSpacing")
    return (values[0], values[1]) if len(values) == 2 and values[0] > 0 and values[1] > 0 else None


def plane_name(iop: list[float]) -> str:
    """axial / coronal / sagittal / oblique from ImageOrientationPatient."""
    if len(iop) != 6:
        return ""
    normal = np.cross(np.array(iop[:3]), np.array(iop[3:]))
    axis = int(np.argmax(np.abs(normal)))
    if abs(normal[axis]) < 0.8:
        return "oblique"
    return ("sagittal", "coronal", "axial")[axis]


def rescale(ds, frame: int = 0) -> tuple[float, float]:
    slope, intercept = number(ds, "RescaleSlope"), number(ds, "RescaleIntercept")
    if slope is None:
        found_slope = _functional(ds, frame, "PixelValueTransformationSequence", "RescaleSlope")
        found_intercept = _functional(ds, frame, "PixelValueTransformationSequence", "RescaleIntercept")
        try:
            slope = float(found_slope) if found_slope not in (None, "") else None
            intercept = float(found_intercept) if found_intercept not in (None, "") else intercept
        except (TypeError, ValueError):             # a damaged functional group: no rescale rather than a crash
            slope, intercept = None, None
    return (slope if slope else 1.0), (intercept or 0.0)


def file_window(ds, frame: int = 0) -> tuple[float, float] | None:
    center, width = number(ds, "WindowCenter"), number(ds, "WindowWidth")
    if center is None or width is None:
        found_center = _functional(ds, frame, "FrameVOILUTSequence", "WindowCenter")
        found_width = _functional(ds, frame, "FrameVOILUTSequence", "WindowWidth")
        try:
            center = float(found_center[0] if hasattr(found_center, "__len__") else found_center)
            width = float(found_width[0] if hasattr(found_width, "__len__") else found_width)
        except (TypeError, ValueError, IndexError):
            return None
    return (center, width) if width and width > 0 else None


def is_cine(ds) -> bool:
    """A multi-frame file whose frames are time (ultrasound / angiography cine), not slices of a volume."""
    if frame_count(ds) < 2:
        return False
    if "PerFrameFunctionalGroupsSequence" in ds and position(ds, 0) and position(ds, 1) and position(ds, 0) != position(ds, 1):
        return False
    return text(ds, "Modality").upper() in CINE_MODALITIES or any(
        key in ds for key in ("FrameTime", "FrameTimeVector", "CineRate", "RecommendedDisplayFrameRate"))


def frame_time_ms(ds) -> float | None:
    value = number(ds, "FrameTime")
    if value:
        return value
    vector = numbers(ds, "FrameTimeVector")
    if len(vector) > 1:
        return float(np.mean(vector[1:]))
    rate = number(ds, "CineRate") or number(ds, "RecommendedDisplayFrameRate")
    return 1000.0 / rate if rate else None


def decode_frames(ds, max_bytes: int, indices: list[int] | None = None) -> np.ndarray:
    """
    The frames as (frames, rows, columns) in physical units (float32), or (frames, rows, columns, 3) uint8 for colour.
    MedImagingError when the transfer syntax does not decode here or the pixels exceed max_bytes.
    """
    from pydicom.pixels import apply_color_lut, pixel_array

    if "PixelData" not in ds and "FloatPixelData" not in ds and "DoubleFloatPixelData" not in ds:
        raise MedImagingError("the file has no pixel data")
    uid = transfer_syntax(ds)
    usable, why = decoder_status(uid)
    if not usable:
        raise MedImagingError(f"pixels not decoded: {why}")
    count = frame_count(ds)
    indices = list(range(count)) if indices is None else [i for i in indices if 0 <= i < count]
    per_frame = pixel_bytes(ds) // max(count, 1)
    if per_frame * len(indices) > max_bytes:
        raise MedImagingError(f"the pixels would need {per_frame * len(indices) // (1024 * 1024)} MB: above the "
                              "memory budget (medimaging.max_voxels)")
    photometric = text(ds, "PhotometricInterpretation").upper()
    out = []
    try:
        for index in indices:
            array = pixel_array(ds, index=index if count > 1 else None)
            if photometric == "PALETTE COLOR":
                array = apply_color_lut(array, ds)
                if array.dtype != np.uint8:
                    array = (array / 257).astype(np.uint8) if array.max() > 255 else array.astype(np.uint8)
            elif array.ndim == 3 and array.shape[-1] == 3:
                array = array.astype(np.uint8) if array.dtype == np.uint8 else np.clip(
                    array / (2 ** max(int(ds.get("BitsStored", 8) or 8) - 8, 0)), 0, 255).astype(np.uint8)
            else:
                slope, intercept = rescale(ds, index)
                array = array.astype(np.float32) * np.float32(slope) + np.float32(intercept)
            out.append(array)
    except MedImagingError:
        raise
    except Exception as exc:                     # a corrupt stream, a decoder error
        raise MedImagingError(f"pixels not decoded ({syntax_name(uid)}): {type(exc).__name__}: {exc}") from exc
    return np.stack(out)


# --------------------------------------------------------------------------- #
# Description
# --------------------------------------------------------------------------- #

def identifier_line(ds, show_identifiers: bool) -> str:
    """The identifiers: their values when asked, else which ones are present."""
    parts = []
    for keyword in IDENTIFIER_KEYWORDS:
        if keyword not in ds:
            continue
        value = text(ds, keyword) if keyword != "OtherPatientIDsSequence" else ""
        if show_identifiers:
            if value:
                parts.append(f"{keyword}: {value}")
        elif keyword in ("PatientName", "PatientID", "PatientBirthDate"):
            parts.append(f"{keyword}: {'present' if value else 'empty'}")
        elif value:
            parts.append(f"{keyword}: present")
    if not parts:
        return "Identifiers: none in the file"
    head = "Identifiers (shown because asked)" if show_identifiers else \
        "Identifiers (hidden; say so explicitly to see them)"
    return f"{head}: " + ", ".join(parts)


def modality_text(ds) -> str:
    code = text(ds, "Modality").upper()
    return f"{code} ({MODALITIES[code]})" if code in MODALITIES else (code or "unknown modality")


def sop_class_name(ds) -> str:
    from pydicom.uid import UID

    uid = text(ds, "SOPClassUID") or text(getattr(ds, "file_meta", {}), "MediaStorageSOPClassUID")
    try:
        return UID(uid).name if uid else ""
    except Exception:
        return uid


def describe_dataset(ds, show_identifiers: bool = False) -> list[str]:
    """The metadata of one file in words (no identifiers unless asked)."""
    lines = [f"Modality {modality_text(ds)}" + (f", {sop_class_name(ds)}" if sop_class_name(ds) else "")]
    lines.append(identifier_line(ds, show_identifiers))
    patient = [f"{label} {text(ds, key)}" for key, label in (("PatientSex", "sex"), ("PatientAge", "age"))
               if text(ds, key)]
    if patient:
        lines.append("Patient: " + ", ".join(patient))
    def shown(key: str) -> str:
        value = text(ds, key)
        if key.endswith("Date") and value and not show_identifiers:
            year = dicom_year(value)                 # the day of an exam identifies the patient: year only
            return f"{year} (day and month masked)" if year else "present (masked)"
        return value

    study = [f"{label} {shown(key)}" for key, label in (
        ("StudyDescription", "description"), ("StudyDate", "date"), ("BodyPartExamined", "body part"))
        if text(ds, key)]                          # StudyID is an identifier (the identifier line)
    if study:
        lines.append("Study: " + ", ".join(study))
    series = [f"{label} {shown(key)}" for key, label in (
        ("SeriesNumber", "number"), ("SeriesDescription", "description"), ("ProtocolName", "protocol"),
        ("SeriesDate", "date")) if text(ds, key)]
    if series:
        lines.append("Series: " + ", ".join(series))
    equipment = [text(ds, key) for key in ("Manufacturer", "ManufacturerModelName") if text(ds, key)]
    if equipment:
        lines.append("Equipment: " + " ".join(equipment))
    if "Rows" in ds:
        frames = frame_count(ds)
        image = (f"Image {text(ds, 'Columns')} x {text(ds, 'Rows')} pixels"
                 + (f", {frames} frames" if frames > 1 else "")
                 + f", {text(ds, 'BitsStored') or text(ds, 'BitsAllocated')} bits, {text(ds, 'PhotometricInterpretation')}")
        spacing = pixel_spacing(ds)
        if spacing:
            image += f", pixel spacing {spacing[0]:.4g} x {spacing[1]:.4g} mm"
        thickness = number(ds, "SliceThickness")
        if thickness:
            image += f", slice thickness {thickness:.4g} mm"
        plane = plane_name(orientation(ds))
        if plane:
            image += f", {plane} plane"
        lines.append(image)
    uid = transfer_syntax(ds)
    usable, why = decoder_status(uid)
    lines.append(f"Encoding: {syntax_name(uid)}" + ("" if usable else f" - NOT decodable here: {why}"))
    slope, intercept = rescale(ds)
    if (slope, intercept) != (1.0, 0.0):
        lines.append(f"Rescale: value x {slope:.6g} + {intercept:.6g}" + (" (Hounsfield units)" if text(ds, "Modality").upper() == "CT" else ""))
    window = file_window(ds)
    if window:
        explanation = text(ds, "WindowCenterWidthExplanation")
        lines.append(f"Window of the file: center {window[0]:.6g}, width {window[1]:.6g}" + (f" ({explanation})" if explanation else ""))
    if is_cine(ds):
        timing = frame_time_ms(ds)
        lines.append(f"Cine: {frame_count(ds)} frames" + (f", {timing:.4g} ms per frame ({1000 / timing:.3g} fps)" if timing else ""))
    burned = burned_in_warning(ds)
    if burned:
        lines.append(burned)
    return lines


def burned_in_warning(ds) -> str:
    """A warning when the pixels contain (or may contain) burned-in text such as the patient's name."""
    flag = text(ds, "BurnedInAnnotation").upper()
    modality = text(ds, "Modality").upper()
    image_type = text(ds, "ImageType").upper()
    secondary = "secondary capture" in sop_class_name(ds).lower() or modality in ("SC", "OT") or "SCREEN" in image_type
    if flag == "YES":
        return ("BURNED-IN ANNOTATION: the file says the pixels contain burned-in text (it may show the patient's "
                "name or other identifiers); anonymizing the tags does not remove it")
    if flag != "NO" and (modality in ("US", "XA", "RF", "ES", "XC", "IVUS") or secondary):
        return (f"Burned-in text possible: {modality or 'this'} images often carry text in the pixels (patient name, "
                "dates, the institution) and the file does not say otherwise (BurnedInAnnotation absent)")
    return ""


def short_description(path: Path, max_bytes: int) -> str:
    """One line for an upload (never the identifiers)."""
    from engine.formats.medical_imaging.detect import is_dicomdir

    ds = read_dataset(path, max_bytes)
    if is_dicomdir(path) or "DirectoryRecordSequence" in ds:
        records = ds.get("DirectoryRecordSequence") or []
        kinds: dict[str, int] = {}
        for record in records:
            kind = text(record, "DirectoryRecordType")
            kinds[kind] = kinds.get(kind, 0) + 1
        return ("DICOMDIR (a CD / DVD of exams): " + ", ".join(f"{n} {k.lower()} records" for k, n in sorted(kinds.items()))
                + ". Medical data: not a medical device, kept local")
    parts = [f"DICOM {modality_text(ds)}"]
    if "Rows" in ds:
        parts.append(f"{text(ds, 'Columns')} x {text(ds, 'Rows')}" + (f", {frame_count(ds)} frames" if frame_count(ds) > 1 else ""))
    if text(ds, "SeriesDescription") or text(ds, "StudyDescription"):
        parts.append(f"'{text(ds, 'SeriesDescription') or text(ds, 'StudyDescription')}'")
    usable, _ = decoder_status(transfer_syntax(ds))
    if not usable:
        parts.append(f"{syntax_name(transfer_syntax(ds))} (not decodable here)")
    present = [k for k in ("PatientName", "PatientID", "PatientBirthDate") if text(ds, k)]
    parts.append("identifiers present (hidden)" if present else "no patient identifiers")
    return ", ".join(parts) + ". Medical data: not a medical device, kept local"

