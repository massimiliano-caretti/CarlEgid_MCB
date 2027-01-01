"""
Medical images: DICOM files, series and DICOMDIR folders (pydicom), research volumes NIfTI-1 / NIfTI-2 and Analyze
7.5 (nibabel), NRRD and MetaImage (own readers). Pydicom and nibabel are installed.

  detect.py     which files are medical images (extension and magic bytes), cheap enough for every inspect_file
  dicom.py      one DICOM file: metadata with the patient identifiers hidden by default, pixel data through
                pydicom's decoders (which transfer syntaxes decode here), modality LUT, window level / width
  series.py     folders and DICOMDIR: studies and series, a series sorted by ImagePositionPatient into a volume
  volumes.py    NIfTI / Analyze / NRRD / MetaImage: header, orientation, voxel size, data
  volume.py     Volume: voxels + affine (voxel -> RAS millimetres), reoriented to RAS for axial / coronal / sagittal
                slices, intensity statistics
  render.py     window -> 8-bit, slices and three-plane previews (PNG), ultrasound cine (GIF; MP4 with ffmpeg)
  anonymize.py  anonymized copies (DICOM PS3.15 basic application confidentiality profile): identifiers removed or
                replaced, UIDs remapped consistently, private tags removed, burned-in text warnings
  health.py     the health-data rules: the notice on every result, the chats that read such files, what an expert
                call / a remote model may receive
  viewer.py     volumes of the slice viewer of the right panel (data/cache/medimaging, per chat)

CarlEgid is not a medical device and does not give diagnoses (NOTICE, on every result). The tool layer is
engine/tools/formats/medical_imaging.py; the slice viewer route engine/api/routes/files/medical_imaging.py.
"""

from engine.formats.medical_imaging.detect import is_dicom_file, is_medical_file, is_volume_file


class MedImagingError(ValueError):
    """A medical image that cannot be read (the text says why)."""


NOTICE = "CarlEgid is not a medical device and does not give diagnoses: the images are shown for viewing only."

__all__ = ["MedImagingError", "NOTICE", "is_dicom_file", "is_medical_file", "is_volume_file"]
