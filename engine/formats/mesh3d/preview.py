"""
PNG previews of 3D models: an orthographic 3/4 view rendered with numpy and Pillow (no GPU, no OpenGL).

The camera looks from the front-right, above (azimuth 45 degrees, elevation about 35), at the model in Z-up
coordinates (Y-up formats such as OBJ and glTF are turned first). Rasterisation is a real z-buffer done in numpy:
the triangles are grouped by the size of their screen bounding box (powers of two), every group tests its candidate
pixels against the three edge functions in one vectorised step, and the nearest fragment per pixel wins
(lexsort by pixel then depth). Shading is flat: part colour x (ambient + diffuse from a light near the camera),
two-sided. The image is drawn at twice the size and reduced (anti-aliasing), with the size of the model written
at the bottom. G-code toolpaths are drawn as lines coloured by height.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from engine.formats.mesh3d.mesh import Model, fmt_number

DEFAULT_COLOR = (0.62, 0.68, 0.78, 1.0)
BACKGROUND = (246, 247, 249)
MAX_PREVIEW_TRIANGLES = 400_000
FRAGMENT_BATCH = 3_000_000          # candidate pixels evaluated per numpy step (memory bound, not machine bound)
SUPERSAMPLE = 2
LARGE_TRIANGLE_PX = 64
MAX_LARGE_FRAGMENTS = 60_000_000    # pixels tested for the large triangles together (a hostile mesh of thousands of
                                    # screen-sized triangles would otherwise take hours)
PALETTE = [(0.90, 0.36, 0.30), (0.30, 0.58, 0.86), (0.40, 0.72, 0.40), (0.96, 0.74, 0.25), (0.62, 0.44, 0.78),
           (0.30, 0.74, 0.74), (0.90, 0.52, 0.70), (0.60, 0.60, 0.60)]


def z_up(vertices: np.ndarray, up_axis: str) -> np.ndarray:
    """Coordinates turned so that Z is up (Y-up: x, -z, y)."""
    if up_axis.upper() == "Y":
        return np.stack([vertices[..., 0], -vertices[..., 2], vertices[..., 1]], axis=-1)
    return vertices


def _camera(azimuth_deg: float = 45.0, elevation_deg: float = 35.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    azimuth, elevation = np.radians(azimuth_deg), np.radians(elevation_deg)
    # eye direction from the target: front (-Y) and right (+X), above
    eye = np.array([np.sin(azimuth) * np.cos(elevation), -np.cos(azimuth) * np.cos(elevation), np.sin(elevation)])
    right = np.cross([0.0, 0.0, 1.0], eye)
    right /= np.linalg.norm(right)
    up = np.cross(eye, right)
    return eye, right, up


def _fit(points: np.ndarray, right: np.ndarray, up: np.ndarray, width: int, height: int, margin: float):
    sx, sy = points @ right, points @ up
    low_x, high_x, low_y, high_y = sx.min(), sx.max(), sy.min(), sy.max()
    span = max((high_x - low_x) / max(1.0, width * (1 - 2 * margin)), (high_y - low_y) / max(1.0, height * (1 - 2 * margin)))
    scale = 1.0 / span if span > 0 else 1.0
    centre = ((low_x + high_x) / 2, (low_y + high_y) / 2)
    return scale, centre


def rasterize(screen: np.ndarray, depth: np.ndarray, colors: np.ndarray, width: int, height: int) -> np.ndarray:
    """
    screen (T, 3, 2) pixel coordinates, depth (T, 3) larger = nearer, colors (T, 3) 0-255.
    Returns an (height, width, 3) uint8 image (background where nothing was drawn).
    """
    image = np.empty((height * width, 3), dtype=np.uint8)
    image[:] = BACKGROUND
    zbuffer = np.full(height * width, -np.inf)
    if not len(screen):
        return image.reshape(height, width, 3)
    low = np.floor(screen.min(axis=1)).astype(np.int64)
    high = np.ceil(screen.max(axis=1)).astype(np.int64)
    visible = (high[:, 0] >= 0) & (high[:, 1] >= 0) & (low[:, 0] < width) & (low[:, 1] < height)
    low, high = np.maximum(low, 0), np.minimum(high, [width - 1, height - 1])
    span = np.maximum(high - low + 1, 1).max(axis=1)
    bucket = np.where(span <= 1, 1, 2 ** np.ceil(np.log2(np.maximum(span, 1))).astype(np.int64))
    groups = []
    large_budget = MAX_LARGE_FRAGMENTS
    for size in np.unique(bucket[visible]):
        members = np.nonzero(visible & (bucket == size))[0]
        if size <= LARGE_TRIANGLE_PX:
            grid = np.arange(size * size)
            step = max(1, FRAGMENT_BATCH // int(size * size))
            groups += [(members[start:start + step], (grid % size)[None, :], (grid // size)[None, :])
                       for start in range(0, len(members), step)]
        else:                                  # large triangles (few): one at a time over their own bounding box
            for position, index in enumerate(members):
                w, h = high[index] - low[index] + 1
                large_budget -= int(w) * int(h)
                if large_budget < 0:
                    break                      # the rest of the huge triangles is not drawn
                grid = np.arange(int(w) * int(h))
                groups.append((members[position:position + 1], (grid % w)[None, :], (grid // w)[None, :]))
    for chosen, gx, gy in groups:
        tri = screen[chosen]
        px = low[chosen, 0:1] + gx
        py = low[chosen, 1:2] + gy
        cx, cy = px + 0.5, py + 0.5
        x0, y0 = tri[:, 0, 0:1], tri[:, 0, 1:2]
        x1, y1 = tri[:, 1, 0:1], tri[:, 1, 1:2]
        x2, y2 = tri[:, 2, 0:1], tri[:, 2, 1:2]
        area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        w0 = (x1 - cx) * (y2 - cy) - (x2 - cx) * (y1 - cy)
        w1 = (x2 - cx) * (y0 - cy) - (x0 - cx) * (y2 - cy)
        w2 = area - w0 - w1
        sign = np.sign(area)
        inside = (w0 * sign >= 0) & (w1 * sign >= 0) & (w2 * sign >= 0) & (area != 0)
        inside &= (px < width) & (py < height) & (px <= high[chosen, 0:1]) & (py <= high[chosen, 1:2])
        if not inside.any():
            continue
        safe_area = np.where(area == 0, 1.0, area)
        d = depth[chosen]
        z = (w0 * d[:, 0:1] + w1 * d[:, 1:2] + w2 * d[:, 2:3]) / safe_area
        rows, cols = np.nonzero(inside)
        pixel = py[rows, cols] * width + px[rows, cols]
        fragment_z = z[rows, cols]
        fragment_tri = chosen[rows]
        order = np.lexsort((-fragment_z, pixel))           # per pixel, nearest first
        pixel, fragment_z, fragment_tri = pixel[order], fragment_z[order], fragment_tri[order]
        first = np.ones(len(pixel), dtype=bool)
        first[1:] = pixel[1:] != pixel[:-1]
        pixel, fragment_z, fragment_tri = pixel[first], fragment_z[first], fragment_tri[first]
        nearer = fragment_z > zbuffer[pixel]
        zbuffer[pixel[nearer]] = fragment_z[nearer]
        image[pixel[nearer]] = colors[fragment_tri[nearer]]
    return image.reshape(height, width, 3)


def _shade(triangles: np.ndarray, base: np.ndarray, eye: np.ndarray) -> np.ndarray:
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    length = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.divide(normals, length, out=np.zeros_like(normals), where=length > 0)
    light = eye + np.array([-0.35, 0.0, 0.55])
    light /= np.linalg.norm(light)
    intensity = 0.32 + 0.68 * np.abs(normals @ light)
    return np.clip(base[:, :3] * intensity[:, None] * 255, 0, 255).astype(np.uint8)


def _caption(image, text: str):
    from PIL import ImageDraw

    draw = ImageDraw.Draw(image)
    try:
        box = draw.textbbox((0, 0), text)
        text_width = box[2] - box[0]
    except AttributeError:
        text_width = len(text) * 6
    draw.text(((image.width - text_width) / 2, image.height - 18), text, fill=(70, 74, 82))
    return image


def render_model(model: Model, output: Path, width: int = 640, height: int = 480) -> Path:
    """Renders the model into a PNG file (output) and returns its path."""
    from PIL import Image

    chunks, bases = [], []
    for index, part in enumerate(model.parts):
        if not len(part.faces):
            continue
        colour = part.color or (PALETTE[index % len(PALETTE)] + (1.0,) if len(model.parts) > 1 else DEFAULT_COLOR)
        chunks.append(part.vertices[part.faces])
        bases.append(np.tile(np.array(colour[:4] if len(colour) >= 4 else (*colour, 1.0), dtype=np.float64), (len(part.faces), 1)))
    if not chunks:
        raise ValueError("nothing to draw")
    triangles = z_up(np.concatenate(chunks), model.up_axis)
    base = np.concatenate(bases)
    if len(triangles) > MAX_PREVIEW_TRIANGLES:                  # evenly thinned: enough for a thumbnail
        keep = np.linspace(0, len(triangles) - 1, MAX_PREVIEW_TRIANGLES).astype(np.int64)
        triangles, base = triangles[keep], base[keep]
    big_w, big_h = width * SUPERSAMPLE, height * SUPERSAMPLE
    eye, right, up = _camera()
    scale, centre = _fit(triangles.reshape(-1, 3), right, up, big_w, big_h - 40 * SUPERSAMPLE, 0.06)
    screen = np.stack([(triangles @ right - centre[0]) * scale + big_w / 2,
                       (big_h - 40 * SUPERSAMPLE) / 2 - (triangles @ up - centre[1]) * scale], axis=-1)
    pixels = rasterize(screen, triangles @ eye, _shade(triangles, base, eye), big_w, big_h)
    image = Image.fromarray(pixels).resize((width, height), Image.LANCZOS)
    flat = triangles.reshape(-1, 3)
    size = flat.max(axis=0) - flat.min(axis=0)
    unit = model.units or "units"
    _caption(image, f"{fmt_number(size[0])} x {fmt_number(size[1])} x {fmt_number(size[2])} {unit}  |  "
                    f"{len(model.parts)} part{'s' if len(model.parts) != 1 else ''}")
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output, "PNG")
    return output


def render_toolpath(segments: np.ndarray, output: Path, width: int = 640, height: int = 480) -> Path:
    """G-code preview: the extruding segments as lines coloured from blue (first layer) to orange (top)."""
    from PIL import Image, ImageDraw

    if not len(segments):
        raise ValueError("no extruding moves to draw")
    big_w, big_h = width * SUPERSAMPLE, height * SUPERSAMPLE
    eye, right, up = _camera()
    flat = segments.reshape(-1, 3)
    scale, centre = _fit(flat, right, up, big_w, big_h - 40 * SUPERSAMPLE, 0.06)
    image = Image.new("RGB", (big_w, big_h), BACKGROUND)
    draw = ImageDraw.Draw(image)
    order = np.argsort((segments[:, :, :] @ eye).mean(axis=1))          # far first
    z_low, z_high = flat[:, 2].min(), flat[:, 2].max()
    for index in order:
        a, b = segments[index]
        t = 0.0 if z_high == z_low else (max(a[2], b[2]) - z_low) / (z_high - z_low)
        colour = (int(60 + 180 * t), int(110 + 40 * t), int(220 - 170 * t))
        points = [((p @ right - centre[0]) * scale + big_w / 2, (big_h - 40 * SUPERSAMPLE) / 2 - (p @ up - centre[1]) * scale)
                  for p in (a, b)]
        draw.line(points, fill=colour, width=SUPERSAMPLE)
    image = image.resize((width, height), Image.LANCZOS)
    size = flat.max(axis=0) - flat.min(axis=0)
    _caption(image, f"toolpath {fmt_number(size[0])} x {fmt_number(size[1])} x {fmt_number(size[2])} mm")
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output, "PNG")
    return output


def render_file(path: Path, output: Path, width: int = 640, height: int = 480) -> Path:
    """Preview of a 3D file: a mesh file, or the toolpath of a G-code file."""
    from engine.formats.mesh3d.formats_info import gcode_toolpath
    from engine.formats.mesh3d.readers import MESH_SUFFIXES, read_model

    suffix = path.suffix.lower()
    if suffix in MESH_SUFFIXES:
        return render_model(read_model(path), output, width, height)
    if suffix in (".gcode", ".gco", ".g"):
        return render_toolpath(gcode_toolpath(path), output, width, height)
    raise ValueError(f"no preview for {suffix} files")
