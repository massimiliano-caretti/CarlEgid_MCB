"""
Lottie animations (.json from Bodymovin / LottieFiles, .lottie = dotLottie zip with manifest.json + animations/):
the composition read, and frames drawn by CarlEgid's painter "as far as reasonable".

Read: version, size, frame rate, in / out points (duration), layers by kind (precomposition, solid, image, null,
shape, text...), their names and timing, assets (precompositions; images embedded or linked), fonts, markers, and
the features CarlEgid does not draw (masks, track mattes, effects, expressions, text, 3D).
Drawn: shape layers (groups, rectangles with rounded corners, ellipses, Bezier paths, fills, strokes, group and
layer transforms: anchor, position (also split X / Y), scale, rotation, opacity), solid layers, embedded images,
precompositions (with their start time), parenting, in / out points. Animated values are interpolated between
keyframes (hold keyframes respected; easing curves are approximated as linear). Gradients use their first colour.
Expressions are never evaluated: an expression is JavaScript, and CarlEgid runs no code from a file.
"""

from __future__ import annotations

import base64
import io
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.graphics import GraphicsError, check_pixels, check_size, guarded, limits
from engine.formats.graphics import raster

LAYER_KINDS = {0: "precomposition", 1: "solid", 2: "image", 3: "null", 4: "shape", 5: "text", 6: "audio",
               13: "camera", 15: "data"}
MAX_JSON_BYTES = 64 * 1024 * 1024
MAX_DEPTH = 12
MAX_DRAWN_ITEMS = 200_000     # layers + shape items visited for one frame: precompositions multiply a small file


@dataclass
class Lottie:
    data: dict
    name: str = ""
    version: str = ""
    width: int = 0
    height: int = 0
    fps: float = 0.0
    in_point: float = 0.0
    out_point: float = 0.0
    layers: list[dict] = field(default_factory=list)
    assets: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    container: str = "Lottie JSON"

    @property
    def frame_count(self) -> int:
        return max(0, int(math.ceil(self.out_point - self.in_point)))

    @property
    def duration_s(self) -> float:
        return (self.out_point - self.in_point) / self.fps if self.fps else 0.0


def _load_json(path: Path) -> tuple[dict, str]:
    check_size(path, MAX_JSON_BYTES)
    if Path(path).suffix.lower() == ".lottie":
        from engine.formats.common.safety import SafeZip, UnsafeDocument

        try:
            with SafeZip(path) as container:
                names = [n for n in container.namelist() if n.startswith("animations/") and n.endswith(".json")]
                if not names:
                    raise GraphicsError("dotLottie without animations/*.json")
                raw = container.read(sorted(names)[0], MAX_JSON_BYTES)
                return json.loads(raw.decode("utf-8-sig")), f"dotLottie ({len(names)} animations)"
        except UnsafeDocument as exc:
            raise GraphicsError(str(exc)) from exc
    return json.loads(Path(path).read_bytes().decode("utf-8-sig")), "Lottie JSON"


@guarded
def read_lottie(path: Path) -> Lottie:
    try:
        data, container = _load_json(path)
    except json.JSONDecodeError as exc:
        raise GraphicsError(f"not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or "layers" not in data or "fr" not in data:
        raise GraphicsError("not a Lottie animation (no layers / frame rate)")
    animation = Lottie(data, str(data.get("nm") or ""), str(data.get("v") or ""), int(data.get("w") or 0),
                       int(data.get("h") or 0), float(data.get("fr") or 0), float(data.get("ip") or 0),
                       float(data.get("op") or 0), list(data.get("layers") or []), container=container)
    check_pixels(animation.width or 1, animation.height or 1, "Lottie canvas")
    animation.assets = {str(a.get("id")): a for a in data.get("assets") or [] if isinstance(a, dict)}
    return animation


def _walk_layers(layers, assets, depth=0):
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        yield layer, depth
        if layer.get("ty") == 0 and depth < MAX_DEPTH:
            asset = assets.get(str(layer.get("refId")))
            if asset and asset.get("layers"):
                yield from _walk_layers(asset["layers"], assets, depth + 1)


def unsupported(animation: Lottie) -> list[str]:
    found = set()
    text = json.dumps(animation.data)[:20_000_000]
    for layer, _depth in _walk_layers(animation.layers, animation.assets):
        if layer.get("masksProperties"):
            found.add("masks")
        if layer.get("tt"):
            found.add("track mattes")
        if layer.get("ef"):
            found.add("effects")
        if layer.get("ty") == 5:
            found.add("text layers")
        if layer.get("ddd"):
            found.add("3D layers")
    if '"x":"' in text.replace(" ", "") or '"x": "' in text:
        found.add("expressions (never run)")
    for kind in ("gf", "gs"):
        if f'"ty":"{kind}"' in text.replace(" ", ""):
            found.add("gradients (first colour)")
    for kind, name in (("tm", "trim paths"), ("rp", "repeaters"), ("mm", "merge paths"), ("rd", "rounded corners"),
                       ("sr", "stars / polygons"), ("pb", "pucker / bloat"), ("tw", "twist"), ("zz", "zig zag")):
        if f'"ty":"{kind}"' in text.replace(" ", ""):
            found.add(name)
    return sorted(found)


def describe(path: Path, animation: Lottie) -> str:
    lines = [f"{animation.container} {Path(path).name}: \"{animation.name}\", {animation.width}x{animation.height}, "
             f"{animation.fps:g} fps, frames {animation.in_point:g}-{animation.out_point:g} "
             f"({animation.frame_count} frames, {animation.duration_s:.2f} s), Bodymovin version {animation.version or '?'}."]
    counts: dict[str, int] = {}
    for layer, _depth in _walk_layers(animation.layers, animation.assets):
        kind = LAYER_KINDS.get(layer.get("ty"), f"type {layer.get('ty')}")
        counts[kind] = counts.get(kind, 0) + 1
    lines.append("Layers (all compositions): " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    lines.append("Top-level layers (top first):")
    for layer in animation.layers[:80]:
        kind = LAYER_KINDS.get(layer.get("ty"), f"type {layer.get('ty')}")
        lines.append(f"  - {layer.get('nm') or '(unnamed)'}: {kind}, frames {layer.get('ip', 0):g}-{layer.get('op', 0):g}"
                     + (f", parent {layer.get('parent')}" if layer.get("parent") is not None else "")
                     + (" (hidden)" if layer.get("hd") else ""))
    images = [a for a in animation.assets.values() if a.get("p") and not a.get("layers")]
    precomps = [a for a in animation.assets.values() if a.get("layers")]
    if precomps or images:
        embedded = sum(1 for a in images if str(a.get("p", "")).startswith("data:") or a.get("e") == 1)
        lines.append(f"Assets: {len(precomps)} precompositions, {len(images)} images ({embedded} embedded, "
                     f"{len(images) - embedded} linked: not loaded)")
    fonts = (animation.data.get("fonts") or {}).get("list") or []
    if fonts:
        lines.append("Fonts: " + ", ".join(str(f.get("fFamily") or f.get("fName")) for f in fonts[:12]))
    markers = animation.data.get("markers") or []
    if markers:
        lines.append("Markers: " + ", ".join(f"{m.get('cm')} @{m.get('tm')}" for m in markers[:20]))
    missing = unsupported(animation)
    if missing:
        lines.append("Not drawn by CarlEgid's frames: " + ", ".join(missing))
    return "\n".join(lines)


def short_description(path: Path) -> str:
    animation = read_lottie(path)
    return (f"Lottie animation {animation.width}x{animation.height}, {animation.fps:g} fps, "
            f"{animation.duration_s:.1f} s, {len(animation.layers)} layers")


# --------------------------------------------------------------------------- #
# Animated values
# --------------------------------------------------------------------------- #

def _as_list(value) -> list:
    if isinstance(value, (int, float)):
        return [float(value)]
    if isinstance(value, list):
        return [float(v) if isinstance(v, (int, float)) else v for v in value]
    return value


def value_at(prop, t: float, default=None):
    """A Lottie property ({"a": 0, "k": value} or keyframes) at frame t."""
    if prop is None:
        return default
    if not isinstance(prop, dict):
        return prop
    if prop.get("s") is True and "x" in prop:                 # split position
        return [value_at(prop.get("x"), t, 0.0), value_at(prop.get("y"), t, 0.0)]
    keys = prop.get("k", default)
    if not (prop.get("a") and isinstance(keys, list) and keys and isinstance(keys[0], dict) and "t" in keys[0]):
        return keys
    if t <= keys[0]["t"]:
        return keys[0].get("s", keys[0].get("e", default))
    for index, key in enumerate(keys):
        nxt = keys[index + 1] if index + 1 < len(keys) else None
        if nxt is None or t < nxt["t"]:
            start = key.get("s")
            if start is None:
                return default
            if nxt is None or key.get("h") == 1:
                return start
            end = key.get("e", nxt.get("s", start))
            span = max(1e-6, nxt["t"] - key["t"])
            ratio = (t - key["t"]) / span
            return _mix(start, end, ratio)
    return keys[-1].get("s", default)


def _mix(start, end, ratio):
    if isinstance(start, list) and isinstance(end, list):
        if start and isinstance(start[0], dict):              # shape keyframes
            return [_mix_shape(a, b, ratio) for a, b in zip(start, end)]
        return [a + (b - a) * ratio if isinstance(a, (int, float)) and isinstance(b, (int, float)) else a
                for a, b in zip(start, end)]
    if isinstance(start, (int, float)) and isinstance(end, (int, float)):
        return start + (end - start) * ratio
    return start


def _mix_shape(a: dict, b: dict, ratio: float) -> dict:
    out = dict(a)
    for key in ("i", "o", "v"):
        if key in a and key in b and len(a[key]) == len(b[key]):
            out[key] = [[p + (q - p) * ratio for p, q in zip(u, w)] for u, w in zip(a[key], b[key])]
    return out


def _number(prop, t, default=0.0) -> float:
    value = value_at(prop, t, default)
    if isinstance(value, list):
        value = value[0] if value else default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _point(prop, t, default=(0.0, 0.0)) -> tuple[float, float]:
    value = value_at(prop, t, list(default))
    if isinstance(value, (int, float)):
        return float(value), float(value)
    if not isinstance(value, list) or len(value) < 2:
        return default
    return float(value[0]), float(value[1])


def transform_matrix(ks: dict | None, t: float) -> tuple[raster.Matrix, float]:
    """(matrix, opacity 0-1) of a layer / group transform: translate(p) rotate(r) scale(s) translate(-a)."""
    ks = ks or {}
    ax, ay = _point(ks.get("a"), t)
    px, py = _point(ks.get("p"), t)
    sx, sy = _point(ks.get("s"), t, (100.0, 100.0))
    rotation = _number(ks.get("r", ks.get("rz")), t)
    opacity = _number(ks.get("o"), t, 100.0) / 100
    matrix = raster.multiply(raster.translate(px, py), raster.multiply(
        raster.rotate(rotation), raster.multiply(raster.scale(sx / 100, sy / 100), raster.translate(-ax, -ay))))
    return matrix, max(0.0, min(1.0, opacity))


def _colour(prop, t, opacity: float) -> tuple:
    value = value_at(prop, t, [0, 0, 0, 1])
    if not isinstance(value, list) or len(value) < 3:
        value = [0, 0, 0, 1]
    scale = 255 if all(isinstance(v, (int, float)) and v <= 1 for v in value[:3]) else 1
    alpha = value[3] if len(value) > 3 and isinstance(value[3], (int, float)) else 1
    return tuple(max(0, min(255, int(round(float(v) * scale)))) for v in value[:3]) + (
        max(0, min(255, int(round(255 * float(alpha) * opacity)))),)


def _bezier(shape: dict) -> list[raster.SubPath]:
    vertices, ins, outs = shape.get("v") or [], shape.get("i") or [], shape.get("o") or []
    if not vertices:
        return []
    points = [tuple(vertices[0][:2])]
    count = len(vertices)
    segments = count if shape.get("c") else count - 1
    for index in range(segments):
        a = vertices[index]
        b = vertices[(index + 1) % count]
        out = outs[index] if index < len(outs) else [0, 0]
        inn = ins[(index + 1) % count] if (index + 1) % count < len(ins) else [0, 0]
        points += raster.cubic(tuple(a[:2]), (a[0] + out[0], a[1] + out[1]), (b[0] + inn[0], b[1] + inn[1]),
                               tuple(b[:2]))
    return [raster.SubPath(points, bool(shape.get("c")))]


# --------------------------------------------------------------------------- #
# Drawing
# --------------------------------------------------------------------------- #

class _Renderer:
    def __init__(self, animation: Lottie, painter: raster.Painter, base: raster.Matrix):
        self.animation = animation
        self.painter = painter
        self.base = base
        self.visited = 0

    def _over_budget(self) -> bool:
        self.visited += 1
        return self.visited > MAX_DRAWN_ITEMS

    def composition(self, layers: list, t: float, matrix: raster.Matrix, opacity: float, depth: int = 0) -> None:
        if depth > MAX_DEPTH:
            return
        by_index = {layer.get("ind"): layer for layer in layers if isinstance(layer, dict)}
        for layer in reversed(layers):                  # the first layer is on top: draw it last
            if self._over_budget():
                return
            if not isinstance(layer, dict) or layer.get("hd") or layer.get("td"):
                continue
            if not float(layer.get("ip", -1e9)) <= t < float(layer.get("op", 1e9)):
                continue
            local, alpha = self.layer_matrix(layer, by_index, t)
            local = raster.multiply(matrix, local)
            alpha *= opacity
            kind = layer.get("ty")
            if kind == 4:
                self.items(layer.get("shapes") or [], t, local, alpha, 0)
            elif kind == 1:
                colour = _hex_colour(layer.get("sc") or "#000000", alpha)
                self.painter.fill(raster.rect_path(0, 0, float(layer.get("sw") or 0), float(layer.get("sh") or 0)),
                                  colour, local)
            elif kind == 0:
                asset = self.animation.assets.get(str(layer.get("refId")))
                if asset and asset.get("layers"):
                    stretch = float(layer.get("sr") or 1) or 1
                    self.composition(asset["layers"], (t - float(layer.get("st") or 0)) / stretch, local, alpha,
                                     depth + 1)
            elif kind == 2:
                self.image(layer, local, alpha)

    def layer_matrix(self, layer: dict, by_index: dict, t: float, seen: int = 0) -> tuple[raster.Matrix, float]:
        matrix, opacity = transform_matrix(layer.get("ks"), t)
        parent = by_index.get(layer.get("parent")) if layer.get("parent") is not None else None
        if parent is not None and parent is not layer and seen < 32:
            parent_matrix, _parent_opacity = self.layer_matrix(parent, by_index, t, seen + 1)
            matrix = raster.multiply(parent_matrix, matrix)    # a parent's opacity is not inherited in Lottie
        return matrix, opacity

    def items(self, items: list, t: float, matrix: raster.Matrix, opacity: float, depth: int) -> list:
        """
        Draws a group's items (matrix = the parent's space -> canvas); returns the group's geometry in the parent's
        space, which the parent's own fills / strokes paint too.
        """
        if depth > 32:
            return []
        transform = next((i for i in items if isinstance(i, dict) and i.get("ty") == "tr"), None)
        own, own_opacity = transform_matrix(transform, t) if transform else (raster.IDENTITY, 1.0)
        matrix = raster.multiply(matrix, own)
        opacity *= own_opacity
        geometry: list[raster.SubPath] = []
        paints = []
        for item in items:
            if self._over_budget():
                break
            if not isinstance(item, dict) or item.get("hd"):
                continue
            kind = item.get("ty")
            if kind == "gr":
                geometry += self.items(item.get("it") or [], t, matrix, opacity, depth + 1)
            elif kind == "rc":
                cx, cy = _point(item.get("p"), t)
                w, h = _point(item.get("s"), t)
                r = _number(item.get("r"), t)
                geometry += raster.rect_path(cx - w / 2, cy - h / 2, w, h, r, r)
            elif kind == "el":
                cx, cy = _point(item.get("p"), t)
                w, h = _point(item.get("s"), t)
                if w > 0 and h > 0:
                    geometry += raster.ellipse_path(cx, cy, w / 2, h / 2)
            elif kind == "sh":
                shape = value_at(item.get("ks"), t, {})
                if isinstance(shape, list):
                    shape = shape[0] if shape else {}
                if isinstance(shape, dict):
                    geometry += _bezier(shape)
            elif kind in ("fl", "st", "gf", "gs"):
                paints.append(item)
        # Paints apply to the geometry above them; an earlier item is on top: the last paint is drawn first
        for paint in reversed(paints):
            kind = paint.get("ty")
            alpha = opacity * _number(paint.get("o"), t, 100.0) / 100
            if kind in ("fl", "st"):
                colour = _colour(paint.get("c"), t, alpha)
            else:
                colour = _gradient_first(paint, t, alpha)
            if kind in ("fl", "gf"):
                self.painter.fill(geometry, colour, matrix)
            else:
                self.painter.stroke(geometry, colour, _number(paint.get("w"), t, 1.0), matrix)
        return _moved(geometry, own)                     # in the parent group's space

    def image(self, layer: dict, matrix: raster.Matrix, opacity: float) -> None:
        from PIL import Image

        asset = self.animation.assets.get(str(layer.get("refId"))) or {}
        source = str(asset.get("p") or "")
        if not source.startswith("data:image/"):
            return                                       # linked images are never loaded
        try:
            raw = base64.b64decode(source.split(",", 1)[1])
            picture = Image.open(io.BytesIO(raw))
            picture.load()
        except (ValueError, OSError, IndexError):
            return
        self.painter.paste(picture, 0, 0, float(asset.get("w") or picture.width), float(asset.get("h") or picture.height),
                           matrix, opacity)


def _moved(paths: list[raster.SubPath], matrix: raster.Matrix) -> list[raster.SubPath]:
    if matrix == raster.IDENTITY:
        return paths
    return [raster.SubPath([raster.apply(matrix, *p) for p in sub.points], sub.closed) for sub in paths]


def _gradient_first(paint: dict, t: float, opacity: float) -> tuple:
    stops = value_at((paint.get("g") or {}).get("k"), t, [])
    if isinstance(stops, list) and len(stops) >= 4:
        return _colour([stops[1], stops[2], stops[3], 1], t, opacity)
    return (0, 0, 0, int(255 * opacity))


def _hex_colour(text: str, opacity: float) -> tuple:
    from PIL import ImageColor

    try:
        rgb = ImageColor.getrgb(text)[:3]
    except ValueError:
        rgb = (0, 0, 0)
    return (*rgb, int(255 * opacity))


def render_frame(animation: Lottie, frame: float, max_px: int = 800, background=None):
    """The animation at frame number `frame` as an RGBA image (longest side at most max_px)."""
    width, height = animation.width or 512, animation.height or 512
    factor = min(1.0, max_px / max(width, height)) if max_px else 1.0
    out_w, out_h = max(1, round(width * factor)), max(1, round(height * factor))
    painter = raster.Painter(out_w, out_h, background, supersample=2)
    base = raster.scale(factor)
    _Renderer(animation, painter, base).composition(animation.layers, frame, base, 1.0)
    return painter.result()


def frame_numbers(animation: Lottie, count: int | None = None) -> list[float]:
    """Frame numbers from in to out point: every frame, or `count` evenly spread."""
    total = animation.frame_count
    if total <= 0:
        return [animation.in_point]
    budget = min(count or total, total, limits().max_frames)
    step = total / budget
    return [animation.in_point + i * step for i in range(budget)]
