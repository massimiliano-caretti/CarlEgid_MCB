"""
Change-approval policies for merges (TODO_LIST.md RG-6; integrations.forge_watch.auto_merge, off by default).

A repository may let CarlEgid merge some pull requests by itself: the ones its policy file describes.

  policy.py     the file .carlegid/approvals.yml read from the BASE branch (never from the pull request), validated:
                an unknown key or a wrong value is an error shown to the owner, and a malformed policy means "ask"
  evaluate.py   the pure evaluator: (policy, facts of the change) -> {merge | ask | refuse, rule, reasons}; the first
                matching rule wins; the hard limits no policy can lift come first (the policy file itself, protected
                paths, a diff over the limit, failing or missing checks, an upheld review finding, a force-push, a
                base branch the policy does not name)
  runner.py     after the forge watcher's review of a pull request: the facts read from the forge, the evaluation,
                the head commit read again right before merging (a pull request that moved asks again), the merge
                tied to that commit and a row in the audit log naming the rule and the head commit

Off in two places: the setting (nothing is read or evaluated while it is false) and the repository's own file
(`enabled: true`). A merge asked in the chat is not changed: forge_pr's merge still needs the user's request.
"""
