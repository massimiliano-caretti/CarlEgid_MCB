"""Shared by the upload describers: their logger (the file routes' one) and the size limit of a described file."""

import logging

logger = logging.getLogger("engine.api.routes.files.files")

MAX_DESCRIBED_3D_BYTES = 64 * 1024 * 1024
