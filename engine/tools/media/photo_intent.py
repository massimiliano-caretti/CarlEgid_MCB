"""
A request for a PHOTO (the owner, 2026-11-25: a picture of her came out as a "3D realistic portrait"; "una foto" must
be a real photograph, at the best quality the computer allows).

  verdict(text)   True = a photo is asked ("una foto", "fotorealistica", "a realistic picture"), False = another
                  medium is asked (a drawing, an illustration, a cartoon, 3D, a render, a painting), None = neither
  wants_photo(request, prompt, of_self)   the decision every image path uses: the person's request first, then a
                  picture of the person herself (a photo unless another medium is asked), then the model's prompt

Deterministic, no model. The cues are user-input data in the nine interface languages (Italian first), matched on
lower-cased text: whole words for the spaced languages, anywhere for Chinese and Japanese. Three kinds of cue:
  STYLE   a medium that is never a photo (3D, render, CGI, cartoon, anime, illustration, watercolour, pixel art):
          it wins over a photo cue, the person asked for it
  PHOTO   a photograph, photorealistic, realistic, lifelike, a selfie
  MEDIUM  drawing or painting words that may also be what happens IN a photo ("a photo of a painter painting"):
          they mean another medium only when no photo cue is there
A STYLE or MEDIUM cue denied ("non un disegno", "not 3D", "senza effetto cartoon", "イラストじゃなくて") is a wish
for a real picture: it counts as a photo cue; a denied PHOTO cue ("non una foto") counts as nothing.
"""

from __future__ import annotations

import re

# Italian, English, Spanish, French, German, Portuguese, Russian (the shared stems: foto*, realistic*, illustra*...)
STYLE_WORDS = (
    # it
    r"3-?d|tridimensional\w*|render|rendering|renderizzat\w*|cgi|cartone animato|cartoni animati|cartoon\w*|"
    r"fumett\w*|manga|stile anime|anime style|anime-style|in anime|il+ustra\w*|acquerell\w*|acquarell\w*|a olio|"
    r"pixel art|vettorial\w*|clip-?art|low-?poly|caricatur\w*|arte digitale|stilizzat\w*|"
    r"stile (?:disney|pixar|ghibli|fumetto)|"
    # en
    r"rendered|renders|comics?|watercolou?rs?|oil painting|digital art|digital painting|concept art|vector art|"
    r"logos?|icons?|cel-?shaded|stylized|stylised|(?:disney|pixar|ghibli)(?: style)?|claymation|"
    # es / pt
    r"dibujos animados|desenhos? animados?|historieta|c[oó]mic|acuarela|aquarela|[oó]leo|quadrinhos|"
    r"arte digital|renderizad\w*|"
    # fr
    r"dessins? anim[ée]s?|bande dessin[ée]e|aquarelle|rendu 3d|art num[ée]rique|"
    # de
    r"zeichentrick\w*|aquarell\w*|karikatur\w*|digitale kunst|"
    # ru
    r"3д|рендер\w*|мульт\w*|аниме|комикс\w*|иллюстрац\w*|акварел\w*|карикатур\w*|цифров\w* искусств\w*"
)
PHOTO_WORDS = (
    # it (foto* also covers es / pt / de / ru-latin "foto"), en
    r"foto\w*|fotograf\w*|fotorealistic\w*|iperrealistic\w*|realistic\w*|immagin[ei] real[ei]|dal vero|"
    r"come (?:una )?(?:vera|vero)|selfie|scatt[oi]|"
    r"photo\w*|photograph\w*|photo-?real\w*|hyper-?realistic|realistic|lifelike|life-like|real-looking|"
    r"true[ -]to[ -]life|snapshots?|candid shots?|dslr|"
    # es / pt / fr / de
    r"fotorrealista\w*|hiperrealista\w*|hiper-realista\w*|realista\w*|selfi|"
    r"photographi\w*|photor[ée]aliste\w*|r[ée]aliste\w*|hyperr[ée]aliste\w*|"
    r"fotorealistisch\w*|realistisch\w*|lebensecht\w*|"
    # ru
    r"фото\w*|фотограф\w*|снимок|снимк\w*|фотореалистичн\w*|реалистичн\w*|селфи"
)
MEDIUM_WORDS = (
    r"disegn\w*|dipint\w*|dipingi\w*|dipinger\w*|pittur\w*|bozzett\w*|a matita|carboncino|"
    r"draw|draws|drawn|drawing|drawings|sketch\w*|painting|paintings|painted|paint|pencil|charcoal|"
    r"dib[uú]j\w*|pintura\w*|boceto\w*|desenh\w*|esbo[çc]o\w*|"
    r"dessin\w*|peinture\w*|croquis|esquisse\w*|"
    r"zeichn\w*|gezeichnet\w*|gem[äa]lde\w*|malerei\w*|skizze\w*|"
    r"рису\w*|нарису\w*|живопис\w*|эскиз\w*|набросо?к\w*"
)
# Chinese and Japanese: no spaces between words, matched anywhere
CJK_STYLE = r"插画|插图|卡通|漫画|动漫|动画|渲染|水彩|油画|像素|矢量|图标|三维|イラスト|アニメ|マンガ|カートゥーン|レンダリング|油絵|ピクセル|3dcg"
CJK_PHOTO = r"照片|相片|摄影|拍摄|写实|逼真|真实感|自拍|实拍|写真|フォト|実写|写実|リアル|自撮り|セルフィー|撮影"
CJK_MEDIUM = r"画一|画个|画张|画幅|帮我画|给我画|绘画|素描|手绘|草图|描いて|描く|スケッチ|鉛筆|絵"

_SPACED = re.compile(rf"(?<!\w)(?:(?P<style>{STYLE_WORDS})|(?P<photo>{PHOTO_WORDS})|(?P<medium>{MEDIUM_WORDS}))(?!\w)")
_CJK = re.compile(rf"(?P<style>{CJK_STYLE})|(?P<photo>{CJK_PHOTO})|(?P<medium>{CJK_MEDIUM})")
# A denial in the three words before a cue (spaced languages), or around it (Chinese before, Japanese after)
NEGATORS = re.compile(r"(?<!\w)(?:non|niente|senza|nessun\w*|né|evita\w*|not|no|without|never|avoid\w*|instead|"
                      r"rather|isn't|don't|sin|nada|ni|pas|sans|plutôt|nicht|kein\w*|ohne|não|nao|sem|nem|не|без|"
                      r"никак\w*|вместо)(?!\w)")
CJK_BEFORE = re.compile(r"(?:不要|不是|别|非|无|没有|不)$")
JA_AFTER = re.compile(r"^(?:じゃな|ではな|でなく|じゃなく|なし|ではない|は不要|はいらない)")
CLAUSE = re.compile(r"[.,;:!?\n。、！？]")
WINDOW_WORDS = 3


def _normal(text: str) -> str:
    return " ".join(str(text or "").replace("’", "'").lower().split())


def _denied(text: str, start: int, end: int, cjk: bool) -> bool:
    before = CLAUSE.split(text[:start])[-1]
    if cjk:
        return bool(CJK_BEFORE.search(before[-4:]) or JA_AFTER.search(text[end:end + 8]))
    return bool(NEGATORS.search(" ".join(before.split()[-WINDOW_WORDS:])))


def cues(text: str) -> dict[str, int]:
    """How many cues of each kind the text holds: {"style", "photo", "medium"} (a denied style / medium = photo)."""
    normal = _normal(text)
    found = {"style": 0, "photo": 0, "medium": 0}
    for pattern, cjk in ((_SPACED, False), (_CJK, True)):
        for match in pattern.finditer(normal):
            kind = match.lastgroup or ""
            if _denied(normal, match.start(), match.end(), cjk):
                if kind == "photo":                      # "non una foto": no cue at all
                    continue
                kind = "photo"
            found[kind] += 1
    return found


def verdict(text: str) -> bool | None:
    """True = a photo is asked, False = another medium, None = the text does not say."""
    found = cues(text)
    if found["style"]:
        return False
    if found["photo"]:
        return True
    return False if found["medium"] else None


def wants_photo(request: str, prompt: str = "", of_self: bool = False) -> bool:
    """A photo: the person's request says so; else a picture of the person herself (unless the request asks for
    another medium); else the model's own prompt says so (a photo prompt without 3D / drawing words)."""
    asked = verdict(request)
    if asked is not None:
        return asked
    if of_self:
        return True
    return bool(verdict(prompt))


__all__ = ["cues", "verdict", "wants_photo"]
