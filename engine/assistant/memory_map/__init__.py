"""
The map of the memories (TODO_LIST P33, F021): the people, places, events and concepts of a user's long-term memories,
each linked down to its memories and each memory down to its original records. Read only: nothing of it reaches a
prompt, so it is on (the memory panel's Map).

  rules.py     what ONE memory names, by deterministic rules over its own fields (no model call)
  index.py     the nodes and edges of all the user's memories: built in a thread, bounded, cached by signature
  records.py   what a memory leads down to: its conversation and message, versions (P32), corrections, links

Routes: engine/api/routes/knowledge/memory_map.py; interface: interface/js/components/memory_map.js.
"""
