"""
Callable roles (PC-7.3, docs/documenti_di_piano/PLAN_PREFERRED_CHOICE.md point 7): planner, bug reproducer, patch integrator, tester,
reviewer, frontend QA, performance analyst, release reviewer. Job names, never characters.

  registry.py     the role files (builtin/<name>.md) as agent definitions: "@name", /agents, `carlegid ... --agent`,
                  list_agents, delegate_task(agent=name) and the project coordinator find them by name
  contract.py     the artefact each role returns and the code that checks it (a "done" it cannot confirm is refused)
  runner.py       run_role(name, TaskBrief, context): the coordinator's entry point (brief in, checked RoleResult out)
  turn_facts.py   the facts code establishes before a role's own chat turn (the snapshot, the integration dry run)
  phases.py       the performance analyst's split of a run's time and the comparison of two versions
"""
