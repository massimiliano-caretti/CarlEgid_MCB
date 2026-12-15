"""
The Skill Creator's evaluation loop (SKC-2): test cases of a SKILL.md folder, runs with and without the skill through
CarlEgid's own sub-agent machinery, grades with evidence, a benchmark with mean and spread, the owner's review and
feedback, an improved SKILL.md drafted by the model, blind comparisons, and the description tuned on the REAL trigger
of a turn (the embedding search of the skill library), never on a model's guess.

The on-disk formats are the portable ones of Anthropic's skill-creator (Apache-2.0, read only as a specification),
so a skill and its tests move between tools unchanged:

    <skill>/evals/<case>/prompt.md        a settings block (tags, max_turns, timeout_seconds, allowed_tools), then the
                                          prompt as the user would type it
    <skill>/evals/<case>/case.yaml        schema_version "1.1", name (the folder's), expected_outcome
    <skill>/evals/<case>/graders/NN-*.md  one statement per file under a block naming its type (llm, or a check this
                                          package runs itself: file_exists, contains, regex, json_field, script)
    <skill>/evals/<case>/files/           the case's input files, copied into each run's working folder
    <skill>/evals/evals.json              the older format: read, never rewritten (a case folder of the same name wins)

    <data>/skill_evals/<key>/<skill>-workspace/iteration-N/
        skill.md                          the SKILL.md the with_skill runs used; previous_skill.md (old_skill runs)
        <case>/<config>/[run-K/]          outputs/ (the run's working folder), response.md, timing.json, grading.json
        benchmark.json, benchmark.md      pass rate, seconds and tokens per configuration: mean, stddev, min, max, delta
        feedback.json                     the owner's notes per case; improve.json, the drafted SKILL.md
    <data>/skill_evals/<key>/<skill>-workspace/triggers.json, optimization.json   the description's measurements

Modules:
  cases.py      read, validate and write the case folders; the legacy evals.json
  workspace.py  the workspace folders and their JSON files
  graders.py    the deterministic checks and the model grader; grading.json
  benchmark.py  the statistics, benchmark.json and benchmark.md
  model_ask.py  one model call answering JSON (grader, improver, judge, queries, descriptions)
  jobs.py       the one background job at a time: progress, cancel, waiting while the machine serves a person
  executor.py   one run: the specialist runner with a fresh context in the run's own folder (forked-skill task)
  runs.py       an iteration's runs, grades and benchmark
  improve.py    the improved SKILL.md from the feedback and the failures; blind comparison and its analysis
  triggers.py   the turn's own skill selection for a candidate description; optimize.py the description loop
  package.py    the .skill archive (the folder at the root of the zip)
  target.py     the skill under test: a SKILL.md the discovery found, never an arbitrary path

Runs start only from an explicit action of the owner (the routes: engine/api/routes/knowledge/skill_evals.py). Nothing
here is imported by a turn: ordinary prompts and tools are unchanged.
"""
