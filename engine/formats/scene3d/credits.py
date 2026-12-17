"""
Credits of the downloaded assets a 3D video shows (docs/SCENE3D.md "Assets from the web"). An asset whose licence
asks for attribution (CC BY) is credited in three places, all automatic: the tool's answer, the MP4's own metadata
(the iTunes-style "description" and "copyright" tags ffmpeg writes while encoding, beside the AI-generated mark that
engine/storage/ai_mark.py adds afterwards; read by ffprobe, players and mutagen) and, with assets3d.credits_card on,
a credits card at the end of the video. A CC0 asset needs none: its provenance is still listed in the answer.

    line(credit) -> str                         "Horse" by Jane Doe (page), CC BY 4.0 (licence URL), via Sketchfab; ...
    metadata(credits) -> {"description", "copyright"} | {}    the MP4 tags (only the credits that need attribution)
    card(path, size, credits) -> Path           the credits card, a PNG of the video's size (Pillow)
    card_inputs(card, fps, seconds, width, height) -> (input args, filter)   ffmpeg: frames, then the card
    tag_png(path, tags)                         the poster with the same credits (PNG "Description", "Copyright")
"""

from __future__ import annotations

import textwrap
from pathlib import Path

CHANGES = "placed, scaled, lit and animated in a 3D scene"
MAX_TAG = 2000                                    # characters of one MP4 tag (several credits are joined)
CATALOGUES = {"sketchfab": "Sketchfab", "polyhaven": "Poly Haven", "ambientcg": "ambientCG"}


def line(credit: dict) -> str:
    """One credit in the TASL form (title, author, source, licence) and what was changed."""
    title = f"\"{credit.get('name') or credit.get('id')}\" by {credit.get('author') or 'unknown author'}"
    if credit.get("page"):
        title += f" ({credit['page']})"
    licence = str(credit.get("licence") or "licence unknown")
    if credit.get("licence_url"):
        licence += f" ({credit['licence_url']})"
    source = str(credit.get("source") or "")
    via = f", via {CATALOGUES.get(source, source)}" if source else ""
    return f"{title}, {licence}{via}; changes: {CHANGES}"


def needed(credits: list[dict]) -> list[dict]:
    """The credits whose licence asks for attribution."""
    return [credit for credit in credits if credit.get("attribution")]


def metadata(credits: list[dict]) -> dict[str, str]:
    """The MP4 tags of the credits that need attribution ({} when none does)."""
    shown = needed(credits)
    if not shown:
        return {}
    text = "3D model credits: " + " | ".join(line(credit) for credit in shown)
    owners = "; ".join(f"{c.get('name') or c.get('id')} (c) {c.get('author') or 'unknown author'}, "
                       f"{c.get('licence') or 'licence unknown'}" for c in shown)
    return {"description": text[:MAX_TAG], "copyright": owners[:MAX_TAG]}


def card(path: Path, size: tuple[int, int], credits: list[dict]) -> Path:
    """The end card: "3D model credits" and one wrapped paragraph per credit, light text on a dark ground."""
    from PIL import Image, ImageDraw, ImageFont

    width, height = max(2, int(size[0]) // 2 * 2), max(2, int(size[1]) // 2 * 2)
    image = Image.new("RGB", (width, height), (18, 18, 22))
    draw = ImageDraw.Draw(image)

    def font(points: int):
        try:
            return ImageFont.load_default(size=max(8, points))
        except (TypeError, OSError):                   # an old Pillow or no FreeType: the bitmap font
            return ImageFont.load_default()

    title, body = font(height // 14), font(height // 30)
    margin, y = width // 14, height // 9
    draw.text((margin, y), "3D model credits", font=title, fill=(240, 240, 240))
    y += height // 8
    columns = max(20, int((width - 2 * margin) / max(1.0, height / 60)))
    for credit in needed(credits):
        for text in textwrap.wrap(line(credit), columns):
            if y > height - margin:
                break
            draw.text((margin, y), text, font=body, fill=(210, 210, 210))
            y += int(height / 24)
        y += int(height / 40)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    return path


def card_inputs(card_path: Path, fps: int, seconds: float, width: int, height: int) -> tuple[list[str], str]:
    """ffmpeg's second input (the card held for `seconds`) and the filter that appends it to the frames."""
    inputs = ["-loop", "1", "-framerate", str(fps), "-t", f"{max(0.5, float(seconds)):g}", "-i", str(card_path)]
    even = f"{max(2, width // 2 * 2)}:{max(2, height // 2 * 2)}"
    graph = (f"[0:v]scale={even},setsar=1,format=yuv420p[a];[1:v]scale={even},setsar=1,format=yuv420p[b];"
             "[a][b]concat=n=2:v=1:a=0[v]")
    return inputs, graph


def tag_png(path: Path, tags: dict[str, str]) -> None:
    """The PNG rewritten with the credits as text chunks (lossless: the pixels stay the same)."""
    from PIL import Image, PngImagePlugin

    info = PngImagePlugin.PngInfo()
    for key, value in (("Description", tags.get("description", "")), ("Copyright", tags.get("copyright", ""))):
        if value:
            info.add_itxt(key, value)
    with Image.open(path) as image:
        image.load()
        image.save(path, pnginfo=info)
