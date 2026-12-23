"""
Extensions (config/settings.yaml `extensions:`): separate local programs placed beside CarlEgid, reached only through a
generic connector. Nothing of them runs inside the engine; with nothing configured (the default) nothing of them is
loaded, contacted or shown.

    extensions.container.url     the container's one address (loopback only, engine/core/container_link.py); "" = off
    extensions.container.token   the container's dedicated, revocable host token (local settings only): sent to the
                                 container as "Authorization: Bearer ..." and never logged, returned or shown
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields


@dataclass
class ContainerSettings:
    url: str = ""                                 # "" = off; e.g. http://127.0.0.1:8801 (loopback only, else off)
    token: str = field(default="", repr=False)    # "" = none; a host token of the container (never in a repr or log)

    def __post_init__(self) -> None:
        for item in fields(self):
            value = getattr(self, item.name)
            if value is None:                      # `url:` written with no value
                setattr(self, item.name, "")
            elif not isinstance(value, str):
                raise ValueError(f"extensions.container.{item.name} must be text")
            else:
                setattr(self, item.name, value.strip())


@dataclass
class ExtensionsSettings:
    container: ContainerSettings = field(default_factory=ContainerSettings)

    def __post_init__(self) -> None:
        if self.container is None:
            self.container = ContainerSettings()
        elif isinstance(self.container, dict):
            known = {item.name for item in fields(ContainerSettings)}
            unknown = sorted(str(key) for key in self.container if key not in known)
            if unknown:
                raise ValueError(f"Unknown settings in the configuration: "
                                 f"{', '.join('extensions.container.' + key for key in unknown)}")
            self.container = ContainerSettings(**self.container)
        elif not isinstance(self.container, ContainerSettings):
            raise ValueError("extensions.container must be a mapping with url and token")
