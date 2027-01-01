"""
Media types of the photo formats CarlEgid reads (engine/formats/photos), kept here so the file store
(engine/storage/file_store.py) registers them without importing the readers: every one is image/*, so an upload is
an image attachment whatever the system's mime database says.
"""

from __future__ import annotations

PHOTO_MIME_TYPES = {
    ".psd": "image/vnd.adobe.photoshop", ".psb": "image/vnd.adobe.photoshop",
    ".cr2": "image/x-canon-cr2", ".cr3": "image/x-canon-cr3", ".nef": "image/x-nikon-nef", ".nrw": "image/x-nikon-nrw",
    ".arw": "image/x-sony-arw", ".srf": "image/x-sony-srf", ".sr2": "image/x-sony-sr2", ".dng": "image/x-adobe-dng",
    ".orf": "image/x-olympus-orf", ".raf": "image/x-fuji-raf", ".rw2": "image/x-panasonic-rw2",
    ".pef": "image/x-pentax-pef", ".exr": "image/x-exr", ".heic": "image/heic", ".heif": "image/heif",
    ".hif": "image/heif", ".avif": "image/avif",
}

__all__ = ["PHOTO_MIME_TYPES"]
