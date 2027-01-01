"""
Merging the work of several isolated runs into one project (SG-7): one run at a time, conflicts resolved keeping
both intents (generated files by a data rule, code by the model with both sides and the base), the touched files'
tests after each run, a run rolled back when they fail, and a report of what was merged and what needs the user.

  runs.py         the runs a merge takes (Arena store records) and their order
  text_merge.py   the 3-way merge of one file (git merge-file in a git repository, Python otherwise)
  generated.py    the data rules of generated files (union of keys / lines, a declared rebuild command)
  resolver.py     the model's resolution of a code conflict, checked (no marker left, the file parses)
  coordinator.py  the merge itself (merge_runs) with its hooks: model, tests, rebuild, restore point, status
  report.py       the report: merged, merged with resolved conflicts, left for the user

Nothing here is imported by a turn that does not merge.
"""
