"""
Review & honesty layer of the coding turns.

  levels.py         verification level (off / light / standard / thorough) and adaptive review cost
  evidence_port.py  what was actually verified in the turn (test runs, executions, verification package data)
  reviewer.py       independent reviewer: fresh-context sub-agent with read-only tools + run_tests, JSON findings
  findings.py       parsing, repair and validation of the findings (evidence + severity required)
  claims.py         claim checker: claims of the final answer vs the evidence -> correction notes
  todos.py          todo list of the chat (update_todos tool) and the end-of-turn reminder
  card.py           data of the verification card shown under the answer
  coordinator.py    the end of a coding turn: fix rounds (max 2, shared), claim check, card

Submodules are imported where needed (the agent loop imports the tools, the tools import todos.py).
"""
