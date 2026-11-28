"""
Custom agents (portable agent definitions), saved prompts.

  definition.py     the AgentDefinition object, the Markdown agent file (YAML frontmatter) read and written
  library.py        where the agents come from: agent files of the project and of the home folder, the custom
                    assistants of the web UI (the same object), name lookup and "@name" mentions
  turn.py           what an agent changes in a turn: a labelled prompt section, a tool allowlist that can only
                    restrict, a verification level that can only be raised, the model when it is installed
  saved_prompts.py  saved prompts with {{variables}}, invoked with /name, versioned
"""
