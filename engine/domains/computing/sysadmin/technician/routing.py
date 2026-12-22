"""
Which requests are a technician case. Two uses:

  TRIGGERS     the trigger phrases the sysadmin agent gains while sysadmin.technician is on
               (engine/domains/framework/registry.py SWITCHED_TRIGGERS): a SYMPTOM of the system, never a device's
               name alone, so an informative question ("how does a UVC webcam work?", "how does PipeWire work?"),
               "look at me through the webcam", the sound of a generated video or the home's security cameras (the
               cameras agent) are not taken
  case_for()   in a sysadmin run, the case a diagnosis tool runs for the request (or for the module it was given):
               each case belongs to the tools of its area (CASE_TOOLS): the webcam and the sound to sys_hardware,
               the disk space to sys_disks, a service to sys_services, Wi-Fi and Bluetooth to sys_network and
               sys_hardware; takes() keeps a tool's own narrower calls (sys_disks mode folders, sys_network with a
               target) for the tool itself

A new case adds its patterns, its tools and its kit profiles here and its two modules next to webcam.py
(entry.CASE_MODULES): the chat, the gate and the permissions are not touched.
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
_WORKS_NOT_EN = r"(?:not working|doesn't work|does not work|don't work|do not work|isn't working|aren't working|" \
                r"stopped working|won't work|quit working)"
_DEVICE_EN = r"(?:pc|computer|laptop|desktop|ubuntu|linux|speakers?|headphones?|headset)"
AUDIO = (
    rf"re:\b(?:the |my )?(?:sound|audio|speakers?|headphones?|headset|earphones)\b (?:is |are )?(?:still )?"
    rf"{_WORKS_NOT_EN}",
    rf"re:\bno (?:sound|audio)\b[^.?!\n]{{0,40}}\b(?:from|on|in|out of|through)\b (?:my |the |this )?{_DEVICE_EN}\b",
    rf"re:\b(?:can't|cannot|can not) hear (?:anything|any sound|sound|audio)\b[^.?!\n]{{0,30}}\b(?:on|from) "
    rf"(?:my |the |this )?{_DEVICE_EN}\b",
    r"re:\b(?:l')?audio (?:del (?:pc|computer|portatile) )?non (?:funziona|va|si sente)\b",
    r"re:\b(?:le |i )?(?:casse|cuffie|altoparlanti|auricolari) non (?:funzionano|vanno|si sentono|suonano)\b",
    r"re:\bnon (?:sento|si sente) (?:nessun |alcun )?(?:audio|suono|nulla|niente)\b[^.?!\n]{0,40}\b(?:pc|computer|"
    r"portatile|casse|altoparlanti|cuffie|auricolari|ubuntu|linux)\b",
    r"re:\bnessun (?:suono|audio)\b[^.?!\n]{0,30}\b(?:dal|dalle|dagli|dai|dal mio|nel|nelle) (?:pc|computer|"
    r"portatile|casse|altoparlanti|cuffie|auricolari)\b",
    r"re:\bdummy output\b|\buscita fittizia\b",
    r"re:\b(?:sound|audio) device (?:is )?busy\b|\bdispositivo audio (?:occupato|in uso)\b",
    r"re:\b(?:sound|audio)\b[^.?!\n]{0,40}\binstead of (?:the |my )?(?:headphones|speakers|headset)\b",
    r"re:\b(?:audio|suono)\b[^.?!\n]{0,40}\binvece (?:che )?(?:dalle|dagli|dai|nelle|nelle|sulle) (?:cuffie|casse|"
    r"altoparlanti|auricolari)\b",
)
DISK = (
    r"re:\bno space left on device\b",
    r"re:(?:\b(?:disk|drive|ssd|hard drive|partition|file ?system)\b|(?<!\S)/(?:home|boot|var)?(?![\w/]))"
    r"[^.?!\n]{0,20}\b(?:is |was |got )?(?:almost |nearly |completely )?full\b(?! of\b)",
    r"re:\b(?:out of|running out of|low on) disk space\b|\bnot enough (?:disk|free) space\b",
    r"re:\bwhat(?:'s| is) (?:taking|using|eating) (?:up )?(?:all )?(?:the |my )?(?:disk )?space\b",
    r"re:\b(?:il )?(?:disco|ssd|hard disk|filesystem|file system|partizione)\b[^.?!\n]{0,20}\b(?:è |e' )?(?:quasi |"
    r"tutto |completamente )?pien[oa]\b",
    r"re:\bspazio (?:su disco |sul disco |disco )?(?:esaurito|finito|insufficiente)\b",
    r"re:\b(?:cosa|chi) (?:occupa|sta occupando|si mangia|si è mangiato) (?:tutto )?(?:lo )?spazio\b",
    r"re:\bnon c'è (?:più )?spazio (?:su|sul|nel) (?:disco|ssd)\b",
)
SERVICE = (
    r"re:\b(?:service|unit|daemon)\b[^.?!\n]{0,40}\b(?:fails? to start|failed to start|won't start|will not start|"
    r"doesn't start|does not start|keeps (?:crashing|failing|restarting)|is failing|has failed|is in failed state)\b",
    r"re:\bfailed to start [A-Za-z0-9@_.:\-]+\.service\b",
    r"re:\b[A-Za-z0-9@_:\-][A-Za-z0-9@_.:\-]{0,80}\.service\b[^.?!\n]{0,40}\b(?:failed|fallit[oa]|error|errore|"
    r"non parte|non si avvia)\b",
    r"re:\b(?:il )?(?:servizio|demone)\b[^.?!\n]{0,40}\b(?:non (?:parte|si avvia|si attiva)|è fallit[oa]|fallisce|"
    r"va in errore|è in errore|continua a (?:crashare|riavviarsi|fallire))\b",
)
WIFI = (
    rf"re:\b(?:wi-?fi|wireless|wlan)\b[^.?!\n]{{0,40}}\b(?:{_WORKS_NOT_EN}|won't turn on|will not turn on|"
    r"is (?:disabled|off|missing|gone|greyed out)|not (?:detected|found|showing)|(?:shows )?no networks?|"
    r"can't find (?:any )?networks?)",
    r"re:\bno wi-?fi (?:networks?|adapter|found|option)\b|\bwi-?fi adapter not (?:found|detected)\b",
    r"re:\b(?:il |la )?(?:wi-?fi|wireless|scheda (?:di rete )?wireless|rete wireless)\b[^.?!\n]{0,40}\bnon "
    r"(?:funziona|va|si accende|si attiva|si connette|trova (?:nessuna )?ret[ei]|vede (?:nessuna )?ret[ei]|compare|"
    r"c'è più|c'è)\b",
    r"re:\bnessuna rete wi-?fi\b|\b(?:il )?wi-?fi (?:è )?(?:disattivato|spento|sparito|bloccato)\b",
    r"re:\b(?:airplane|flight) mode\b[^.?!\n]{0,30}\b(?:stuck|won't turn off|can't turn off|always on)\b|"
    r"\bmodalità aereo\b[^.?!\n]{0,30}\b(?:bloccata|non si (?:disattiva|toglie)|sempre attiva)\b",
)
BLUETOOTH = (
    rf"re:\bbluetooth\b[^.?!\n]{{0,40}}\b(?:{_WORKS_NOT_EN}|won't turn on|will not turn on|can't turn on|cannot "
    r"turn on|is (?:disabled|off|missing|gone|greyed out)|not (?:detected|found|available|showing)|no adapters?)",
    r"re:\bno bluetooth (?:adapter|found|available|controller)\b",
    r"re:\b(?:il )?bluetooth\b[^.?!\n]{0,40}\bnon (?:funziona|va|si accende|si attiva|trova|vede|compare|c'è|è "
    r"disponibile)\b",
    r"re:\bnessun (?:adattatore|controller) bluetooth\b",
)
# the triggers that offer the sysadmin agent: specific symptoms only (the service phrases the agent's .md has)
TRIGGERS: tuple[str, ...] = WEBCAM + AUDIO + DISK + SERVICE[1:3] + WIFI + BLUETOOTH
CASES = {"webcam": WEBCAM, "audio": AUDIO, "bluetooth": BLUETOOTH, "wifi": WIFI, "disk": DISK, "service": SERVICE}
CASE_MODULES = {"webcam": frozenset({"uvcvideo", "videodev", "v4l2", "video4linux", "intel_ipu6", "intel_ipu6_isys",
                                     "intel_ipu7", "ipu_bridge", "webcam", "camera"}),
                "audio": frozenset({"snd", "snd_hda_intel", "snd_hda_codec", "snd_sof", "snd_sof_pci",
                                    "snd_sof_pci_intel_tgl", "snd_sof_pci_intel_mtl", "snd_usb_audio",
                                    "snd_soc_skl_hda_dsp", "sound", "audio", "alsa", "pipewire"}),
                "bluetooth": frozenset({"btusb", "bluetooth", "btintel", "btrtl", "btbcm", "btmtk", "hci_uart"}),
                "wifi": frozenset({"iwlwifi", "iwlmvm", "ath9k", "ath10k_pci", "ath11k_pci", "ath12k", "rtw88_pci",
                                   "rtw89_pci", "rtl8xxxu", "mt7921e", "mt7921u", "brcmfmac", "wl", "cfg80211",
                                   "mac80211", "wifi", "wireless"}),
                "disk": frozenset(), "service": frozenset()}
# the diagnosis tools that run each case
CASE_TOOLS = {"webcam": frozenset({"sys_hardware"}), "audio": frozenset({"sys_hardware"}),
              "bluetooth": frozenset({"sys_hardware", "sys_network"}), "wifi": frozenset({"sys_network",
                                                                                        "sys_hardware"}),
              "disk": frozenset({"sys_disks"}), "service": frozenset({"sys_services"})}
# the offline kit's profiles of each case (engine/domains/computing/sysadmin/technician/kit.py PROFILES)
KIT_PROFILES = {"webcam": ("diagnosis", "video"), "audio": ("audio", "firmware"), "bluetooth": ("bluetooth",
                                                                                                 "firmware"),
                "wifi": ("network", "firmware"), "disk": ("disk",), "service": ()}


def _pattern(triggers: tuple[str, ...]) -> re.Pattern:
    return re.compile("|".join(f"(?:{t[3:]})" if t.startswith("re:") else rf"\b{re.escape(t)}\b"
                               for t in triggers), re.IGNORECASE)


_COMPILED = {kind: _pattern(triggers) for kind, triggers in CASES.items()}


def case_for(text: str, module: str = "", tool: str = "") -> str:
    """The case of this request ("" = none) among those `tool` runs (any tool when ""): the module sys_hardware was
    given, else the request's symptom."""
    module = (module or "").strip().lower().replace("-", "_")
    kinds = [kind for kind in CASES if not tool or tool in CASE_TOOLS[kind]]
    for kind in kinds:
        if module and module in CASE_MODULES[kind]:
            return kind
    for kind in kinds:
        if text and _COMPILED[kind].search(text):
            return kind
    return ""


def takes(tool: str, arguments: dict) -> bool:
    """The call is the tool's broad check (the case runs), not one of its narrower uses (the tool runs as before)."""
    if tool == "sys_disks":
        return str(arguments.get("mode") or "usage") in ("usage", "free_space")
    if tool == "sys_network":
        return not arguments.get("target") and not arguments.get("port")
    return True
