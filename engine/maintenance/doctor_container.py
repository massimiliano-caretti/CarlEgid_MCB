"""
The doctor's "Container sandbox" check (engine/maintenance/doctor.py runs it) over the state the container backend
reports (engine/sandbox/core/container.container_status): nothing is installed, pulled or changed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from engine.core.i18n import msg
from engine.sandbox.core.container import BACKEND_BUBBLEWRAP, BACKEND_CONTAINER, container_status

if TYPE_CHECKING:
    from engine.core.service_views import SettingsView


def container_check(services: "SettingsView") -> dict[str, Any] | None:
    """
    The doctor's "Container sandbox" check (engine/maintenance/doctor.py): engine present, rootless, image present.
    None when no engine is installed and the profile is not chosen (optional, off by default: nothing to say).
    """
    from engine.maintenance.doctor import FAIL, INFO, OK, WARN, check

    agent = services.settings.agent
    state = container_status(agent)
    engine, image, chosen = state["runtime"], state["image"], state["backend_setting"] != BACKEND_BUBBLEWRAP
    title = msg("Container sandbox")
    if not engine:
        return check("sandbox_container", "system", FAIL if state["backend_setting"] == BACKEND_CONTAINER else WARN, title,
                     msg("The container sandbox is selected but neither Podman nor Docker is installed.")) if chosen else None
    mode = {True: msg("rootless"), False: msg("the daemon runs as root"), None: msg("rootless mode not known")}[state["rootless"]]
    size = state["image_size_mb"]
    if not state["image_present"]:
        detail = (msg("{engine} installed ({mode}); the image {image} is not on this computer yet (about {size} MB to "
                      "download, only when you ask).", engine=engine, mode=mode, image=image, size=size) if size else
                  msg("{engine} installed ({mode}); the image {image} is not on this computer yet (downloaded only when "
                      "you ask).", engine=engine, mode=mode, image=image))
        return check("sandbox_container", "system", WARN if chosen else INFO, title, detail, f"{engine} pull {image}")
    if not chosen:
        return check("sandbox_container", "system", INFO, title,
                     msg("Optional container sandbox ready: {engine} ({mode}), image {image}. Turn it on with "
                         "agent.sandbox_backend: container or auto.", engine=engine, mode=mode, image=image))
    return check("sandbox_container", "system", OK if state["rootless"] is not False else WARN, title,
                 msg("Commands run in a {engine} container ({mode}), image {image}.", engine=engine, mode=mode, image=image))
