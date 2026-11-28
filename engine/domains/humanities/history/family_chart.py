"""
Family-tree charts drawn with Pillow from a gedcom.Tree (GEDCOM or Gramps): nothing is invented, a missing parent is
an empty dashed box.

  ancestors    pedigree chart: the person on the left, parents to the right, up to MAX_GENERATIONS generations
               (father above, mother below; each generation halves the height of its slots)
  descendants  top-down tree: children under their parent, each subtree as wide as its leaves, up to
               MAX_GENERATIONS generations and MAX_NODES people (the rest is counted in the title)
Boxes carry the name, the life years and the id (the same id the GEDCOM file uses, so a box can be checked).
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.humanities.history.gedcom import Person, Tree

MAX_GENERATIONS = 6
MAX_NODES = 60
SUPERSAMPLE_MAX_LEAVES = 12        # wider descendant charts are drawn without supersampling (memory)
BOX_W, BOX_H, GAP_X, GAP_Y, MARGIN = 210, 46, 40, 14, 30
SCALE = 2
MALE, FEMALE, OTHER = (225, 236, 247), (248, 228, 234), (236, 236, 236)


def _font(size: int, scale: int = SCALE):
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size * scale)
    except TypeError:
        return ImageFont.load_default()


def _box(draw, x: float, y: float, person: Person | None, fonts, s: int = SCALE) -> None:
    rect = [x * s, y * s, (x + BOX_W) * s, (y + BOX_H) * s]
    if person is None:
        for i in range(int(x), int(x + BOX_W), 8):
            draw.line([(i * s, y * s), (min(i + 4, x + BOX_W) * s, y * s)], fill=(170, 170, 170), width=s)
            draw.line([(i * s, (y + BOX_H) * s), (min(i + 4, x + BOX_W) * s, (y + BOX_H) * s)], fill=(170, 170, 170),
                      width=s)
        draw.text(((x + 8) * s, (y + 15) * s), "unknown", fill=(150, 150, 150), font=fonts[1])
        return
    fill = MALE if person.sex == "M" else FEMALE if person.sex == "F" else OTHER
    draw.rounded_rectangle(rect, radius=6 * s, fill=fill, outline=(120, 130, 145), width=s)
    draw.text(((x + 8) * s, (y + 6) * s), person.display[:30], fill=(25, 25, 25), font=fonts[0])
    detail = " ".join(part for part in (person.life(), person.id.strip("@")) if part)
    draw.text(((x + 8) * s, (y + 26) * s), detail[:36], fill=(90, 90, 90), font=fonts[1])


def ancestors_chart(tree: Tree, root_id: str, target: Path, generations: int = 4) -> Path:
    from PIL import Image, ImageDraw

    generations = max(1, min(MAX_GENERATIONS, int(generations)))
    slots = 2 ** (generations - 1)
    height = MARGIN * 2 + 30 + slots * (BOX_H + GAP_Y)
    width = MARGIN * 2 + generations * (BOX_W + GAP_X)
    image = Image.new("RGB", (width * SCALE, height * SCALE), (250, 250, 252))
    draw = ImageDraw.Draw(image)
    fonts = (_font(13), _font(11))
    root = tree.people.get(root_id)
    draw.text((MARGIN * SCALE, 10 * SCALE), f"Ancestors of {root.display if root else root_id}", fill=(30, 30, 30),
              font=_font(16))
    top = MARGIN + 30
    usable = slots * (BOX_H + GAP_Y)
    level = [root_id]
    positions: list[list[tuple[float, float]]] = []
    for generation in range(generations):
        count = 2 ** generation
        slot = usable / count
        x = MARGIN + generation * (BOX_W + GAP_X)
        row = []
        for index, person_id in enumerate(level):
            y = top + slot * index + (slot - BOX_H) / 2
            _box(draw, x, y, tree.people.get(person_id) if person_id else None, fonts)
            row.append((x, y))
            if generation:
                px, py = positions[-1][index // 2]
                draw.line([((px + BOX_W) * SCALE, (py + BOX_H / 2) * SCALE), ((x - GAP_X / 2) * SCALE,
                           (py + BOX_H / 2) * SCALE), ((x - GAP_X / 2) * SCALE, (y + BOX_H / 2) * SCALE),
                           (x * SCALE, (y + BOX_H / 2) * SCALE)], fill=(140, 150, 165), width=SCALE)
        positions.append(row)
        nxt = []
        for person_id in level:
            father = mother = ""
            person = tree.people.get(person_id) if person_id else None
            if person is not None:
                for family_id in person.famc[:1]:
                    family = tree.families.get(family_id)
                    if family:
                        father, mother = family.husband, family.wife
            nxt += [father, mother]
        level = nxt
    image = image.resize((width, height), Image.LANCZOS)
    image.save(target, "PNG")
    return target


def descendants_chart(tree: Tree, root_id: str, target: Path, generations: int = 3) -> Path:
    from PIL import Image, ImageDraw

    generations = max(1, min(MAX_GENERATIONS, int(generations)))
    nodes: list[tuple[str, int, str]] = []            # (person id, depth, parent id)
    queue = [(root_id, 0, "")]
    seen = set()
    skipped = 0
    while queue:
        person_id, depth, parent = queue.pop(0)
        if person_id in seen:
            continue
        if len(nodes) >= MAX_NODES:
            skipped += 1
            continue
        seen.add(person_id)
        nodes.append((person_id, depth, parent))
        if depth + 1 < generations:
            queue += [(child, depth + 1, person_id) for child in tree.children(person_id)]
    kids: dict[str, list[str]] = {}
    for person_id, _, parent in nodes:
        if parent:
            kids.setdefault(parent, []).append(person_id)
    leaves: dict[str, int] = {}

    def count(person_id: str) -> int:
        if person_id not in leaves:
            leaves[person_id] = max(1, sum(count(child) for child in kids.get(person_id, [])))
        return leaves[person_id]

    total = count(root_id)
    depth_of = {person_id: depth for person_id, depth, _ in nodes}
    max_depth = max(depth_of.values()) if depth_of else 0
    scale = SCALE if total <= SUPERSAMPLE_MAX_LEAVES else 1
    width = MARGIN * 2 + total * (BOX_W + GAP_Y)
    height = MARGIN * 2 + 30 + (max_depth + 1) * (BOX_H + 50)
    image = Image.new("RGB", (width * scale, height * scale), (250, 250, 252))
    draw = ImageDraw.Draw(image)
    fonts = (_font(13, scale), _font(11, scale))
    root = tree.people.get(root_id)
    title = f"Descendants of {root.display if root else root_id}" + (f" ({skipped} more not drawn)" if skipped else "")
    draw.text((MARGIN * scale, 10 * scale), title, fill=(30, 30, 30), font=_font(16, scale))
    where: dict[str, tuple[float, float]] = {}

    def place(person_id: str, left: float, depth: int) -> None:
        span = leaves[person_id] * (BOX_W + GAP_Y)
        x = left + (span - BOX_W) / 2
        y = MARGIN + 30 + depth * (BOX_H + 50)
        where[person_id] = (x, y)
        offset = left
        for child in kids.get(person_id, []):
            place(child, offset, depth + 1)
            offset += leaves[child] * (BOX_W + GAP_Y)

    place(root_id, MARGIN, 0)
    for person_id, (x, y) in where.items():
        for child in kids.get(person_id, []):
            cx, cy = where[child]
            mid = y + BOX_H + 25
            draw.line([((x + BOX_W / 2) * scale, (y + BOX_H) * scale), ((x + BOX_W / 2) * scale, mid * scale),
                       ((cx + BOX_W / 2) * scale, mid * scale), ((cx + BOX_W / 2) * scale, cy * scale)],
                      fill=(140, 150, 165), width=scale)
    for person_id, (x, y) in where.items():
        _box(draw, x, y, tree.people.get(person_id), fonts, scale)
    if scale != 1:
        image = image.resize((width, height), Image.LANCZOS)
    image.save(target, "PNG")
    return target
