"""
Domain agents: CarlEgid's own built-in expert agents (cameras, Home Assistant, Garmin, astronomy, history...).

Each one is a folder under engine/domains/ with its declaration in `<name>.md` (YAML frontmatter + playbook,
agent_files.py) and its code in agent.py, which exports the DomainAgent (spec.py) and is listed in
registry.BUILTIN_MODULES. It is offered to delegate_task only in the turns that need it (engine/domains/framework/on_demand.py,
unrelated turns byte-identical), runs as a specialist sub-agent with its own tools, playbook and model
(registry.domain_run), reports the libraries / programs missing on this computer with the install command for its OS
(dependencies.py; nothing is ever installed by CarlEgid) and declares its online use, asking the user's consent where
needed (online.py). The guide for writing one is scripts/dev/DOMAIN_AGENT_GUIDE.md.
"""
