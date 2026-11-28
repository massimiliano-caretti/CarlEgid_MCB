"""
Recipes: reusable, parametrized tasks in YAML (a goose-compatible subset).

  recipe.py   parsing and validation (unknown keys reported, never fatal), parameters with types, defaults and
              requirement, {{ key }} templates, extensions mapped to CarlEgid tool groups / configured MCP servers
  runner.py   a recipe run: the turn(s) in a chat with the recipe as the turn's agent, the shell checks in the
              sandbox after each turn and up to max_retries further turns while they fail
Entry points: `carlegid run --recipe file --params k=v` (CLI, POST /api/recipes/run), the web UI (library page,
POST /api/recipes/start) and the scheduler (task kind "recipe").
"""
