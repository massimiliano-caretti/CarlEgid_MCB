"""
Interface mods written for CarlEgid (RG-9), each account's own, off unless interface.mods is true:

  store.py     data/<account>/mods/<name>/: the manifest, validation, enable (one theme at a time, a few panels),
               disable, remove
  theme.py     the "theme" kind: design tokens of interface/css only, WCAG AA contrast of text on surfaces
  panel.py     the "panel" kind: a page beside the chat, served and framed like an AppliCE page, reading only what it
               declares (the open to-do items)
  command.py   the "command" kind: a "/" command whose prompt template is sent as the user's message
"""
