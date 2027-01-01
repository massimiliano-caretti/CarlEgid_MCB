"""
The social-science "analyst" domain agent: IRaMuTeQ-like text analysis, SPAD-like exploratory analysis, SPSS / PSPP,
statistics apps, qualitative coding, ELAN and networks, as MODULES (engine/domains/humanities/social_science/modules).

Offered to delegate_task only in the turns that need it (scripts/dev/DOMAIN_AGENT_GUIDE.md): the names of the
programs and methods (IRaMuTeQ, Reinert, SPAD, valori-test, SPSS, Cronbach, lavaan...), their file formats (.sav,
.sps, .qdpx, .eaf, .gexf...), "@analyst" or the /social-science command. An unrelated turn is byte-identical to a
CarlEgid without it. The declaration is ASSEMBLED from the core and the modules: their triggers, file detectors,
tools, dependencies, file formats and playbook sections; install_module() adds a module shipped by a package and
rebuilds the declaration, so the core never changes for a new module. Every number comes from the tools (NumPy, R,
PSPP); the model interprets and writes.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import DomainAgent
from engine.domains.humanities.social_science.modules import SocialModule, all_modules, register_module
from engine.domains.humanities.social_science.modules.deps import ODFPY, OPENPYXL, PANDAS, PYREADR, PYREADSTAT
from engine.domains.humanities.social_science.tools import CORE_TOOLS

NAME = "analyst"
# The core declaration (analyst.md: name, description, the core triggers, examples, tools, formats and playbook)
CORE = load_agent(Path(__file__).with_name("analyst.md"))


def _unique(items) -> tuple:
    return tuple(dict.fromkeys(items))


def build_agent(modules: list[SocialModule] | None = None) -> DomainAgent:
    """The declaration from the core + the modules (built-in and registered)."""
    modules = all_modules() if modules is None else modules
    dependencies, keys = [], set()
    for dep in (PYREADSTAT, PANDAS, OPENPYXL, ODFPY, PYREADR, *[d for m in modules for d in m.dependencies]):
        if dep.key not in keys:
            keys.add(dep.key)
            dependencies.append(dep)
    readonly = tuple(factory.name for factory in (*CORE_TOOLS, *[t for m in modules for t in m.tools])
                     if getattr(factory, "read_only", False))
    sections = [module.playbook.strip() for module in modules if module.playbook.strip()]
    return replace(
        CORE,
        triggers=_unique((*CORE.triggers, *[t for m in modules for t in m.triggers])),
        files=_unique((*CORE.files, *[f for m in modules for f in m.files])),
        examples=_unique((*CORE.examples, *[e for m in modules for e in m.examples[:1]])),
        tools=_unique((*CORE.tools, *[t for m in modules for t in m.registered_tools])),
        agent_tools=_unique((*CORE_TOOLS, *[t for m in modules for t in m.tools])),
        playbook="\n\n".join([str(CORE.playbook), *sections]),
        dependencies=tuple(dependencies),
        file_formats=_unique((*CORE.file_formats, *[f for m in modules for f in m.file_formats])),
        auto_tools=readonly,
    )


AGENT = build_agent()


def install_module(module: SocialModule) -> DomainAgent:
    """A module shipped by a CarlEgid package: registered, and the agent's declaration rebuilt with it."""
    from engine.domains.framework import registry

    global AGENT
    register_module(module)
    AGENT = registry.register(build_agent())
    return AGENT
