"""
Icon sets from one square picture (written by Pillow; .ico / .icns through engine/formats/graphics/icons.py):

- favicon: favicon.ico (16, 32, 48), favicon-16x16.png, favicon-32x32.png, apple-touch-icon.png (180),
  android-chrome-192x192.png, android-chrome-512x512.png, site.webmanifest and the <link> tags to paste;
- android: res/mipmap-<density>/ic_launcher.png (mdpi 48, hdpi 72, xhdpi 96, xxhdpi 144, xxxhdpi 192) and the
  512 px Play Store icon (adaptive icons need a separate foreground / background: said in the notes);
- ios: AppIcon.appiconset with the 1024 px single-size icon of current Xcode plus the legacy sizes, Contents.json;
  iOS refuses transparency, so the picture is flattened on the background colour (the note says when);
- macos: AppIcon.icns; windows: app.ico (16-256).

Small sizes of a detailed logo lose legibility: the notes flag sizes under 32 px for the user to check (a simplified
mark is the designer's fix).
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.domains.arts.graphics import DesignError

KINDS = ("favicon", "android", "ios", "macos", "windows")
ANDROID = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
# (point size, scale, idiom) of the legacy iOS / iPadOS sets
IOS_LEGACY = ((20, 2, "iphone"), (20, 3, "iphone"), (29, 2, "iphone"), (29, 3, "iphone"), (40, 2, "iphone"),
              (40, 3, "iphone"), (60, 2, "iphone"), (60, 3, "iphone"), (20, 1, "ipad"), (20, 2, "ipad"),
              (29, 1, "ipad"), (29, 2, "ipad"), (40, 1, "ipad"), (40, 2, "ipad"), (76, 1, "ipad"), (76, 2, "ipad"),
              (83.5, 2, "ipad"))


def _square(image, background=None):
    from PIL import Image

    from engine.formats.graphics.icons import squared

    picture = squared(image.convert("RGBA"))
    if background is not None:
        canvas = Image.new("RGBA", picture.size, tuple(background)[:3] + (255,))
        canvas.alpha_composite(picture)
        picture = canvas
    return picture


def _sized(picture, side: int):
    from PIL import Image

    return picture.resize((side, side), Image.Resampling.LANCZOS)


def write_set(image, kind: str, folder: Path, name: str = "App", background=(255, 255, 255)) -> dict:
    """Writes the set into `folder` (a new folder) and returns {files, notes, html?}."""
    from engine.formats.graphics.icons import write_icon

    if kind not in KINDS:
        raise DesignError(f"icon set: one of {', '.join(KINDS)}")
    folder.mkdir(parents=True, exist_ok=False)
    picture = _square(image)
    notes = []
    if min(image.size) < 512:
        notes.append(f"the source is only {image.width}x{image.height}: larger icons are enlarged (blurry); give "
                     "an SVG or a 1024 px picture")
    files: list[Path] = []
    result: dict = {}
    if kind == "favicon":
        target = folder / "favicon.ico"
        write_icon(picture, target, "ico", [16, 32, 48])
        files.append(target)
        for file_name, side in (("favicon-16x16.png", 16), ("favicon-32x32.png", 32), ("apple-touch-icon.png", 180),
                                ("android-chrome-192x192.png", 192), ("android-chrome-512x512.png", 512)):
            source = _square(image, background) if file_name == "apple-touch-icon.png" else picture
            target = folder / file_name
            _sized(source, side).save(target, "PNG", optimize=True)
            files.append(target)
        manifest = {"name": name, "short_name": name[:12], "icons": [
            {"src": "/android-chrome-192x192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/android-chrome-512x512.png", "sizes": "512x512", "type": "image/png"}],
            "theme_color": "#FFFFFF", "background_color": "#FFFFFF", "display": "standalone"}
        target = folder / "site.webmanifest"
        target.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        files.append(target)
        result["html"] = ('<link rel="icon" href="/favicon.ico" sizes="48x48">\n'
                          '<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32x32.png">\n'
                          '<link rel="icon" type="image/png" sizes="16x16" href="/favicon-16x16.png">\n'
                          '<link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png">\n'
                          '<link rel="manifest" href="/site.webmanifest">')
        notes.append("16 and 32 px are tiny: check the mark is still readable (a simplified mark often works better)")
    elif kind == "android":
        for density, side in ANDROID.items():
            target = folder / "res" / f"mipmap-{density}" / "ic_launcher.png"
            target.parent.mkdir(parents=True, exist_ok=True)
            _sized(picture, side).save(target, "PNG", optimize=True)
            files.append(target)
        target = folder / "playstore-icon.png"
        _sized(_square(image, background), 512).save(target, "PNG", optimize=True)
        files.append(target)
        notes.append("adaptive icons (Android 8+) need a 108 dp foreground and a background layer: the mark should "
                     "fit the inner 66 dp safe zone")
    elif kind == "ios":
        opaque = _square(image, background)
        if image.convert("RGBA").getchannel("A").getextrema()[0] < 255:
            notes.append("iOS icons cannot be transparent: the picture was flattened on "
                         "#{:02X}{:02X}{:02X}".format(*tuple(background)[:3]))
        appiconset = folder / "AppIcon.appiconset"
        appiconset.mkdir()
        entries = [{"filename": "icon-1024.png", "idiom": "universal", "platform": "ios", "size": "1024x1024"}]
        _sized(opaque, 1024).convert("RGB").save(appiconset / "icon-1024.png", "PNG", optimize=True)
        files.append(appiconset / "icon-1024.png")
        for points, scale, idiom in IOS_LEGACY:
            side = round(points * scale)
            file_name = f"icon-{points:g}@{scale}x-{idiom}.png"
            _sized(opaque, side).convert("RGB").save(appiconset / file_name, "PNG", optimize=True)
            files.append(appiconset / file_name)
            entries.append({"filename": file_name, "idiom": idiom, "size": f"{points:g}x{points:g}",
                            "scale": f"{scale}x"})
        entries.append({"filename": "icon-1024.png", "idiom": "ios-marketing", "size": "1024x1024", "scale": "1x"})
        contents = appiconset / "Contents.json"
        contents.write_text(json.dumps({"images": entries, "info": {"author": "CarlEgid", "version": 1}}, indent=2),
                            encoding="utf-8")
        files.append(contents)
    elif kind == "macos":
        target = folder / "AppIcon.icns"
        result["sizes"] = write_icon(picture, target, "icns")
        files.append(target)
    else:
        target = folder / "app.ico"
        result["sizes"] = write_icon(picture, target, "ico", [16, 24, 32, 48, 64, 128, 256])
        files.append(target)
    result.update({"kind": kind, "folder": str(folder), "files": [str(f.relative_to(folder)) for f in files],
                   "notes": notes})
    return result
