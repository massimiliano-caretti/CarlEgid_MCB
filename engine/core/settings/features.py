"""Settings of the features section (config/settings.yaml features:): which parts of CarlEgid run (I217 M2)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class FeaturesSettings:
    # full = everything (the default, as before) | minimal = chat, history, files and the engine's own pages |
    # coding = minimal + the code tools, documents and memory | custom = minimal + the features listed in `custom`
    profile: str = "full"
    custom: list[str] = field(default_factory=list)       # with profile custom: the features on besides the core
    disabled: list[str] = field(default_factory=list)     # features turned off on top of any profile (never "core")
