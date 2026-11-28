"""
A minimal domain agent (docs/EXTENDING.md "A domain agent"): the smallest declaration the registry accepts plus the
fields every real agent should fill (summary, inputs / produces / limits, a dependency with its licence and install
hint, an empty online list said explicitly). Its one tool is the example tool of docs/TOOL_MODEL.md
(tests/support/examples/tools.py ExampleUnitsTool), given as an agent-only tool: it exists only in this agent's runs.

A built-in agent is a package under engine/domains/<field>/<name>/ whose agent.py exports AGENT (built by
agent_files.load_agent() from <name>.md); this example is declared in code because it is registered only by the
test (engine/domains/framework/registry.register / unregister). The full field reference is
scripts/dev/DOMAIN_AGENT_GUIDE.md.
"""

from __future__ import annotations

from engine.domains.framework.spec import ENGINE, Dependency, DomainAgent
from tests.support.examples.tools import ExampleUnitsTool

PLAYBOOK = """\
EXAMPLE CONVERTER PLAYBOOK
1. Read the quantity and both units from the task.
2. Convert with example_units (never by mental arithmetic) and give the result with its units.
"""

AGENT = DomainAgent(
    name="example_converter",
    label="Converter (example)",
    description="converts lengths and temperatures between units with an exact, deterministic tool",
    summary="Converts lengths and temperatures between units (example agent of docs/EXTENDING.md).",
    inputs="a quantity, the unit it is in and the unit wanted",
    produces="the converted value with both units",
    limits="lengths and temperatures only",
    triggers=("convert units", "converti unità", "unit conversion"),
    examples=("convert 12 km to miles", "quanti gradi Fahrenheit sono 100 gradi Celsius?"),
    agent_tools=(ExampleUnitsTool,),
    playbook=PLAYBOOK,
    # Every program or library is declared (the run's report says what is missing; CarlEgid never installs it)
    dependencies=(Dependency(key="json", label="Python json", kind=ENGINE, target="json",
                             purpose="reads the task's numbers", licence="PSF-2.0", url="https://docs.python.org/3/",
                             optional=True),),
    online=(),                                 # offline: no network service at run time
)
