"""
Health-data rules of the medical images (I55 / I56): medical files stay on this computer.

  - every result of the medical tools starts with NOTICE ("CarlEgid is not a medical device and does not give
    diagnoses") and says that the data stays local (result_header);
  - a chat that read a medical file (inspect_file, medical_image, anonymize_dicom, an upload described) is marked
    (mark_chat -> engine/formats/health/privacy.py mark_health_data: an owner-only file, kept across restarts);
  - an expert call (engine/agents/strategy/expert_call.py) of a marked chat, or whose payload carries the notice of a medical
    result, follows medimaging.remote_calls (expert_call_rule):
        "refuse"  (default, the owner's rule of 2026-12-16: health data never goes to an online model) never sent
                  (logged as refused); the local model answers instead; any value but "ask" is read as "refuse"
        "ask"     written on purpose: the permission dialog ALWAYS appears, with an explicit health-data warning
                  above the exact payload, even when agent.expert_calls_approval is "auto"; denied or unanswered =
                  not sent
  - the medical tools do not answer a chat model that runs on another computer (remote_chat_model): an Ollama
    base_url that is not this computer / a private address, or an Ollama cloud model (":cloud" / "-cloud" tags).
    The user sees why; nothing derived from the files is handed to that model.
The descriptions given to the model never hold the patient's name, ID or birth date unless the user asks for them
(engine/formats/medical_imaging/dicom.py, show_identifiers).
"""

from __future__ import annotations

import ipaddress
import logging
import re
from typing import Any
from urllib.parse import urlsplit

from engine.formats.medical_imaging import NOTICE

logger = logging.getLogger(__name__)

ASK, REFUSE = "ask", "refuse"
LOCAL_LINE = "Health data: it stays on this computer (never sent to a remote model without your explicit approval)."
HEALTH_WARNING = ("HEALTH DATA WARNING: this chat read medical images (DICOM / NIfTI...). What follows may contain "
                  "health information about a person. Health data is protected by law (GDPR art. 9, HIPAA...): "
                  "approve only if the receiver is allowed to process it.")
# Text that marks a payload as derived from a medical result even in a chat not marked (copied text, old chats)
CLOUD_TAG = re.compile(r"[:\-]cloud(?=$|[:\-])")      # gpt-oss:120b-cloud, glm-4.6:cloud
PAYLOAD_MARKS = (NOTICE[:48], "PatientName: present", "PatientID: present", "present (masked)")


def result_header() -> str:
    """The first lines of every medical result."""
    return f"{NOTICE}\n{LOCAL_LINE}"


def medimaging_settings(settings: Any):
    from engine.core.settings import MedImagingSettings

    return getattr(settings, "medimaging", None) or MedImagingSettings()


def mark_chat(settings: Any, conversation_id: str | None) -> None:
    """The chat read a medical file: its expert calls follow the health-data rule from now on."""
    from engine.formats.health.privacy import mark_health_data

    mark_health_data(settings, conversation_id, source="medical images")


def chat_has_health_data(settings: Any, conversation_id: str | None) -> bool:
    from engine.formats.health.privacy import health_data_marked

    return health_data_marked(settings, conversation_id)


def remote_rule(settings: Any) -> str:
    """medimaging.remote_calls: "ask" only when written so; anything else refuses (the safe reading)."""
    value = str(getattr(medimaging_settings(settings), "remote_calls", REFUSE) or "").strip().lower()
    return ASK if value == ASK else REFUSE


def payload_has_health_data(text: str) -> bool:
    return any(mark in (text or "") for mark in PAYLOAD_MARKS)


def expert_call_rule(settings: Any, conversation_id: str | None, payload: str) -> str | None:
    """None = no health data involved; "ask" = always ask with HEALTH_WARNING; "refuse" = never send."""
    if not (chat_has_health_data(settings, conversation_id) or payload_has_health_data(payload)):
        return None
    return remote_rule(settings)


def _host_is_local(host: str) -> bool:
    host = (host or "").strip("[]").lower()
    if host in ("localhost", "") or host.endswith(".localhost"):
        return host != ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False                         # a name: it may resolve anywhere
    return address.is_loopback or address.is_private or address.is_link_local


def remote_chat_model(settings: Any, model_name: str | None) -> str:
    """Why the chat model runs on another computer ("" = it runs here or on the local network)."""
    name = str(model_name or "").lower()
    if CLOUD_TAG.search(name):
        return f"the model {model_name} is an Ollama cloud model (it runs on remote servers)"
    base_url = str(getattr(getattr(settings, "ollama", None), "base_url", "") or "")
    if base_url and not _host_is_local(urlsplit(base_url).hostname or ""):
        return f"the model server {urlsplit(base_url).hostname} is not on this computer or its local network"
    return ""
