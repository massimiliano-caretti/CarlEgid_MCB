"""The words of a request for a 3D scene / animation / video or a Blender render (create_3d_scene; split from
keywords.py, which uses SCENE3D_REQUEST in OPTIONAL_KEYWORD_TOOLS). Multilingual user-input data (the languages of the
3D-model words in keywords.py), matched on the lower-cased request; the tool is offered only while scene3d.enabled
registered it, never as a semantic extra. A 3D print or a 3D model alone is create_3d_model's, not this.
ASSET3D_REQUEST: searching or downloading a 3D model, an HDRI or a texture online, or a catalogue by name
(find_3d_asset / fetch_3d_asset, registered with scene3d and assets3d on; create_3d_scene also enables
find_3d_asset when its scene lacked something, so "sì, cercalo" after it needs no words of its own)."""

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

_FIND = (r"(?:cerc\w*|trov\w*|scaric\w*|search\w*|find|look(?:ing)? for|download\w*|get|fetch|cherch\w*|"
         r"trouv\w*|t[ée]l[ée]charg\w*|busc\w*|descarg\w*|baix\w*|procur\w*|such\w*|find\w*|herunterlad\w*|lade\w*)")
_ASSET = (r"(?:model(?:l)?[oiea]?s? (?:3d|tridimensional\w*)|3d[- ]?model\w*|mod[eè]les? 3d|modelos? 3d|"
          r"3d[- ]?modell\w*|assets? 3d|3d[- ]?assets?|hdris?\b|textur\w*)")
ASSET3D_REQUEST = (rf"{_FIND}.{{0,50}}{_ASSET}|{_ASSET}.{{0,50}}(?:online|on line|sul web|in rete|en ligne|im netz|"
                   rf"da internet|from the web)|\b(?:sketchfab|poly ?haven|ambientcg)\b|\b(?:find|fetch)_3d_asset\b")
# keywords.OPTIONAL_KEYWORD_TOOLS entries: a 3D video rendered by Blender (scene3d), 3D assets from the web (assets3d)
KEYWORD_TOOLS = [(SCENE3D_REQUEST, ("create_3d_scene",)), (ASSET3D_REQUEST, ("find_3d_asset", "fetch_3d_asset"))]
