"""
Mockups: a design placed on a photo (a T-shirt, a sign, a screen, a box side) through a perspective transform.

The four corners of the area on the photo (top-left, top-right, bottom-right, bottom-left, in photo pixels) and the
corners of the design define a homography, solved exactly by numpy from the 8 linear equations; Pillow then warps the
design. Blend "multiply" lets the photo's folds and shading show through (fabric, paper); "normal" lays the design
over it (screens, signs). The placement is the geometry the user (or the vision model looking at the photo) gives:
the result says which corners were used.
"""

from __future__ import annotations

from engine.domains.arts.graphics import DesignError

BLENDS = ("normal", "multiply", "screen")


def perspective_coefficients(output_corners: list, input_corners: list) -> list[float]:
    """Pillow PERSPECTIVE coefficients mapping output (photo) points to input (design) points."""
    import numpy as np

    if len(output_corners) != 4 or len(input_corners) != 4:
        raise DesignError("four corners are needed")
    rows, values = [], []
    for (x, y), (u, v) in zip(output_corners, input_corners):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        values += [u, v]
    try:
        solution = np.linalg.solve(np.array(rows, dtype=float), np.array(values, dtype=float))
    except np.linalg.LinAlgError as exc:
        raise DesignError("the four corners are degenerate (three on a line, or repeated)") from exc
    return [float(value) for value in solution]


def place(photo, design, corners: list, blend: str = "multiply", opacity: float = 1.0):
    """The photo (RGB) with the design warped into the quadrilateral `corners`."""
    import numpy as np
    from PIL import Image

    if blend not in BLENDS:
        raise DesignError(f"blend: one of {', '.join(BLENDS)}")
    try:
        quad = [(float(x), float(y)) for x, y in corners]
    except (TypeError, ValueError) as exc:
        raise DesignError("corners: [[x, y] x 4] in photo pixels: top-left, top-right, bottom-right, bottom-left") \
            from exc
    base = photo.convert("RGB")
    art = design.convert("RGBA")
    source = [(0, 0), (art.width, 0), (art.width, art.height), (0, art.height)]
    coefficients = perspective_coefficients(quad, source)
    warped = art.transform(base.size, Image.Transform.PERSPECTIVE, coefficients, Image.Resampling.BICUBIC,
                           fillcolor=(0, 0, 0, 0))
    photo_array = np.asarray(base, dtype=np.float64) / 255
    art_array = np.asarray(warped, dtype=np.float64) / 255
    alpha = art_array[..., 3:4] * max(0.0, min(1.0, float(opacity)))
    colours = art_array[..., :3]
    if blend == "multiply":
        colours = colours * photo_array
    elif blend == "screen":
        colours = 1 - (1 - colours) * (1 - photo_array)
    result = photo_array * (1 - alpha) + colours * alpha
    covered = float((art_array[..., 3] > 0.5).mean())
    return Image.fromarray(np.round(result * 255).astype(np.uint8), "RGB"), {
        "corners": [[round(x, 1), round(y, 1)] for x, y in quad], "blend": blend, "opacity": opacity,
        "photo_px": list(base.size), "design_px": list(art.size), "photo_area_covered_percent": round(100 * covered, 2)}
