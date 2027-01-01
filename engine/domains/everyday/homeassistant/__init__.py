"""
Home Assistant: CarlEgid's link to the user's own Home Assistant server (the "homeassistant" domain agent,
engine/domains/everyday/homeassistant/agent.py).

Local and offline at run time: the server's REST API and WebSocket API on the home network, with a long-lived access
token kept as a secret (data/secrets/homeassistant_token or CARLEGID_HA_TOKEN, never in settings.yaml, a prompt or a
log). The owner sets the URL and the token in Settings > Integrations > Home Assistant.

  config.py     the connection (URL, TLS, network users and their areas), the token store, local vs remote URL
  client.py     the async REST + WebSocket client (one short session per tool call)
  home.py       the home model: areas, devices, entities, names resolved from natural language, access filter
  safety.py     what is security- or safety-relevant (locks, alarms, garage doors, gates, heaters, valves...)
  yaml_io.py    Home Assistant YAML (!include, !secret, !input kept as tags), unified diffs, versioned backups
  analysis.py   history, statistics and energy computed from the server's data (CSV + PNG charts)
  files.py      local files: configuration YAML, blueprints, ESPHome YAML, .storage JSON, backup .tar, CSV exports
  cameras.py    the hook the Cameras agent uses for the cameras of Home Assistant
  tools.py      the agent's tools (and the keyword-only ha_state of the main loop)

Every result comes from the server or from a computation here, never from the model. Everything that acts on the
home is recorded in the audit log; security-relevant actions always ask (see safety.py and tools.py).
"""
