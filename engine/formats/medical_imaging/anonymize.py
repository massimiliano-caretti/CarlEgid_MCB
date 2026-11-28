"""
Anonymized copies of DICOM files (DICOM PS3.15 Annex E, Basic Application Confidentiality Profile).

What is done to every file (the originals are never changed; the copies go into a new folder):
  - the attributes of the profile's table (BASIC_PROFILE, PS3.15 Table E.1-1) get their action: X removed,
    Z emptied, D replaced by a dummy value (PatientName "Anonymous^N", PatientID "ANON000N" - the same N for the
    same original patient in one export, so the patients stay separate; StudyDate 19000101...), U remapped;
  - UIDs: every UID that is not a DICOM-registered one (1.2.840.10008.*) or a class / transfer syntax is replaced by
    a new random UID (2.25.*), with ONE mapping for the whole export: the study, series, frame of reference and the
    references between the files stay consistent; the file meta (MediaStorageSOPInstanceUID) follows;
  - catch-alls beyond the table, on every level of every sequence: person names (VR PN) emptied, free text
    (LT / ST / UT) removed, dates and times (DA / DT / TM) removed or replaced, private tags removed, curves
    (50xx) and overlays (60xx: they can carry text) removed, the icon (thumbnail) removed;
  - PatientIdentityRemoved YES, DeidentificationMethod + DeidentificationMethodCodeSequence (113100 and the
    options used), LongitudinalTemporalInformationModified.
Options of the standard: keep_patient_characteristics (113108: sex, age, size, weight...), keep_dates (113106:
full dates and times kept), mask_regions (113101 Clean Pixel Data: rectangles blacked out in every frame; a
compressed file is decoded and written uncompressed).

Burned-in text: the tags are cleaned, the pixels are NOT read for text. A file whose BurnedInAnnotation is YES, or
an ultrasound / angiography / secondary capture / screenshot without BurnedInAnnotation NO, gets a warning: the
user must check the images (and black out with mask_regions) before sharing.

After writing, every copy is read back and its raw bytes searched for the original identifiers (name, ID, birth
date, accession number, institution, physicians) and the original UIDs: anything found is reported as a residue
(verify). An export of a DICOMDIR (or with dicomdir=True) gets a new DICOMDIR (pydicom FileSet).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from engine.formats.medical_imaging import MedImagingError

X, Z, D, U = "X", "Z", "D", "U"
# PS3.15 Table E.1-1, Basic Profile column (keyword -> action)
BASIC_PROFILE: dict[str, str] = {
    "AccessionNumber": Z, "AcquisitionComments": X, "AcquisitionContextSequence": X, "AcquisitionDate": X,
    "AcquisitionDateTime": X, "AcquisitionDeviceProcessingDescription": X, "AcquisitionProtocolDescription": X,
    "AcquisitionTime": X, "ActualHumanPerformersSequence": X, "AdditionalPatientHistory": X, "AdmissionID": X,
    "AdmittingDate": X, "AdmittingDiagnosesCodeSequence": X, "AdmittingDiagnosesDescription": X, "AdmittingTime": X,
    "AffectedSOPInstanceUID": X, "Allergies": X, "Arbitrary": X, "AuthorObserverSequence": X, "BranchOfService": X,
    "CassetteID": X, "CommentsOnThePerformedProcedureStep": X, "ConcatenationUID": U,
    "ConfidentialityConstraintOnPatientDataDescription": X, "ContentCreatorName": Z,
    "ContentCreatorIdentificationCodeSequence": X, "ContentDate": D, "ContentSequence": X, "ContentTime": D,
    "ContextGroupExtensionCreatorUID": U, "ContrastBolusAgent": Z, "ContributionDescription": X,
    "CountryOfResidence": X, "CreatorVersionUID": U, "CurrentPatientLocation": X, "CustodialOrganizationSequence": X,
    "DataSetTrailingPadding": X, "DerivationDescription": X, "DetectorID": X, "DeviceSerialNumber": X, "DeviceUID": U,
    "DigitalSignaturesSequence": X, "DimensionOrganizationUID": U, "DischargeDiagnosisDescription": X,
    "DistributionAddress": X, "DistributionName": X, "DoseReferenceUID": U, "EthnicGroup": X,
    "FailedSOPInstanceUIDList": U, "FiducialUID": U, "FillerOrderNumberImagingServiceRequest": Z, "FrameComments": X,
    "FrameOfReferenceUID": U, "GantryID": X, "GeneratorID": X, "GraphicAnnotationSequence": X, "HumanPerformerName": X,
    "HumanPerformerOrganization": X, "IconImageSequence": X, "IdentifyingComments": X, "ImageComments": X,
    "ImagePresentationComments": X, "ImagingServiceRequestComments": X, "Impressions": X, "InstanceCreationDate": X,
    "InstanceCreationTime": X, "InstanceCreatorUID": U, "InstitutionAddress": X, "InstitutionCodeSequence": X,
    "InstitutionName": X, "InstitutionalDepartmentName": X, "InstitutionalDepartmentTypeCodeSequence": X,
    "InsurancePlanIdentification": X, "IntendedRecipientsOfResultsIdentificationSequence": X,
    "InterpretationApproverSequence": X, "InterpretationAuthor": X, "InterpretationDiagnosisDescription": X,
    "InterpretationIDIssuer": X, "InterpretationRecorder": X, "InterpretationText": X,
    "InterpretationTranscriber": X, "IrradiationEventUID": U, "IssuerOfAdmissionID": X, "IssuerOfPatientID": X,
    "IssuerOfServiceEpisodeID": X, "LargePaletteColorLookupTableUID": U, "MAC": X, "MediaStorageSOPInstanceUID": U,
    "MedicalAlerts": X, "MedicalRecordLocator": X, "MilitaryRank": X, "ModifiedAttributesSequence": X,
    "ModifiedImageDescription": X, "ModifyingDeviceID": X, "NameOfPhysiciansReadingStudy": X,
    "NamesOfIntendedRecipientsOfResults": X, "Occupation": X, "OperatorIdentificationSequence": X,
    "OperatorsName": X, "OrderCallbackPhoneNumber": X, "OrderEnteredBy": X, "OrderEntererLocation": X,
    "OriginalAttributesSequence": X, "OtherPatientIDs": X, "OtherPatientIDsSequence": X, "OtherPatientNames": X,
    "ParticipantSequence": X, "PatientAddress": X, "PatientAge": X, "PatientBirthDate": Z, "PatientBirthName": X,
    "PatientBirthTime": X, "PatientComments": X, "PatientID": D, "PatientInsurancePlanCodeSequence": X,
    "PatientMotherBirthName": X, "PatientName": D, "PatientPrimaryLanguageCodeSequence": X,
    "PatientReligiousPreference": X, "PatientSex": Z, "PatientSexNeutered": X, "PatientSize": X, "PatientState": X,
    "PatientTelephoneNumbers": X, "PatientTransportArrangements": X, "PatientWeight": X, "PerformedLocation": X,
    "PerformedProcedureStepDescription": X, "PerformedProcedureStepEndDate": X, "PerformedProcedureStepEndTime": X,
    "PerformedProcedureStepID": X, "PerformedProcedureStepStartDate": X, "PerformedProcedureStepStartTime": X,
    "PerformedStationAETitle": X, "PerformedStationGeographicLocationCodeSequence": X, "PerformedStationName": X,
    "PerformedStationNameCodeSequence": X, "PerformingPhysicianIdentificationSequence": X,
    "PerformingPhysicianName": X, "PersonAddress": X, "PersonIdentificationCodeSequence": X, "PersonName": Z,
    "PersonTelephoneNumbers": X, "PhysicianApprovingInterpretation": X, "PhysiciansOfRecord": X,
    "PhysiciansOfRecordIdentificationSequence": X, "PhysiciansReadingStudyIdentificationSequence": X,
    "PlacerOrderNumberImagingServiceRequest": Z, "PlateID": X, "PreMedication": X, "PregnancyStatus": X,
    "ProtocolName": X, "ReasonForTheImagingServiceRequest": X, "ReasonForStudy": X,
    "ReferencedDigitalSignatureSequence": X, "ReferencedFrameOfReferenceUID": U,
    "ReferencedGeneralPurposeScheduledProcedureStepTransactionUID": U, "ReferencedPatientAliasSequence": X,
    "ReferencedPatientSequence": X, "ReferencedPerformedProcedureStepSequence": X,
    "ReferencedSOPInstanceMACSequence": X, "ReferencedSOPInstanceUID": U, "ReferencedSOPInstanceUIDInFile": U,
    "ReferencedStudySequence": X, "ReferringPhysicianAddress": X, "ReferringPhysicianIdentificationSequence": X,
    "ReferringPhysicianName": Z, "ReferringPhysicianTelephoneNumbers": X, "RegionOfResidence": X,
    "RelatedFrameOfReferenceUID": U, "RequestAttributesSequence": X, "RequestedContrastAgent": X,
    "RequestedProcedureComments": X, "RequestedProcedureDescription": X, "RequestedProcedureID": X,
    "RequestedProcedureLocation": X, "RequestedSOPInstanceUID": U, "RequestingPhysician": X, "RequestingService": X,
    "ResponsibleOrganization": X, "ResponsiblePerson": X, "ResultsComments": X, "ResultsDistributionListSequence": X,
    "ResultsIDIssuer": X, "ReviewerName": X, "ScheduledHumanPerformersSequence": X,
    "ScheduledPatientInstitutionResidence": X, "ScheduledPerformingPhysicianIdentificationSequence": X,
    "ScheduledPerformingPhysicianName": X, "ScheduledProcedureStepDescription": X,
    "ScheduledProcedureStepEndDate": X, "ScheduledProcedureStepEndTime": X, "ScheduledProcedureStepLocation": X,
    "ScheduledProcedureStepStartDate": X, "ScheduledProcedureStepStartTime": X, "ScheduledStationAETitle": X,
    "ScheduledStationGeographicLocationCodeSequence": X, "ScheduledStationName": X,
    "ScheduledStationNameCodeSequence": X, "ScheduledStudyLocation": X, "ScheduledStudyLocationAETitle": X,
    "SeriesDate": X, "SeriesDescription": X, "SeriesInstanceUID": U, "SeriesTime": X, "ServiceEpisodeDescription": X,
    "ServiceEpisodeID": X, "SmokingStatus": X, "SOPInstanceUID": U, "SoftwareVersions": X, "SpecialNeeds": X,
    "StationName": X, "StorageMediaFileSetUID": U, "StudyComments": X, "StudyDate": D, "StudyDescription": X,
    "StudyID": D, "StudyIDIssuer": X, "StudyInstanceUID": U, "StudyTime": D,
    "SynchronizationFrameOfReferenceUID": U, "TemplateExtensionCreatorUID": U, "TemplateExtensionOrganizationUID": U,
    "TextComments": X, "TextString": X, "TimezoneOffsetFromUTC": X, "TopicAuthor": X, "TopicKeywords": X,
    "TopicSubject": X, "TopicTitle": X, "TransactionUID": U, "UID": U, "VerifyingObserverIdentificationCodeSequence": X,
    "VerifyingObserverName": Z, "VerifyingObserverSequence": X, "VerifyingOrganization": X, "VisitComments": X,
    # rows of Table E.1-1 that were missing (review 2026-10-29)
    "PatientBirthDateInAlternativeCalendar": X, "PatientDeathDateInAlternativeCalendar": X,
    "PatientAlternativeCalendar": X, "ClinicalTrialSponsorName": D, "ClinicalTrialProtocolID": D,
    "ClinicalTrialProtocolName": Z, "ClinicalTrialSiteID": Z, "ClinicalTrialSiteName": Z,
    "ClinicalTrialCoordinatingCenterName": Z, "ClinicalTrialSubjectID": Z, "ClinicalTrialSubjectReadingID": Z,
    "ClinicalTrialTimePointID": Z, "ClinicalTrialTimePointDescription": X, "ClinicalTrialSeriesID": X,
    "ClinicalTrialSeriesDescription": X, "ClinicalTrialProtocolEthicsCommitteeName": D,
    "ClinicalTrialProtocolEthicsCommitteeApprovalNumber": Z, "ScheduledProcedureStepID": X,
    "IssuerOfAccessionNumberSequence": X, "ReferencedPatientPhotoSequence": X,
    # the AE titles of the station and of the archive name the device / site (review 2026-10-29)
    "StationAETitle": X, "RetrieveAETitle": X,
}
# Retain Patient Characteristics Option (PS3.15 E.3.9)
PATIENT_CHARACTERISTICS = ("PatientSex", "PatientAge", "PatientSize", "PatientWeight", "EthnicGroup",
                           "SmokingStatus", "PregnancyStatus", "PatientSexNeutered")
DUMMY_DATES = {"DA": "19000101", "TM": "000000", "DT": "19000101000000"}
CODES = {"basic": ("113100", "Basic Application Confidentiality Profile"),
         "pixels": ("113101", "Clean Pixel Data Option"),
         "dates": ("113106", "Retain Longitudinal Temporal Information Full Dates Option"),
         "characteristics": ("113108", "Retain Patient Characteristics Option")}
# The identifiers whose original values are searched for in the written copies
CHECKED_IDENTIFIERS = ("PatientName", "PatientID", "PatientBirthDate", "OtherPatientIDs", "OtherPatientNames",
                       "AccessionNumber", "InstitutionName", "InstitutionAddress", "ReferringPhysicianName",
                       "PerformingPhysicianName", "OperatorsName", "PatientAddress", "PatientTelephoneNumbers",
                       "StationName", "DeviceSerialNumber", "PatientMotherBirthName", "MedicalRecordLocator",
                       # review 2026-10-29: also these, and on every level of the sequences (_remember)
                       "PatientBirthDateInAlternativeCalendar", "ClinicalTrialSubjectID",
                       "ClinicalTrialSubjectReadingID", "ClinicalTrialSiteName", "ScheduledProcedureStepID",
                       "LocalNamespaceEntityID", "UniversalEntityID")
KEPT_UID_SUFFIXES = ("ClassUID", "SyntaxUID", "CodingSchemeUID", "MappingResourceUID")
REGISTERED_UID_ROOT = "1.2.840.10008."


@dataclass
class Options:
    keep_patient_characteristics: bool = False
    keep_dates: bool = False
    mask_regions: list[tuple[int, int, int, int]] = field(default_factory=list)


@dataclass
class Report:
    written: list[Path] = field(default_factory=list)
    dicomdir: Path | None = None
    failed: list[str] = field(default_factory=list)
    burned_in: list[str] = field(default_factory=list)
    residues: list[str] = field(default_factory=list)
    removed_private: int = 0
    uids_remapped: int = 0
    patients: int = 0


class Anonymizer:
    """One export: the UID map and the patient numbers are shared by all its files."""

    def __init__(self, options: Options | None = None):
        self.options = options or Options()
        self.uid_map: dict[str, str] = {}
        self.patients: dict[str, int] = {}
        self.originals: set[str] = set()          # identifier values and UIDs to search for in the copies

    # ------------------------------------------------------------------ values
    def new_uid(self, value: str) -> str:
        from pydicom.uid import generate_uid

        value = str(value).strip()
        if not value:
            return value
        if value not in self.uid_map:
            self.uid_map[value] = generate_uid(prefix=None)
            self.originals.add(value)
        return self.uid_map[value]

    def remap_uid(self, value) -> str:
        """A UID of this export remapped; a DICOM-registered one (1.2.840.10008.*: classes, transfer syntaxes,
        coding schemes) is kept, also inside a multi-valued attribute."""
        text = str(value).strip()
        return text if text.startswith(REGISTERED_UID_ROOT) else self.new_uid(text)

    def patient_number(self, ds) -> int:
        key = f"{ds.get('PatientID', '')}|{ds.get('PatientName', '')}|{ds.get('PatientBirthDate', '')}"
        if key not in self.patients:
            self.patients[key] = len(self.patients) + 1
        return self.patients[key]

    def _keep_uid(self, element) -> bool:
        keyword = element.keyword or ""
        return keyword.endswith(KEPT_UID_SUFFIXES)

    def _remember(self, ds) -> None:
        from pydicom.multival import MultiValue

        checked = set(CHECKED_IDENTIFIERS)
        for element in ds.iterall():              # nested items too (an AccessionNumber in a reference sequence)
            if element.keyword not in checked or element.VR == "SQ" or element.value is None:
                continue
            value = element.value
            values = list(value) if isinstance(value, (list, tuple, MultiValue)) else [value]
            for item in values:
                text = str(item).strip()
                if len(text) >= 3:
                    self.originals.add(text)
                    for part in text.replace("=", "^").split("^"):
                        if len(part.strip()) >= 3:
                            self.originals.add(part.strip())

    # ------------------------------------------------------------------ one dataset
    def clean(self, ds, top: bool = True) -> tuple[int, int]:
        """Applies the profile to a dataset (recursively). (private tags removed, UIDs remapped)."""
        removed, remapped, number = 0, 0, 0
        if top:
            self._remember(ds)
            number = self.patient_number(ds)
        options = self.options
        for element in list(ds):
            tag = element.tag
            if tag.is_private:
                del ds[tag]
                removed += 1
                continue
            group = tag.group
            if 0x5000 <= group <= 0x501E or 0x6000 <= group <= 0x601E:
                del ds[tag]                       # curves and overlays
                continue
            keyword = element.keyword or ""
            vr = element.VR
            if vr == "SQ" and keyword not in BASIC_PROFILE:
                for item in element.value or []:
                    sub_removed, sub_remapped = self.clean(item, top=False)
                    removed += sub_removed
                    remapped += sub_remapped
                continue
            action = BASIC_PROFILE.get(keyword)
            if options.keep_patient_characteristics and keyword in PATIENT_CHARACTERISTICS:
                continue
            if options.keep_dates and vr in ("DA", "DT", "TM") and keyword not in ("PatientBirthDate", "PatientBirthTime"):
                continue
            if action is None:
                if vr == "UI" and element.value and not self._keep_uid(element):
                    action = U                    # registered values are kept by remap_uid
                elif vr == "UN" and tag.group != 0x0002 and not keyword:
                    action = X                    # an unknown public element: its content cannot be classified
                elif vr == "PN":
                    action = Z
                elif vr in ("LT", "ST", "UT"):
                    action = X
                elif vr in ("DA", "DT", "TM"):
                    action = X
            if action is None:
                continue
            if action == X:
                del ds[tag]
            elif action == Z:
                element.value = None if vr != "SQ" else []
            elif action == U:
                values = element.value
                if isinstance(values, (list, tuple)) or (hasattr(values, "__iter__") and not isinstance(values, str)):
                    element.value = [self.remap_uid(v) for v in values]
                    remapped += sum(1 for old, new in zip(values, element.value) if str(old).strip() != new)
                elif values:
                    element.value = self.remap_uid(values)
                    remapped += element.value != str(values).strip()
            elif action == D:
                element.value = self._dummy(keyword, vr, number)
        if top:
            self._mark(ds)
        return removed, remapped

    def _dummy(self, keyword: str, vr: str, number: int):
        if keyword == "PatientName":
            return f"Anonymous^{number or 1}"
        if keyword == "PatientID":
            return f"ANON{number or 1:04d}"
        if keyword == "StudyID":
            return "ANON"
        if vr in DUMMY_DATES:
            return DUMMY_DATES[vr]
        return "ANONYMIZED"[: 16 if vr in ("SH", "AE", "CS") else 64]

    def _mark(self, ds) -> None:
        from pydicom.dataset import Dataset
        from pydicom.sequence import Sequence

        options = self.options
        ds.PatientIdentityRemoved = "YES"
        used = ["basic"] + (["pixels"] if options.mask_regions else []) + (["dates"] if options.keep_dates else []) + (
            ["characteristics"] if options.keep_patient_characteristics else [])
        # LO allows 64 characters per value: one value per method (VM 1-n), never one long string
        ds.DeidentificationMethod = ["CarlEgid: DICOM PS3.15 basic profile"] + [CODES[name][1] for name in used[1:]]
        items = []
        for name in used:
            item = Dataset()
            item.CodeValue, item.CodeMeaning = CODES[name]
            item.CodingSchemeDesignator = "DCM"
            items.append(item)
        ds.DeidentificationMethodCodeSequence = Sequence(items)
        ds.LongitudinalTemporalInformationModified = "UNMODIFIED" if options.keep_dates else "REMOVED"

    # ------------------------------------------------------------------ pixels
    def mask(self, ds) -> None:
        """Clean Pixel Data: the rectangles set to the image's minimum in every frame (written uncompressed)."""
        from engine.formats.medical_imaging.dicom import decoder_status, transfer_syntax

        usable, why = decoder_status(transfer_syntax(ds))
        if not usable:
            raise MedImagingError(f"mask_regions needs the pixels: {why}")
        if ds.file_meta.TransferSyntaxUID.is_compressed:
            ds.decompress(generate_instance_uid=False)      # keep the remapped SOPInstanceUID (review 2026-10-29)
        array = ds.pixel_array.copy()
        frames = array if int(ds.get("NumberOfFrames", 1) or 1) > 1 else array[None]
        fill = frames.min()
        rows, columns = frames.shape[1], frames.shape[2]
        for x, y, width, height in self.options.mask_regions:
            x0, y0 = max(0, int(x)), max(0, int(y))
            x1, y1 = min(columns, int(x) + int(width)), min(rows, int(y) + int(height))
            if x1 > x0 and y1 > y0:
                frames[:, y0:y1, x0:x1, ...] = fill
        out = frames if int(ds.get("NumberOfFrames", 1) or 1) > 1 else frames[0]
        ds.PixelData = np.ascontiguousarray(out).tobytes()
        if int(ds.get("SamplesPerPixel", 1) or 1) > 1:
            # pixel_array is colour-by-pixel and already converted from YBR to RGB: the attributes must say so, or
            # the copy is read with the planes swapped / converted twice (review 2026-10-29)
            ds.PlanarConfiguration = 0
            if str(ds.get("PhotometricInterpretation", "")).startswith("YBR"):
                ds.PhotometricInterpretation = "RGB"
        ds.BurnedInAnnotation = "NO"

    # ------------------------------------------------------------------ files
    def anonymize_file(self, source: Path, max_bytes: int):
        """The anonymized dataset of one file (not written)."""
        from engine.formats.medical_imaging.dicom import burned_in_warning, read_dataset

        ds = read_dataset(source, max_bytes, pixels=True)
        warning = burned_in_warning(ds)
        meta = ds.file_meta
        self.clean(ds)
        for keyword in ("MediaStorageSOPInstanceUID",):
            if keyword in meta and meta.get(keyword):
                setattr(meta, keyword, self.new_uid(meta.get(keyword)))
        if "SOPInstanceUID" in ds:
            meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        for keyword in ("SourceApplicationEntityTitle", "SendingApplicationEntityTitle", "ReceivingApplicationEntityTitle",
                        "PrivateInformationCreatorUID", "PrivateInformation"):
            if keyword in meta:
                del meta[keyword]
        if self.options.mask_regions and "PixelData" in ds:
            self.mask(ds)
            warning = ""
        ds.preamble = b"\0" * 128
        return ds, warning


def anonymize(sources: list[Path], target: Path, max_bytes: int, options: Options | None = None,
              dicomdir: bool = False) -> Report:
    """Anonymized copies of `sources` in the NEW folder `target` (series in sub-folders); a DICOMDIR when asked."""
    from pydicom.fileset import FileSet

    from engine.formats.medical_imaging.dicom import text

    if target.exists():
        raise MedImagingError(f"{target} already exists: never overwritten")
    target.mkdir(parents=True)
    anonymizer = Anonymizer(options)
    report = Report()
    datasets = []
    for number, source in enumerate(sources, 1):
        try:
            ds, warning = anonymizer.anonymize_file(source, max_bytes)
        except (MedImagingError, OSError, ValueError, AttributeError, TypeError) as exc:
            report.failed.append(f"file {number}: {exc}")
            continue
        if warning:
            report.burned_in.append(f"file {number} ({text(ds, 'Modality') or '?'}): {warning}")
        datasets.append(ds)
    report.uids_remapped = len(anonymizer.uid_map)
    report.patients = len(anonymizer.patients)
    if dicomdir and datasets:
        try:
            file_set = FileSet()
            for ds in datasets:
                file_set.add(ds)
            file_set.write(target)
            report.dicomdir = target / "DICOMDIR"
            report.written = sorted(p for p in target.rglob("*") if p.is_file() and p.name != "DICOMDIR")
        except (ValueError, OSError, KeyError, AttributeError) as exc:
            report.failed.append(f"DICOMDIR not written ({exc}): the files are written without it")
            report.dicomdir = None
    if not report.written:
        series_folders: dict[str, Path] = {}
        for number, ds in enumerate(datasets, 1):
            key = text(ds, "SeriesInstanceUID") or "series"
            if key not in series_folders:
                series_folders[key] = target / f"S{len(series_folders) + 1:03d}"
                series_folders[key].mkdir()
            path = series_folders[key] / f"IMG{number:05d}.dcm"
            ds.save_as(path, enforce_file_format=True)
            report.written.append(path)
    report.residues = verify(report.written + ([report.dicomdir] if report.dicomdir else []), anonymizer.originals)
    return report


def verify(paths: list[Path], originals: set[str]) -> list[str]:
    """The written files whose bytes still contain an original identifier or UID (the values are not repeated)."""
    import io

    import pydicom

    residues = []
    needles = [value.encode("utf-8", "replace") for value in originals if value]
    for path in paths:
        try:
            ds = pydicom.dcmread(path)
            private = any(element.tag.is_private for element in ds.iterall())
            for keyword in ("PixelData", "FloatPixelData", "DoubleFloatPixelData"):
                if keyword in ds:
                    del ds[keyword]               # pixel bytes could match a short value by chance
            buffer = io.BytesIO()
            ds.save_as(buffer)
            data = buffer.getvalue()
        except Exception as exc:
            residues.append(f"{path.name}: not readable back ({exc})")
            continue
        found = [needle for needle in needles if needle in data]
        if found or private:
            what = ([f"{len(found)} original identifier / UID values"] if found else []) + (["private tags"] if private else [])
            residues.append(f"{path.name}: {', '.join(what)} still present")
    return residues
