# DICOM anonymization on real-device samples (T43, 2026-12-01)

## Method

Every DICOM sample that pydicom 3.0.2 ships (`pydicom/data/test_files`: 167 files, CT / MR / US / RT / SR / ECG
waveform, JPEG, JPEG-LS, JPEG 2000, RLE, deflate, big endian, implicit VR, private sequences, no file meta, truncated
files, a 3-patient CD with seven DICOMDIR encodings and the 50-image TINY_ALPHA CD) went through
`engine/formats/medical_imaging/anonymize.anonymize()` one by one, and each CD as a whole (`collect()` of its
DICOMDIR, then `anonymize(..., dicomdir=True)`). The copies were checked against DICOM PS3.15 Annex E (basic
profile) on every level; nibabel 5.4.2's NIfTI / Analyze / CIFTI samples went through `read_volume()`. Nothing was
downloaded. Before = main at 3015f4cae, after = this change.

## Numbers

| | Before | After |
|---|---:|---:|
| files that crashed the writer (AttributeError, no file meta) | 5 | 0 |
| copies reported "VERIFICATION FAILED" although clean | 22 | 0 |
| DICOMDIR files anonymized as images (records and patient-named folders kept) | 8 | 0 (refused: "anonymize its folder") |
| files refused with a reason | 0 | 12 (8 DICOMDIR, 4 fragments with no SOP Class) |
| copies written, Annex E clean, pixel data byte-identical | 140 | 155 |
| Annex E attribute left in a written image copy | 0 | 0 |
| patient ID left as a file ID (six of the DICOMDIR copies above) | 6 | 0 |
| NIfTI samples read with nibabel's shape and affine | 7 of 8 (CIFTI-2 AttributeError) | 7 of 8 + CIFTI-2 refused clearly |

The false failures came from verify() searching the whole file's bytes: a 3-digit patient ID inside new random UIDs,
the writing software's ImplementationClassUID equal to a remapped InstanceCreatorUID (DCMTK files), and a dummy
"Anonymous^1" matching an original name that was already "Anonymous". verify() now checks element by element (UIDs by
whole value, text by words, binary / unknown elements by bytes, the file meta included) and skips the dummies it
wrote; planted names, UIDs and bytes are still found (test). Files without file meta get one from the dataset
(transfer syntax from how they were read), and the copy names pydicom as its implementation.

NIfTI: anonymize covers DICOM only; a NIfTI header's `descrip` / `aux_file` text is shown by medical_image but not
cleared by any tool (not part of this item: noted). Public datasets (TCIA, OpenNeuro, PhysioNet) and EDF from a real
device still need a download or the owner (pyedflib is not installed).

Tests: `tests/integration/test_realfile_medical.py` (190 cases, 3.5 s).
