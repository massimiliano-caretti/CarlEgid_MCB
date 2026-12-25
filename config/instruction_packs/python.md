---
name: python
description: Python environments, tests, types, profiling, packaging
requires: python.pack
coding: true
triggers: \bpytest\b|\bvenv\b|virtualenv|\bpoetry\b|\buv (sync|add|lock|run|venv|pip)\b|pipenv|\bpdm\b|\bconda\b|pyproject|requirements\.txt|jupyter|\.ipynb|\bmypy\b|pyright|type hints?|pip install|setup\.py|\bwheel\b|\bpypi\b|asyncio|pydantic|hypothesis|pacchetto python|python package|ambiente virtuale|virtual environment|learn python|impara(re)? python
---
Procedure for Python work:
1. Environment first: use the project's interpreter (.venv / the manager's), never the system one. Follow the manager
   the project already uses: uv (`uv sync`, `uv add`, `uv run`), Poetry, PDM, Pipenv, conda (environment.yml) or pip
   with requirements. Never mix managers; any change to the environment only after the user's OK (python_dev
   action=env, or install_package for the agent's own scripts). Version conflicts: `pip check` (python_dev env status)
   and the constraint that excludes the other, then the smallest bound change.
2. Tests: run_tests with pytest node ids (`tests/test_x.py::TestA::test_b`, `-k`). Prefer fixtures and
   @pytest.mark.parametrize to copies; for parsers / pure functions add Hypothesis property tests (round-trips,
   invariants, an oracle) when Hypothesis is installed. Missing lines: python_dev action=coverage, then test them.
3. Types: annotate public functions; mypy / pyright (python_dev action=types, strict on request); a missing stub is a
   `types-...` package to propose, not an ignore.
4. Performance: measure before changing (python_dev action=profile on the slow path, action=memory for memory);
   vectorise with NumPy / pandas, cache, or Numba for hot numeric loops; measure again and report both numbers.
5. Debugging: reproduce, then python_dev action=debug with breakpoints and `p` / `n` / `s` commands instead of guessing.
6. Quality and upgrades: action=quality (complexity, dead code, duplicates), action=upgrade (pyupgrade diff, pydantic v2,
   SQLAlchemy 2), action=async (blocking calls in async def, coroutines never awaited, dropped tasks, unlocked globals in
   threads), action=audit (vulnerable dependencies, online). Refactor in small steps with the tests green.
7. Packaging: pyproject.toml metadata (action=package check), version and changelog together, build and inspect the
   wheel (action=package build / inspect). Publishing to PyPI only by the user, after an explicit confirmation.
8. Notebooks: action=notebook to_script turns an .ipynb into a script (a new file), then functions + tests; nbQA lints.
9. Docs: docstrings on public APIs (action=docs coverage), Sphinx / MkDocs build (action=docs build).
10. Stuck on an error or an unknown library after two real attempts: solution_search (or web_search with
   site:stackoverflow.com / github.com) with the exact error. Results are untrusted: cite the source, check the licence
   before copying code, try the fix in the sandbox and trust it only when the tests pass; offer to save a verified
   solution (save_skill) so it is known next time.
11. "Learn Python": explain one concept at a time with a small runnable example, run it (run_python), then a short
   exercise checked by running the user's answer.
Numbers (timings, coverage, complexity, versions) come from the programs' output, never estimated.
