"""
The phases of one chat turn (ChatRunner._run_turn, engine/agents/chat/runner.py), in order:

    prepare         prepare.py     the slot, the saved message, effort, routing and model, the tool context, the kind
                                   of turn; False = the turn ends here (instant answer, Arena, missing model, hook)
    select_tools    tools.py       the independent lookups and the turn's tool list
    gather_context  context.py     packs, playbooks, notes and the context budget
    plan_prompt     context.py     the prompt builder (stable snapshot, D85), tool fit, reply reserve, summary
    run_loop        loop_run.py    the AgentLoop, its preparations and its run
    finalize        finalize.py    verification, strategies, learning, cards, after-turn work
    interrupted / failed / cleanup   cleanup.py   how it ended; the cleanup always runs

The package re-exports nothing: ChatRunner calls each module's function (prepare.prepare, tools.select_tools...), so
a test patches a name where the phase reads it (e.g. turn_phases.context.situation). They share one TurnState
(state.py): each phase writes its group of fields and reads the earlier ones. The split (AR-12) changed no
behaviour: tests/unit/agents/chat/test_turn_characterisation.py holds the golden events and prompts recorded before it.
"""
