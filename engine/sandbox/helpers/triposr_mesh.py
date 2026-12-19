"""
Helper run in the "carlegid_media" environment (model3d.photo_python): one photograph of an object becomes a mesh with
TripoSR (MIT; the minimal model code in triposr/, the weights and configs read from the model folder, never
downloaded: TRANSFORMERS_OFFLINE / HF_HUB_OFFLINE are set and the task sandbox runs it with the network off).

    python triposr_mesh.py <photo> <output.glb> <model folder> <resolution> <device>

  1. the object: a photo with transparency keeps its alpha; otherwise the background is the colour of the photo's
     border (its median) and the object is what differs from it (a fixed threshold, no model: rembg is not used).
     The object is cropped, set on grey and padded to a square at 85 % (TripoSR's own framing). A border that is not
     plain is reported: the reconstruction then holds part of the background;
  2. TripoSR: the photo's features -> 3 planes -> the density on a resolution^3 grid (one slice at a time);
  3. the surface at TripoSR's threshold (25) by scikit-image's marching cubes (no torchmcubes), turned outwards,
     coloured at each vertex (no texture baking), Y up as glTF wants, written as a GLB (positions, normals, colours,
     indices).

Prints "@@RESULT {json}" at the end: {"ok": true, "file": ..., "vertices": n, "triangles": n, "background": ...,
"seconds": {...}, "peak_vram_mb": {...}, "device": ...} or {"ok": false, "error": "..."}. Never writes anything but
<output.glb>.
"""

import json
import os
import struct
import sys
import time

RESULT_PREFIX = "@@RESULT "
THRESHOLD = 25.0                 # TripoSR's density threshold of the surface
FOREGROUND_RATIO = 0.85          # TripoSR's framing: the object fills 85 % of the square
BORDER_PLAIN = 0.06              # mean distance (0-1) of the border pixels from their median: above = not plain
OBJECT_DISTANCE = 0.12           # a pixel this far (0-1, max over channels) from the background colour is the object


def say(data: dict) -> None:
    sys.stdout.write(RESULT_PREFIX + json.dumps(data) + "\n")
    sys.stdout.flush()


def prepare(photo: str):
    """The photo as TripoSR wants it (an RGB array 0-1, object on grey, square) and how its background was found."""
    import numpy as np
    from PIL import Image, ImageOps

    image = ImageOps.exif_transpose(Image.open(photo))
    rgba = np.asarray(image.convert("RGBA"), dtype=np.float32) / 255.0
    rgb, alpha = rgba[..., :3], rgba[..., 3]
    if alpha.min() < 1.0:
        mask, how = alpha > 0.5, "transparency"
    else:
        border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
        colour = np.median(border, axis=0)
        spread = float(np.abs(border - colour).max(axis=1).mean())
        mask = np.abs(rgb - colour).max(axis=2) > OBJECT_DISTANCE
        alpha = mask.astype(np.float32)
        how = "plain" if spread <= BORDER_PLAIN else "not plain"
    if mask.sum() < 64:
        raise ValueError("no object found in the photograph (it looks like a plain background)")
    rows, cols = np.where(mask)
    top, bottom, left, right = rows.min(), rows.max() + 1, cols.min(), cols.max() + 1
    grey = rgb * alpha[..., None] + 0.5 * (1.0 - alpha[..., None])
    crop = grey[top:bottom, left:right]
    side = int(max(crop.shape[:2]) / FOREGROUND_RATIO)
    square = np.full((side, side, 3), 0.5, dtype=np.float32)
    y, x = (side - crop.shape[0]) // 2, (side - crop.shape[1]) // 2
    square[y:y + crop.shape[0], x:x + crop.shape[1]] = crop
    return square, how


def surface(density, radius: float):
    """Vertices (in [-radius, radius]^3) and outward triangles of the density's surface at THRESHOLD."""
    import numpy as np
    from skimage.measure import marching_cubes

    resolution = density.shape[0]
    vertices, faces, _, _ = marching_cubes(density, level=THRESHOLD)
    vertices = vertices / (resolution - 1) * 2.0 * radius - radius
    a, b, c = (vertices[faces[:, k]] for k in range(3))
    if float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) < 0:      # signed volume: inward -> turned outwards
        faces = faces[:, ::-1]
    return vertices.astype(np.float32), np.ascontiguousarray(faces, dtype=np.uint32)


def normals_of(vertices, faces):
    import numpy as np

    normals = np.zeros_like(vertices)
    a, b, c = (vertices[faces[:, k]] for k in range(3))
    face_normals = np.cross(b - a, c - a)
    for k in range(3):
        np.add.at(normals, faces[:, k], face_normals)
    length = np.linalg.norm(normals, axis=1, keepdims=True)
    return (normals / np.where(length > 0, length, 1.0)).astype(np.float32)


def write_glb(path: str, vertices, faces, colours) -> None:
    """A minimal glTF 2.0 binary: one mesh, POSITION / NORMAL / COLOR_0 (float RGB) and uint32 indices."""
    import numpy as np

    normals = normals_of(vertices, faces)
    blobs = [vertices.tobytes(), normals.tobytes(), np.ascontiguousarray(colours, dtype=np.float32).tobytes(),
             faces.reshape(-1).tobytes()]
    views, offset = [], 0
    for index, blob in enumerate(blobs):
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(blob),
                      "target": 34963 if index == 3 else 34962})
        offset += len(blob) + (-len(blob)) % 4
    count = int(vertices.shape[0])
    accessors = [
        {"bufferView": 0, "componentType": 5126, "count": count, "type": "VEC3",
         "min": [float(v) for v in vertices.min(axis=0)], "max": [float(v) for v in vertices.max(axis=0)]},
        {"bufferView": 1, "componentType": 5126, "count": count, "type": "VEC3"},
        {"bufferView": 2, "componentType": 5126, "count": count, "type": "VEC3"},
        {"bufferView": 3, "componentType": 5125, "count": int(faces.size), "type": "SCALAR"},
    ]
    document = {
        "asset": {"version": "2.0", "generator": "TripoSR (CarlEgid triposr_mesh.py)"},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "name": "reconstruction"}],
        "meshes": [{"name": "reconstruction", "primitives": [
            {"attributes": {"POSITION": 0, "NORMAL": 1, "COLOR_0": 2}, "indices": 3, "material": 0}]}],
        "materials": [{"name": "vertex colours", "pbrMetallicRoughness": {
            "baseColorFactor": [1, 1, 1, 1], "metallicFactor": 0.0, "roughnessFactor": 0.9}}],
        "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": offset}],
    }
    text = json.dumps(document, separators=(",", ":")).encode("utf-8")
    text += b" " * ((-len(text)) % 4)
    binary = b"".join(blob + b"\0" * ((-len(blob)) % 4) for blob in blobs)
    with open(path, "wb") as handle:
        handle.write(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(text) + 8 + len(binary)))
        handle.write(struct.pack("<II", len(text), 0x4E4F534A) + text)
        handle.write(struct.pack("<II", len(binary), 0x004E4942) + binary)


def main(argv: list[str]) -> int:
    photo, target, folder, resolution, device = argv[0], argv[1], argv[2], int(argv[3]), argv[4]
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    if device == "cpu":
        os.environ["CUDA_VISIBLE_DEVICES"] = ""
    seconds: dict = {}
    started = time.monotonic()
    import numpy as np
    import torch

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from triposr.model import load

    if device == "cuda" and not torch.cuda.is_available():
        say({"ok": False, "error": "CUDA is not available in this environment"})
        return 1
    image, background = prepare(photo)
    seconds["prepare"] = round(time.monotonic() - started, 2)
    mark = time.monotonic()
    model = load(folder, device)
    if device == "cuda":
        torch.cuda.synchronize()
        torch.cuda.reset_peak_memory_stats()
    seconds["load"] = round(time.monotonic() - mark, 2)
    mark = time.monotonic()
    planes = model(torch.from_numpy(image).to(device))
    density = model.density_grid(planes, resolution).numpy()
    if device == "cuda":
        torch.cuda.synchronize()
    seconds["model"] = round(time.monotonic() - mark, 2)
    mark = time.monotonic()
    vertices, faces = surface(density, model.radius)
    if not len(faces):
        say({"ok": False, "error": "TripoSR found no surface in this photograph"})
        return 1
    _, colours = model.query(planes, torch.from_numpy(vertices).to(device))
    colours = colours.float().cpu().numpy()
    peak = {}
    if device == "cuda":
        peak = {"allocated": round(torch.cuda.max_memory_allocated() / 2**20),
                "reserved": round(torch.cuda.max_memory_reserved() / 2**20)}
    # TripoSR's frame (Z up) -> glTF's (Y up): (x, y, z) -> (-y, z, -x), the turn its own Gradio viewer applies (a
    # proper rotation: the triangles keep their winding)
    turned = np.stack((-vertices[:, 1], vertices[:, 2], -vertices[:, 0]), axis=1).astype(np.float32)
    seconds["surface"] = round(time.monotonic() - mark, 2)
    write_glb(target, turned, faces, colours)
    seconds["total"] = round(time.monotonic() - started, 2)
    say({"ok": True, "file": target, "vertices": int(len(turned)), "triangles": int(len(faces)),
         "background": background, "resolution": resolution, "seconds": seconds, "peak_vram_mb": peak,
         "device": device, "torch": torch.__version__})
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as exc:                      # the caller reads the reason from the result line
        say({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:800]})
        sys.exit(1)
