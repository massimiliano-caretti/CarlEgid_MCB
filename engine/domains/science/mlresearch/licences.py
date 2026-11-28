"""
Licences of models and datasets, checked BEFORE they are used: the identifier (Hugging Face "license:" values, SPDX,
GGUF general.license, ONNX metadata) mapped to a class and what it allows.

  permissive       MIT, Apache-2.0, BSD, CC-BY, CC0, OpenRAIL-M with use restrictions noted
  copyleft         GPL / AGPL / LGPL, CC-BY-SA: derivatives under the same licence (AGPL also over a network)
  non-commercial   CC-BY-NC*, research-only licences: no commercial use
  custom           model-family licences (Llama, Gemma, Qwen research, DeepSeek, Mistral research...): read the terms
                   (acceptable-use policies, user caps, attribution, naming of derivatives)
  unknown          nothing found or "other": treated as all rights reserved

The table is the agent's reference, not legal advice: the answer names the licence and its source and says when the
terms must be read.
"""

from __future__ import annotations

import re

PERMISSIVE = {"mit", "apache-2.0", "apache 2.0", "bsd-2-clause", "bsd-3-clause", "bsd", "isc", "cc0-1.0", "cc0",
              "cc-by-4.0", "cc-by-3.0", "cc-by-2.0", "unlicense", "zlib", "bsl-1.0", "odc-by", "pddl", "cdla-permissive-2.0",
              "cdla-permissive-1.0", "mpl-2.0", "artistic-2.0", "ecl-2.0", "afl-3.0", "wtfpl", "postgresql", "ncsa",
              "openrail", "openrail++", "creativeml-openrail-m", "bigscience-openrail-m", "bigcode-openrail-m"}
COPYLEFT = {"gpl-2.0", "gpl-3.0", "gpl", "lgpl-2.1", "lgpl-3.0", "lgpl-lr", "agpl-3.0", "cc-by-sa-4.0", "cc-by-sa-3.0",
            "odbl", "osl-3.0", "eupl-1.2", "epl-2.0", "gfdl", "cc-by-sa-2.0"}
NON_COMMERCIAL = {"cc-by-nc-4.0", "cc-by-nc-sa-4.0", "cc-by-nc-nd-4.0", "cc-by-nc-3.0", "cc-by-nc-sa-3.0",
                  "cc-by-nc-2.0", "cc-by-nd-4.0", "bigscience-bloom-rail-1.0", "deepfloyd-if-license",
                  "research-only", "academic", "fair-noncommercial-research-license"}
CUSTOM = {"llama2", "llama3", "llama3.1", "llama3.2", "llama3.3", "llama4", "gemma", "qwen", "tongyi-qianwen",
          "deepseek", "mistral-research", "mnpl", "falcon", "yi-license", "other", "apple-ascl", "intel-research",
          "nvidia-open-model-license", "health-ai-developer-foundations", "flux-1-dev-non-commercial-license"}


def normalise(identifier: str) -> str:
    text = str(identifier or "").strip().lower()
    text = re.sub(r"\s*\(.*?\)\s*", "", text)                              # "AGPL-3.0 License (https://...)"
    text = re.sub(r"\s+license$", "", text).strip()
    text = text.replace("_", "-").replace(" ", "-")
    aliases = {"apache": "apache-2.0", "apache-2": "apache-2.0", "apache-license-2.0": "apache-2.0",
               "agpl-3.0-only": "agpl-3.0", "gpl-3.0-only": "gpl-3.0", "gpl-3.0-or-later": "gpl-3.0",
               "gpl-2.0-only": "gpl-2.0", "creative-commons-attribution-4.0": "cc-by-4.0",
               "cc-by-nc-sa": "cc-by-nc-sa-4.0", "cc-by-nc": "cc-by-nc-4.0", "cc-by-sa": "cc-by-sa-4.0",
               "cc-by": "cc-by-4.0", "llama-3": "llama3", "llama-2": "llama2"}
    return aliases.get(text, text)


def classify(identifier: str) -> dict:
    key = normalise(identifier)
    if not key:
        return {"licence_id": "", "class": "unknown", "commercial_use": "unknown",
                "summary": "no licence: all rights reserved until the owner says otherwise"}
    if key in PERMISSIVE or key.startswith(("bsd", "cc-by-4", "cc0")) and "nc" not in key and "sa" not in key:
        summary = "permissive: use, modify and redistribute, keeping the copyright / attribution notice"
        if "openrail" in key:
            summary += "; OpenRAIL adds use-based restrictions that pass on to derivatives"
        return {"licence_id": key, "class": "permissive", "commercial_use": "allowed", "summary": summary}
    if key in NON_COMMERCIAL or "-nc" in key or "noncommercial" in key or "research" in key:
        return {"licence_id": key, "class": "non-commercial", "commercial_use": "NOT allowed",
                "summary": "non-commercial / research use only" + ("; no derivatives" if "-nd" in key else "")}
    if key in COPYLEFT or key.startswith(("gpl", "agpl", "lgpl", "cc-by-sa")):
        network = " (AGPL: also when offered over a network)" if key.startswith("agpl") else ""
        return {"licence_id": key, "class": "copyleft", "commercial_use": "allowed",
                "summary": f"copyleft: derivatives and redistributions under the same licence{network}"}
    if key in CUSTOM or key.startswith(("llama", "gemma", "qwen", "deepseek", "mistral")):
        return {"licence_id": key, "class": "custom", "commercial_use": "read the terms",
                "summary": ("model-family licence: read its terms (acceptable-use policy, user / revenue caps, "
                            "attribution, how derivatives must be named) before using or publishing")}
    return {"licence_id": key, "class": "unknown", "commercial_use": "unknown",
            "summary": "not in CarlEgid's table: read the licence text before use"}


def check_use(identifier: str, commercial: bool = False, redistribute: bool = False) -> dict:
    """Whether a planned use is compatible: {"ok": bool | None, "reason"} (None = the terms must be read)."""
    info = classify(identifier)
    if info["class"] == "unknown":
        return {**info, "ok": None, "reason": "unknown licence: ask the owner or read the terms first"}
    if commercial and info["class"] == "non-commercial":
        return {**info, "ok": False, "reason": "the licence forbids commercial use"}
    if info["class"] == "custom":
        return {**info, "ok": None, "reason": "custom licence: the terms decide"}
    if redistribute and info["class"] == "copyleft":
        return {**info, "ok": True, "reason": "allowed, but what you redistribute must carry the same licence"}
    return {**info, "ok": True, "reason": "compatible with the planned use"}
