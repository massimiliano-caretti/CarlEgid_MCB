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
_FAR = r".{0,220}"          # "un'animazione di ..., fatta con blender": the program's name alone is clear enough
SCENE3D_REQUEST = (rf"{_SOLID}.{{0,40}}{_MOVING}|{_MOVING}.{{0,40}}{_SOLID}{_NOT_PRINT}|"
                   rf"\bblender\b{_FAR}{_BLENDER_WORK}|{_BLENDER_WORK}{_FAR}\bblender\b|\bcreate_3d_scene\b")

_FIND = (r"(?:cerc\w*|trov\w*|scaric\w*|search\w*|find|look(?:ing)? for|download\w*|get|fetch|cherch\w*|"
         r"trouv\w*|t[ée]l[ée]charg\w*|busc\w*|descarg\w*|baix\w*|procur\w*|such\w*|find\w*|herunterlad\w*|lade\w*)")
_ASSET = (r"(?:model(?:l)?[oiea]?s? (?:3d|tridimensional\w*)|3d[- ]?model\w*|mod[eè]les? 3d|modelos? 3d|"
          r"3d[- ]?modell\w*|assets? 3d|3d[- ]?assets?|hdris?\b|textur\w*)")
ASSET3D_REQUEST = (rf"{_FIND}.{{0,50}}{_ASSET}|{_ASSET}.{{0,50}}(?:online|on line|sul web|in rete|en ligne|im netz|"
                   rf"da internet|from the web)|\b(?:sketchfab|poly ?haven|ambientcg)\b|\b(?:find|fetch)_3d_asset\b")
# keywords.OPTIONAL_KEYWORD_TOOLS entries: a 3D video rendered by Blender (scene3d), 3D assets from the web (assets3d)
KEYWORD_TOOLS = [(SCENE3D_REQUEST, ("create_3d_scene",)), (ASSET3D_REQUEST, ("find_3d_asset", "fetch_3d_asset"))]

# A 3D video takes the job of the video generators (displacement.py): with create_3d_scene offered, a SCENE3D_REQUEST
# turn leaves out generate_video (ComfyUI's AI video, the image-to-video path included) and generate_image (the
# tool's MP4 comes with its own poster), unless the request asks in so many words for an AI-generated video
# (AI_VIDEO: both stay) or, for generate_image, also for a still picture (STILL_PICTURE). Multilingual user-input
# data (it, en, fr, es, pt, de, ru, zh, ja), matched on the lower-cased request. The bare "ai" / "ia" / "ki" count
# only after a preposition or before "generated" / "video": Italian "ai" is also "to the".
_AI_NAME = (r"(?:intelligenza artificiale|artificial intelligence|intelligence artificielle|inteligencia artificial|"
            r"intelig[eê]ncia artificial|k[üu]nstliche\w* intelligenz|искусственн\w* интеллект\w*|人工智能|人工知能)")
_AI_SHORT = r"(?:ia|ai|ki|ии)"
_BY = (r"(?:\b(?:con|com|tramite|mediante|usando|with|by|using|via|through|avec|par|por|mit|durch|von|при помощи|с)"
       r"\s+(?:l'|la\s+|el\s+|a\s+|les?\s+|die\s+|der\s+|an\s+)?|\b(?:dall|dell|all|coll|de\s+l|par\s+l)')")
AI_VIDEO = (rf"{_AI_NAME}|{_BY}{_AI_SHORT}\b|\b{_AI_SHORT}[- ]?(?:generat\w*|generiert\w*|g[ée]n[ée]r[ée]\w*|"
            r"generad\w*|gerad\w*|videos?\b|vid[ée]os?\b)|generativ\w*|g[ée]n[ée]rati[fv]\w*|генератив\w*|生成式|"
            r"text[- ]?to[- ]?video|txt2vid|\bt2v\b|image[- ]?to[- ]?video|img2vid|\bi2v\b|"
            r"da (?:un'?\s*)?immagine a video|\bdiffusion\w*|\bcomfy\w*|\bwan ?2\b|\bwan ?2\.\d|\bltx\w*|\bhunyuan\w*|"
            r"stable video|\bsora\b|\bveo ?\d?\b|\brunway\b|\bkling\b|\bgenerate_video\b")
STILL_PICTURE = (r"\bimmagin[ei]\b|\bfoto(?:s|grafi\w*)?\b|\bimages?\b|\bpictures?\b|\bphotos?\b|photograph\w*|"
                 r"\bposters?\b|\blocandin\w*|\bcopertin\w*|\bcover\b|thumbnail|\bminiatur\w*|wallpaper|"
                 r"\billustra\w*|\bdisegn[oi]\b|\bdrawings?\b|\bdipint\w*|\bpaintings?\b|\britratt\w*|\bportraits?\b|"
                 r"\bbild(?:er)?\b|\bimagen(?:es)?\b|\bimage[mn]s?\b|\bdessins?\b|\baffiches?\b|\bcartel\w*|"
                 r"изображени\w*|картин\w*|фото\w*|постер\w*|图片|图像|照片|海报|画像|写真|ポスター|\bgenerate_image\b")
SCENE3D_NOTE = ("A 3D video, animation or render is made with create_3d_scene (Blender): not with code, not with "
                "generate_video.")
DISPLACES = {"intent": SCENE3D_REQUEST, "takers": ("create_3d_scene",), "coding": True, "note": SCENE3D_NOTE,
             "rivals": {"generate_video": AI_VIDEO, "generate_image": f"{AI_VIDEO}|{STILL_PICTURE}"}}
