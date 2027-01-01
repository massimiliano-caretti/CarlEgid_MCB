"""
Delegation: how the main agent hands a task to a sub-agent (delegate_task / delegate_parallel) and gets it back.

  options.py     the agent.delegation_* / agent.nested_delegation switches
  turn.py        DelegationTurn: what one turn knows for its delegations (request, attachments, Intent Contract,
                 offers, outcomes, resumable runs), attached to the turn's ToolContext by the chat runner
  brief.py       the sub-agent's first message: the delegated task + the user's own context (I183)
  outcome.py     the structured outcome of a run and its header for the main agent (I184)
  acceptance.py  the acceptance check of a run and the retry policy (I184)
  offers.py      what the model did with the offered agents, tie-break lines, run-page record (I185)
  budget.py      step budget and model of a sub-agent run (I188)
  helpers.py     nested delegation to declared helper agents, depth 1 (I190)
  waiting.py     a run that asked the user a question: the turn ends on it, the user's answer continues that run

Every switch off leaves the sub-agents' prompts and the tool results byte-identical to the behaviour before.
"""
