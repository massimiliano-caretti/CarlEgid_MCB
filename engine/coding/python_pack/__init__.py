"""
Python support of the coding turns beyond what every coding turn already has (run_tests with pytest, ruff, the
static checks, the security gate, lookup_api, install_package):

  - the PYTHON LANGUAGE PACK (engine/coding/language_packs/python.py): a Python project's coding turns get a short note
    (interpreter, environment manager, test ids, lint) once per chat, python_session when the project works with
    notebooks or data libraries, and the python_dev / solution_search tools when the request asks for them;
  - project.py    detection, the environment manager (uv / poetry / pdm / pipenv / conda / pip), the project's
                  interpreter (POSIX and Windows layouts), the optional development programs and their install hints;
  - analysis.py   static analysis computed from the code with the standard library: complexity, duplicates,
                  docstring and annotation coverage, asyncio pitfalls, known migrations (pydantic v2, SQLAlchemy 2);
  - runners.py    command lines and output parsers of the optional programs (mypy, pyright, radon, vulture, pip-audit,
                  coverage, cProfile / pstats, the pdb driver, tracemalloc), notebooks and packages (wheels, sdists).

Nothing is installed: every optional program is used when it is there, and its absence is explained with the exact
install command for this operating system (the user decides).
"""
