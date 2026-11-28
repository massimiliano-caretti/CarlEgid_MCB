/**
 * Photo formats the browser cannot show (Photoshop PSD/PSB, camera RAW, OpenEXR, HEIC/HEIF): their <img> asks the
 * engine for a JPEG/PNG preview (GET /api/files/{id}?preview=true, engine/formats/photos); other images load as they are.
 */

const PHOTO_EXTENSIONS = new Set(["psd", "psb", "cr2", "cr3", "nef", "nrw", "arw", "srf", "sr2", "dng", "orf", "raf",
  "rw2", "pef", "exr", "heic", "heif", "hif"]);

export function isPhotoFileName(name) {
  const text = String(name || "");
  return text.includes(".") && PHOTO_EXTENSIONS.has(text.split(".").pop().toLowerCase());
}

/** The src of an image attachment: the converted preview for the formats above, the file itself otherwise. */
export function imageSource(file, client) {
  const url = client.fileUrl(file);
  if (!isPhotoFileName(file && file.name)) return url;
  return `${url}${url.includes("?") ? "&" : "?"}preview=true`;
}
