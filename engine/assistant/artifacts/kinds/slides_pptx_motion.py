"""
A slide's motion in the .pptx (slides_motion.py): its transition as PowerPoint's own <p:transition> (fade, push,
zoom) and its builds as entrance animations in <p:timing>, one click each, in the page's order: a text box whole or
a paragraph at a time (build="p"), then the charts and shapes; appear, fade and fly in from the bottom are
PowerPoint's presets 1, 10 and 2 (subtype 4), so PowerPoint and LibreOffice Impress list them by their own names.
python-pptx has no API for either: the XML is written here, in the order the schema wants (after <p:clrMapOvr>).

  apply(page, slide, regions, objects)   regions {region: [shape id]} and objects [[shape id]] as drawn
"""

from __future__ import annotations

from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls, qn

TRANSITION_XML = {"fade": "<p:fade/>", "slide": '<p:push dir="l"/>', "zoom": '<p:zoom dir="in"/>'}
PRESETS = {"appear": (1, 0), "fade": (10, 0), "fly": (2, 4)}           # presetID, presetSubtype
DURATION_MS = 500


class _Ids:
    def __init__(self) -> None:
        self.last = 2                          # 1 the root, 2 the main sequence

    def __call__(self) -> int:
        self.last += 1
        return self.last


def _target(spid: int, paragraph: int | None) -> str:
    if paragraph is None:
        return f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
    return (f'<p:tgtEl><p:spTgt spid="{spid}"><p:txEl><p:pRg st="{paragraph}" end="{paragraph}"/></p:txEl>'
            '</p:spTgt></p:tgtEl>')


def _anim(ids: _Ids, target: str, name: str, start: str, end: str) -> str:
    return (f'<p:anim calcmode="lin" valueType="num"><p:cBhvr additive="base"><p:cTn id="{ids()}" dur="{DURATION_MS}" '
            f'fill="hold"/>{target}<p:attrNameLst><p:attrName>{name}</p:attrName></p:attrNameLst></p:cBhvr>'
            f'<p:tavLst><p:tav tm="0"><p:val><p:strVal val="{start}"/></p:val></p:tav><p:tav tm="100000"><p:val>'
            f'<p:strVal val="{end}"/></p:val></p:tav></p:tavLst></p:anim>')


def _effect(ids: _Ids, effect: str, target: str, first: bool) -> str:
    preset, subtype = PRESETS[effect]
    own = ids()                                # ids in the document's order, as PowerPoint writes them
    behaviours = (f'<p:set><p:cBhvr><p:cTn id="{ids()}" dur="1" fill="hold"><p:stCondLst><p:cond delay="0"/>'
                  f'</p:stCondLst></p:cTn>{target}<p:attrNameLst><p:attrName>style.visibility</p:attrName>'
                  '</p:attrNameLst></p:cBhvr><p:to><p:strVal val="visible"/></p:to></p:set>')
    if effect == "fade":
        behaviours += (f'<p:animEffect transition="in" filter="fade"><p:cBhvr><p:cTn id="{ids()}" '
                       f'dur="{DURATION_MS}"/>{target}</p:cBhvr></p:animEffect>')
    elif effect == "fly":
        behaviours += (_anim(ids, target, "ppt_x", "#ppt_x", "#ppt_x")
                       + _anim(ids, target, "ppt_y", "1+#ppt_h/2", "#ppt_y"))
    node = "clickEffect" if first else "withEffect"
    return (f'<p:par><p:cTn id="{own}" presetID="{preset}" presetClass="entr" presetSubtype="{subtype}" '
            f'fill="hold" grpId="0" nodeType="{node}"><p:stCondLst><p:cond delay="0"/></p:stCondLst>'
            f'<p:childTnLst>{behaviours}</p:childTnLst></p:cTn></p:par>')


def _click(ids: _Ids, effects: list[tuple[str, str]]) -> str:
    """One click: its effects together (the first on the click, the others with it)."""
    outer, inner = ids(), ids()
    body = "".join(_effect(ids, effect, target, at == 0) for at, (effect, target) in enumerate(effects))
    return (f'<p:par><p:cTn id="{outer}" fill="hold"><p:stCondLst><p:cond delay="indefinite"/></p:stCondLst>'
            f'<p:childTnLst><p:par><p:cTn id="{inner}" fill="hold"><p:stCondLst><p:cond delay="0"/></p:stCondLst>'
            f'<p:childTnLst>{body}</p:childTnLst></p:cTn></p:par></p:childTnLst></p:cTn></p:par>')


def _timing(clicks: list[str], builds: str) -> str:
    return (f'<p:timing {nsdecls("p")}><p:tnLst><p:par><p:cTn id="1" dur="indefinite" restart="never" '
            'nodeType="tmRoot"><p:childTnLst><p:seq concurrent="1" nextAc="seek"><p:cTn id="2" dur="indefinite" '
            f'nodeType="mainSeq"><p:childTnLst>{"".join(clicks)}</p:childTnLst></p:cTn><p:prevCondLst>'
            '<p:cond evt="onPrev" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:prevCondLst><p:nextCondLst>'
            '<p:cond evt="onNext" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:nextCondLst></p:seq>'
            f'</p:childTnLst></p:cTn></p:par></p:tnLst>{f"<p:bldLst>{builds}</p:bldLst>" if builds else ""}</p:timing>')


def _place(page, element) -> None:
    """After <p:clrMapOvr> (or <p:cSld>), before <p:timing> / <p:extLst>: the schema's order."""
    root = page._element
    anchor = root.find(qn("p:clrMapOvr"))
    if anchor is None:
        anchor = root.find(qn("p:cSld"))
    anchor.addnext(element)


def apply(page, slide, regions: dict[str, list[int]], objects: list[list[int]]) -> None:
    shapes = {shape.shape_id: shape for shape in page.shapes}
    ids, clicks, builds = _Ids(), [], []
    entries = [(item["effect"], regions.get(item["region"], []), bool(item.get("each"))) for item in slide.builds]
    entries += [(item["build"], made, False) for item, made in zip(slide.objects, objects) if item.get("build")]
    for effect, made, each in entries:
        made = [spid for spid in made if spid in shapes]
        if not made:
            continue
        texts = [spid for spid in made if getattr(shapes[spid], "has_text_frame", False)]
        if each and len(made) == 1 and texts:
            count = len(shapes[made[0]].text_frame.paragraphs)
            clicks += [_click(ids, [(effect, _target(made[0], paragraph))]) for paragraph in range(count)]
            builds.append(f'<p:bldP spid="{made[0]}" grpId="0" build="p"/>')
            continue
        clicks.append(_click(ids, [(effect, _target(spid, None)) for spid in made]))
        for spid in made:
            if spid in texts:
                builds.append(f'<p:bldP spid="{spid}" grpId="0" animBg="1"/>')
            elif shapes[spid]._element.tag == qn("p:graphicFrame"):
                builds.append(f'<p:bldGraphic spid="{spid}" grpId="0"><p:bldAsOne/></p:bldGraphic>')
    if clicks:
        _place(page, parse_xml(_timing(clicks, "".join(builds))))
    if slide.transition in TRANSITION_XML:
        _place(page, parse_xml(f'<p:transition {nsdecls("p")} spd="med">{TRANSITION_XML[slide.transition]}'
                               '</p:transition>'))
