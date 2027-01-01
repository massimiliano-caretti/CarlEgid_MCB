"""
Plant and disease identification from photos.

  local (default)   an image classifier exported to ONNX and its labels file (one label per line, or a JSON list),
                    run OFFLINE with onnxruntime: the photo is centre-cropped, resized to the model's input (its
                    size read from the ONNX session, e.g. 518 px species / 224 px disease; the setting
                    agriculture.model_input_size only for a dynamic input), normalised (ImageNet mean / std), and
                    the softmax top-k of the output with one score per label (a model may also return its
                    features) is returned with the confidence of each candidate. Two models: species and disease
                    (agriculture.plant_model / plant_labels, disease_model / disease_labels). CarlEgid downloads none:
                    the user chooses one (licence checked) and installs it once.
  Pl@ntNet API      only with the user's consent (a photo leaves the computer) and the user's own API key
                    (my.plantnet.org, SecretStore: PLANTNET_API_KEY or data/secrets/plantnet_api_key).
Every result carries the candidates and their confidences, never one "answer"; any candidate that is an EU priority
quarantine pest (treatments.quarantine_matches) carries the official-service warning.
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.domains.everyday.agriculture import AgricultureError

PLANTNET_URL = "https://my-api.plantnet.org/v2/identify/{project}"
ORGANS = ("auto", "leaf", "flower", "fruit", "bark", "habit", "other")


def load_labels(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        if isinstance(data, dict):                     # {"0": "label", ...}
            return [str(data[k]) for k in sorted(data, key=lambda k: int(k))]
        return [str(v) for v in data]
    return [line.strip() for line in text.splitlines() if line.strip()]


def preprocess(image_path: Path, size: int, mean: tuple[float, ...], std: tuple[float, ...]):
    """A (1, 3, size, size) float32 array: centre crop, resize, scale to 0-1, normalise."""
    import numpy as np
    from PIL import Image, ImageOps

    if image_path.suffix.lower() in (".heic", ".heif"):
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError as exc:
            raise AgricultureError("HEIC photo: pillow-heif is not installed (convert the photo to JPEG, or install "
                                   "pillow-heif)") from exc
    with Image.open(image_path) as image:
        image = ImageOps.exif_transpose(image).convert("RGB")
        side = min(image.size)
        left, top = (image.width - side) // 2, (image.height - side) // 2
        image = image.crop((left, top, left + side, top + side)).resize((size, size), Image.BILINEAR)
        array = np.asarray(image, dtype=np.float32) / 255.0
    array = (array - np.array(mean, dtype=np.float32)) / np.array(std, dtype=np.float32)
    return array.transpose(2, 0, 1)[None, ...].astype(np.float32)


def input_size(session, fallback: int) -> int:
    """
    The square side of the model's image input, read from the ONNX session (NCHW: [batch, 3, H, W]); the fallback
    (setting agriculture.model_input_size) only when the model declares a dynamic or non-square size. Each model has
    its own: the PlantNet species model takes 518 px, the disease model 224 px.
    """
    shape = list(getattr(session.get_inputs()[0], "shape", None) or [])
    if len(shape) == 4 and isinstance(shape[2], int) and shape[2] > 0 and shape[2] == shape[3]:
        return int(shape[2])
    return int(fallback)


def _class_scores(outputs: list, classes: int):
    """The output with one score per label: the first one when it fits, else the first of the right size (a model
    may also return its features, e.g. [logits, features] or [features, logits])."""
    import numpy as np

    flat = [np.asarray(out).reshape(-1) for out in outputs]
    for scores in flat:
        if len(scores) == classes:
            return scores
    sizes = ", ".join(str(len(s)) for s in flat)
    raise AgricultureError(f"the model gives {sizes} values per output but the labels file has {classes} labels")


def classify(image_path: Path, model_path: Path, labels_path: Path, top_k: int = 5, size: int = 224,
             mean: tuple[float, ...] = (0.485, 0.456, 0.406), std: tuple[float, ...] = (0.229, 0.224, 0.225),
             session_factory=None) -> list[dict]:
    """Top-k candidates {label, confidence} of the local ONNX classifier (session_factory: tests inject a fake).
    `size` is only the fallback for a model without a fixed input size (input_size)."""
    import numpy as np

    labels = load_labels(labels_path)
    if session_factory is None:
        import onnxruntime
        session = onnxruntime.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
    else:
        session = session_factory(str(model_path))
    tensor = preprocess(image_path, input_size(session, size), mean, std)
    name = session.get_inputs()[0].name
    logits = _class_scores(session.run(None, {name: tensor}), len(labels))
    if not (np.all(logits >= 0) and abs(float(logits.sum()) - 1) < 1e-3):      # logits: softmax
        exp = np.exp(logits - logits.max())
        logits = exp / exp.sum()
    order = np.argsort(-logits)[:max(1, int(top_k))]
    return [{"label": labels[i], "confidence": round(float(logits[i]), 4)} for i in order]


def parse_plantnet(data: dict, top_k: int = 5) -> list[dict]:
    out = []
    for item in (data.get("results") or [])[:top_k]:
        species = item.get("species") or {}
        out.append({"label": species.get("scientificNameWithoutAuthor") or species.get("scientificName") or "?",
                    "confidence": round(float(item.get("score") or 0), 4),
                    "common_names": (species.get("commonNames") or [])[:3],
                    "family": (species.get("family") or {}).get("scientificNameWithoutAuthor")})
    return out


async def plantnet(image_path: Path, api_key: str, organ: str = "auto", project: str = "all", lang: str = "en",
                   top_k: int = 5, timeout: float = 60.0, url_template: str = PLANTNET_URL) -> list[dict]:
    import httpx

    if organ not in ORGANS:
        raise AgricultureError(f"organ: one of {', '.join(ORGANS)}")
    url = url_template.format(project=project)
    async with httpx.AsyncClient(timeout=timeout) as client:
        with image_path.open("rb") as handle:
            response = await client.post(url, params={"api-key": api_key, "lang": lang, "nb-results": top_k},
                                         files={"images": (image_path.name, handle, "image/jpeg")},
                                         data={"organs": organ})
    if response.status_code == 404:
        return []                                        # Pl@ntNet: "Species not found"
    if response.status_code >= 400:
        raise AgricultureError(f"Pl@ntNet answered {response.status_code}: {response.text[:200]}")
    return parse_plantnet(response.json(), top_k)
