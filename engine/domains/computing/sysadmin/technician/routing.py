"""
Which requests are a technician case. Two uses:

  TRIGGERS     the trigger phrases the sysadmin agent gains while sysadmin.technician is on
               (engine/domains/framework/registry.py SWITCHED_TRIGGERS): a SYMPTOM of a device the system does not
               give ("the webcam is connected but the app does not see it"), never the device's name alone, so an
               informative question ("how does a UVC webcam work?"), "look at me through the webcam" or the home's
               security cameras (the cameras agent) are not taken
  case_for()   in a sysadmin run, the case sys_hardware runs for the request (or for the module it was given)

A new case (audio, Wi-Fi...) adds its triggers and its entry here and its module next to webcam.py: the chat, the
gate and the permissions are not touched.
"""

from __future__ import annotations

import re

_CAM = r"(?:web ?cam(?:era)?|videocamera(?: del (?:pc|portatile|computer))?|telecamera (?:del|integrata nel) " \
       r"(?:pc|portatile|computer)|(?:laptop|built-in|integrated|usb) camera|camera (?:of|on) (?:my|the) " \
       r"(?:laptop|pc|computer)|/dev/video\d{1,2})"
_NOT_SEEN_IT = r"non (?:la |lo |li )?(?:vede|vedono|rileva|rilevano|riconosce|riconoscono|trova|trovano|mostra)" \
               r"|non (?:funziona|va|si accende|parte|viene (?:vista|rilevata|riconosciuta))"
_NOT_SEEN_EN = r"(?:is|was|isn't|is not|not) (?:being )?(?:detected|recogni[sz]ed|found|listed|showing|working)" \
               r"|(?:doesn't|does not|won't|will not|can't|cannot) (?:see|find|detect|show|work|turn on|open|access)" \
               r"|no (?:picture|image|video|signal)|black (?:screen|picture|image)|stopped working"
WEBCAM = (
    rf"re:\b{_CAM}\b[^.?!\n]{{0,80}}(?:{_NOT_SEEN_IT}|{_NOT_SEEN_EN})",
    rf"re:\b(?:{_NOT_SEEN_IT}|can't see|cannot see|doesn't see|does not see|won't see|can't find|cannot find|"
    rf"doesn't find|does not find|doesn't detect|does not detect)\b[^.?!\n]{{0,40}}\b(?:la |the |my )?{_CAM}\b",
    r"re:\bno (?:webcam|camera|video device)s? (?:found|detected|available)\b",
    r"re:\bnessuna (?:webcam|videocamera|fotocamera) (?:trovata|rilevata|disponibile)\b",
)
TRIGGERS: tuple[str, ...] = WEBCAM
CASES = {"webcam": WEBCAM}
CASE_MODULES = {"webcam": frozenset({"uvcvideo", "videodev", "v4l2", "video4linux", "intel_ipu6", "intel_ipu6_isys",
                                     "intel_ipu7", "ipu_bridge", "webcam", "camera"})}


def _pattern(triggers: tuple[str, ...]) -> re.Pattern:
    return re.compile("|".join(f"(?:{t[3:]})" if t.startswith("re:") else rf"\b{re.escape(t)}\b"
                               for t in triggers), re.IGNORECASE)


_COMPILED = {kind: _pattern(triggers) for kind, triggers in CASES.items()}


def case_for(text: str, module: str = "") -> str:
    """The case of this request ("" = none): the module sys_hardware was given, else the request's symptom."""
    module = (module or "").strip().lower().replace("-", "_")
    for kind, modules in CASE_MODULES.items():
        if module and module in modules:
            return kind
    for kind, pattern in _COMPILED.items():
        if text and pattern.search(text):
            return kind
    return ""
