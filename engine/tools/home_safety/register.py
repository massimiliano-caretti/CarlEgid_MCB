"""
Registration of the home-safety tools: only with home_safety.enabled on (called when the chat runner starts), so
off the registry, the tool selection and the prompts stay exactly as before. Keyword-only: offered when the request
names home safety (KEYWORDS), never as a semantic extra.
"""

from __future__ import annotations

from engine.core.service_views import ToolCatalogue

# The words that offer the tools (lower-cased request; Italian and English first, then the interface languages)
KEYWORDS = (r"\bhome[ _-]?safety\b|\bsicurezza (?:in |della |di )?casa\b|\bsicurezza domestica\b"
            r"|\bs[ée]curit[ée] (?:de la |à la )?maison\b|\bseguridad (?:del |en el )?hogar\b"
            r"|\bsicherheit (?:im |zu )?hause?\b|\bseguran[çc]a (?:da |em )?casa\b")


def tools() -> list:
    from engine.tools.home_safety.home_safety_arm import HomeSafetyArmTool
    from engine.tools.home_safety.home_safety_disarm import HomeSafetyDisarmTool
    from engine.tools.home_safety.home_safety_events import HomeSafetyEventsTool
    from engine.tools.home_safety.home_safety_status import HomeSafetyStatusTool
    from engine.tools.home_safety.home_safety_test_alert import HomeSafetyTestAlertTool

    return [HomeSafetyStatusTool(), HomeSafetyArmTool(), HomeSafetyDisarmTool(), HomeSafetyEventsTool(),
            HomeSafetyTestAlertTool()]


def register_home_safety_tools(services: ToolCatalogue) -> bool:
    """Adds the tools when home_safety.enabled is on (once). True when registered."""
    if getattr(getattr(services.settings, "home_safety", None), "enabled", False) is not True:
        return False
    names = []
    for tool in tools():
        if services.tools.get(tool.name) is None:
            services.tools.register(tool)
        names.append(tool.name)
    selector = getattr(services, "tool_selector", None)
    if selector is not None and hasattr(selector, "add_keyword_tools"):
        selector.add_keyword_tools(KEYWORDS, tuple(names))
    return True
