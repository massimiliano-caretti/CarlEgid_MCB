"""
One-line describers of uploaded files (engine/api/routes/files/files.py upload_describers() runs them in order): each
reads a file of its own kind and saves a short description with it; other files are returned unchanged.
"""
# ruff: noqa: F401

# Split by kind of file into: media, technical, documents (common: logger and size limit).
from engine.api.routes.files.describers.common import MAX_DESCRIBED_3D_BYTES, logger
from engine.api.routes.files.describers.media import (
    describe_3d_upload, describe_audio_upload, describe_graphic_upload, describe_midi_upload, describe_musicfile_upload, describe_score_upload,
)
from engine.api.routes.files.describers.technical import (
    cad_short_description, describe_cad_upload, describe_diagram_upload, describe_fritzing_upload, describe_geo_upload, describe_science_upload, describe_sqlite_upload,
)
from engine.api.routes.files.describers.documents import (
    describe_finance_upload, describe_fiscal_upload, describe_health_upload, describe_legal_upload, describe_legislation_upload, describe_medical_upload, describe_personal_upload, describe_signed_upload,
)
