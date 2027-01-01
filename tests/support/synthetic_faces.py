"""
Synthetic test pictures for the likeness guard (TODO_LIST OBJ-4): drawn faces and drawn objects, made with Pillow at
test time. No photograph of a real person is used anywhere: the faces are geometric drawings (an oval, hair, brows,
eyes, a nose shadow, a mouth) in five skin tones.
"""

from __future__ import annotations

from pathlib import Path

SKINS = ((230, 190, 170), (205, 165, 140), (160, 110, 80), (110, 70, 50), (70, 45, 35))


def face(size: int = 120, skin=SKINS[1], background=(70, 90, 120)):
    """A drawn face, `size` pixels high, on a plain background twice as large."""
    from PIL import Image, ImageDraw, ImageFilter

    side = size * 2
    image = Image.new("RGB", (side, side), background)
    draw = ImageDraw.Draw(image)
    cx = cy = side // 2
    draw.ellipse([cx - size * 0.38, cy - size * 0.50, cx + size * 0.38, cy + size * 0.52], fill=skin)
    draw.chord([cx - size * 0.40, cy - size * 0.56, cx + size * 0.40, cy + size * 0.10], 180, 360, fill=(40, 30, 25))
    for sign in (-1, 1):
        x = cx + sign * size * 0.20
        draw.rectangle([x - size * 0.10, cy - size * 0.15, x + size * 0.10, cy - size * 0.11], fill=(60, 40, 30))
        eye = cx + sign * size * 0.17
        draw.ellipse([eye - size * 0.08, cy - size * 0.07, eye + size * 0.08, cy + size * 0.01], fill=(240, 240, 240))
        draw.ellipse([eye - size * 0.035, cy - size * 0.065, eye + size * 0.035, cy + size * 0.005], fill=(30, 20, 20))
    draw.polygon([(cx, cy - size * 0.02), (cx - size * 0.06, cy + size * 0.17), (cx + size * 0.06, cy + size * 0.17)],
                 fill=(180, 140, 115))
    draw.ellipse([cx - size * 0.13, cy + size * 0.26, cx + size * 0.13, cy + size * 0.32], fill=(150, 70, 70))
    return image.filter(ImageFilter.GaussianBlur(size / 60))


def objects() -> dict:
    """Drawn pictures without any face: what a photo-to-3D request usually shows, and a few textures."""
    import numpy as np
    from PIL import Image, ImageDraw

    found = {}
    cube = Image.new("RGB", (512, 512), (200, 200, 210))
    draw = ImageDraw.Draw(cube)
    draw.polygon([(150, 200), (300, 150), (400, 220), (250, 280)], fill=(180, 60, 60))
    draw.polygon([(150, 200), (250, 280), (250, 430), (150, 350)], fill=(120, 40, 40))
    draw.polygon([(250, 280), (400, 220), (400, 370), (250, 430)], fill=(90, 30, 30))
    found["cube"] = cube
    mug = Image.new("RGB", (480, 480), (235, 235, 230))
    draw = ImageDraw.Draw(mug)
    draw.rectangle([140, 140, 320, 380], fill=(40, 90, 160))
    draw.ellipse([140, 120, 320, 160], fill=(30, 70, 130))
    draw.arc([290, 190, 390, 320], -90, 90, fill=(40, 90, 160), width=22)
    found["mug"] = mug
    chair = Image.new("RGB", (400, 600), (225, 220, 210))
    draw = ImageDraw.Draw(chair)
    draw.rectangle([110, 80, 290, 300], fill=(120, 80, 40))
    draw.rectangle([100, 300, 300, 340], fill=(110, 70, 35))
    for x in (110, 270):
        draw.rectangle([x, 340, x + 20, 560], fill=(90, 60, 30))
    found["chair"] = chair
    ramp = np.tile(np.linspace(0, 255, 640, dtype=np.uint8), (480, 1))
    found["gradient"] = Image.fromarray(np.stack([ramp, ramp[:, ::-1], np.full_like(ramp, 128)], axis=2))
    board = (np.indices((480, 640)).sum(axis=0) // 40 % 2 * 255).astype(np.uint8)
    found["checkerboard"] = Image.fromarray(board).convert("RGB")
    found["noise"] = Image.fromarray(np.random.default_rng(0).integers(0, 256, (480, 640, 3), dtype=np.uint8))
    return found


def save(image, folder: Path, name: str) -> Path:
    path = Path(folder) / name
    image.save(path)
    return path
