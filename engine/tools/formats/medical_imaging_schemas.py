"""
Model-facing definitions of medical_image and anonymize_dicom (engine/tools/formats/medical_imaging.py): descriptions,
input schemas and the flat `action` catalogue of medical_image (engine/tools/framework/operations.py). Kept apart so
medical_imaging.py stays within its length limit. Every statement is checked against medical_imaging.py and
engine/formats/medical_imaging (render.py: window presets; series.py: series choice; anonymize.py: the profile).
"""

from __future__ import annotations

from typing import Any

from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, brief_properties

ACTIONS = ("describe", "slices", "cine")
# engine/formats/medical_imaging/render.py WINDOW_PRESETS["CT"] + GENERIC_PRESETS
CT_PRESETS = ("brain", "subdural", "stroke", "soft_tissue", "abdomen", "liver", "mediastinum", "lung", "bone",
              "temporal_bone")
GENERIC_PRESETS = ("file", "auto", "full")

IMAGE_DESCRIPTION = (
    "Shows medical images for viewing only (NOT a medical device, no diagnosis): DICOM files, a DICOM folder, a "
    "DICOMDIR, NIfTI, NRRD, MetaImage, Analyze. action: describe (studies, series, metadata, a preview PNG, the "
    "slice viewer), slices (PNG sheets of slices of one or all planes), cine (ultrasound / angiography cine as GIF "
    "and MP4). The patient's name / ID / birth date stay hidden unless show_identifiers. Refused when the chat "
    "model runs on another computer. Anonymizing: anonymize_dicom. Say that the images are not for diagnosis."
)

# The detailed properties: the catalogue (find_tools 'medical_image <action>') and the validation of a call
IMAGE_PROPERTIES: dict[str, Any] = {
    "path": {"type": "string", "description": "A medical image file, a folder of DICOM files or a DICOMDIR (relative "
                                              "paths: the project)"},
    "action": {"type": "string", "enum": list(ACTIONS), "default": "describe",
               "description": "What to do (see the description)"},
    "series": {"type": "string", "description": "The series to show: its number in the listing (1-based), its "
                                                "SeriesNumber or UID (omitted: the series with the most frames)"},
    "plane": {"type": "string", "enum": ["axial", "coronal", "sagittal", "all"], "default": "axial",
              "description": "slices: the plane (all = one sheet per plane)"},
    "slices": {"type": "array", "items": {"type": "integer"},
               "description": "slices: slice numbers from 1 (a number outside the plane is refused; at most 16 "
                              "drawn)"},
    "count": {"type": "integer", "default": 9,
              "description": "slices: evenly spaced slices when slices is not given; clamped to 1..16 and to the "
                             "plane's slice count (0 = 9)"},
    "window": {"type": "string",
               "description": "Window preset. CT: " + ", ".join(CT_PRESETS) + "; any modality: "
                              + ", ".join(GENERIC_PRESETS) + ". An unknown name falls back to the file's window / "
                              "auto; center + width win over it"},
    "center": {"type": "number", "description": "Window center in the pixel values' unit (HU for CT); used only "
                                                "together with width"},
    "width": {"type": "number", "description": "Window width in the pixel values' unit; used only together with "
                                               "center"},
    # No enum: _cine() writes the gif / mp4 it finds in the list and ignores any other name
    "formats": {"type": "array", "items": {"type": "string"}, "default": ["gif", "mp4"],
                "description": "cine: gif and / or mp4 (mp4 needs ffmpeg; without it only the GIF is written; other "
                               "names are ignored)"},
    "show_identifiers": {"type": "boolean", "default": False,
                         "description": "true ONLY when the user explicitly asks to see the patient's name / ID / "
                                        "birth date"},
}

IMAGE_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": brief_properties(IMAGE_PROPERTIES, {
        "path": "Image file, DICOM folder or DICOMDIR",
        "action": "What to do",
        "series": "Listing number, SeriesNumber or UID (none: the largest)",
        "plane": "slices: plane",
        "slices": "slices: numbers from 1",
        "count": "slices: evenly spaced, 1-16 (clamped)",
        "window": "Preset: brain, lung, bone, soft_tissue... (CT), file, auto, full",
        "center": "Window center (with width)",
        "width": "Window width (with center)",
        "formats": "cine: gif, mp4",
        "show_identifiers": "true ONLY if the user explicitly asks",
    }),
    "required": ["path"],
}


def _flat(names: tuple[str, ...]) -> dict[str, Any]:
    return {"type": "object", "properties": {name: IMAGE_PROPERTIES[name] for name in names}, "required": ["path"]}


_COMMON = ("path", "series", "window", "center", "width", "show_identifiers")
IMAGE_OPERATIONS = {
    "describe": OperationSpec("Studies, series and metadata, a preview PNG and the slice viewer", _flat(_COMMON)),
    "slices": OperationSpec("PNG sheets of slices of a volume (a series of slices or a 3-D file)",
                            _flat(_COMMON + ("plane", "slices", "count"))),
    "cine": OperationSpec("A multi-frame ultrasound / angiography file as GIF (and MP4 with ffmpeg)",
                          _flat(_COMMON + ("formats",))),
}

ANONYMIZE_DESCRIPTION = (
    "Writes ANONYMIZED COPIES of DICOM files into a new folder of the chat's outputs (plus a zip) with the DICOM "
    "PS3.15 basic confidentiality profile: identifiers, private tags and free text removed, UIDs remapped. Each "
    "copy is verified; the originals are not changed. Burned-in pixel text is NOT detected: black it out with "
    "mask_regions. Tell the user the burned-in text warnings and any verification failure. Refused when the chat "
    "model runs on another computer."
)

# A rectangle {x, y, width, height} or [x, y, width, height]: _region() in medical_imaging.py reads both forms and
# refuses a non-positive size, naming mask_regions
ANONYMIZE_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "DICOM file, folder or DICOMDIR"},
        "keep_patient_characteristics": {"type": "boolean", "default": False,
                                         "description": "Keep sex, age, size, weight"},
        "keep_dates": {"type": "boolean", "default": False, "description": "Keep dates and times"},
        "mask_regions": {
            "type": "array", "description": "Pixel rectangles {x, y, width, height} or [x, y, w, h] to black out",
            "items": {"type": ["object", "array"], "items": {"type": "integer"},
                      "properties": {"x": {"type": "integer", "description": "Left"}}}},
        "dicomdir": {"type": "boolean", "description": "Also write a DICOMDIR (none: as the source)"},
        "name": {"type": "string", "description": "Name of the output folder"},
    },
    "required": ["path"],
}

# Both read the user's files and write new files into the outputs folder; nothing leaves the computer
ANNOTATIONS = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)
