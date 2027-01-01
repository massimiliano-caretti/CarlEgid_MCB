# jobrun

Runs the shell jobs of a project described in a TOML file:

```toml
[jobs.lint]
cmd = "ruff check ."

[jobs.test]
cmd = "pytest -q"
needs = ["lint"]
```

    python -m jobrun jobs.toml            # run every job
    python -m jobrun jobs.toml --dry-run  # print the order only
