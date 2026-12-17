"""The words of a request for a 3D scene / animation / video or a Blender render (create_3d_scene; split from
keywords.py, which uses SCENE3D_REQUEST in OPTIONAL_KEYWORD_TOOLS). Multilingual user-input data (the languages of the
3D-model words in keywords.py), matched on the lower-cased request; the tool is offered only while scene3d.enabled
registered it, never as a semantic extra. A 3D print or a 3D model alone is create_3d_model's, not this."""

from __future__ import annotations

_3D = r"(?:3d|3-d|tridimensional\w*|dreidimensional\w*|трехмерн\w*|трёхмерн\w*|三维|立体)"
_MOVING = (r"(?:scen[ae]s?|video|v[ií]d[ée]os?|filmat\w*|film|movie|clips?|animat\w*|animaz\w*|animaci[oó]n|"
           r"anima[cç][aã]o|render\w*|cortometragg\w*|szenen?|animation\w*|видео|анимац\w*|сцен\w*|ролик\w*|"
           r"动画|视频|场景|渲染|アニメ\w*|動画|シーン|レンダ\w*)")
_BLENDER_WORK = r"(?:render\w*|video|v[ií]d[ée]o|animat\w*|animaz\w*|scen[ae]s?|filmat\w*|movie|clip)"
_SOLID = r"(?<![a-z0-9])" + _3D + r"(?![a-z0-9])"
_NOT_PRINT = r"(?![\w-]?(?:print|druck|stamp))"
SCENE3D_REQUEST = (rf"{_SOLID}.{{0,40}}{_MOVING}|{_MOVING}.{{0,40}}{_SOLID}{_NOT_PRINT}|"
                   rf"\bblender\b.{{0,40}}{_BLENDER_WORK}|{_BLENDER_WORK}.{{0,40}}\bblender\b|\bcreate_3d_scene\b")
