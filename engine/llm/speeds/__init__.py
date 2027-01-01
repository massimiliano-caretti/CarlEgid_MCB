"""
The measured speeds of the models on this machine (moved down from engine.agents.strategy in G:001.0070, C4: the model
catalogue and the residency read them, and engine.llm may not import the agents):

  identity   which model the speeds belong to: name @digest +backend ~split (identity.py)
  store      SpeedStore: prefill / generation tokens per second per model identity and machine, the learned step
             profile of the turns, the measured seconds of the extra strategies (data/strategy_speeds.json)
  constants  the measuring thresholds and the conservative step profile used until turns teach the real one
  machine    the machine key of this process (CPUs, RAM, GPU memory) and cold_prefill_stats
The agents' cost estimator (engine.agents.strategy.strategy_budget) builds its budgets on top of these.
"""
