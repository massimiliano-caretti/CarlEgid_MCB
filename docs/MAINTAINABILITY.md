# Maintainability per area (L5.3)

Generated on 2026-12-10 at G:001.0662 by scripts/dev/maintainability_report.py (its docstring has the commands). Module map: docs/DEPENDENCY_MAP.md.

## Line coverage per area

| Area | Coverage | Statements | Files | Gate (>= 80 %) |
|---|---|---|---|---|
| app | 86.4 % | 2361 | 19 | ok |
| domains | 87.3 % | 115657 | 1203 | ok |
| formats | 88.8 % | 54678 | 362 | ok |
| tools | 89.2 % | 28187 | 241 | ok |
| integrations | 89.3 % | 23440 | 182 | ok |
| coding | 89.4 % | 42762 | 333 | ok |
| knowledge | 90.1 % | 5376 | 42 | ok |
| security | 90.3 % | 9995 | 68 | ok |
| maintenance | 90.7 % | 4183 | 46 | ok |
| assistant | 91.0 % | 23414 | 235 | ok |
| sandbox | 91.8 % | 3518 | 30 | ok |
| llm | 92.3 % | 18930 | 175 | ok |
| memory | 92.5 % | 5950 | 60 | ok |
| agents | 92.5 % | 41310 | 375 | ok |
| storage | 92.7 % | 3625 | 48 | ok |
| api | 93.7 % | 20496 | 249 | ok |
| core | 93.9 % | 7797 | 98 | ok |
| **all measured** | **89.7 %** | 411679 | | ok |
| run in another process (SUBPROCESS, not measurable here) | 22.9 % seen | 15672 | 75 | apart |

## Least covered modules (under 60 %, at least 80 statements)

| Module | Coverage | Statements |
|---|---|---|
| engine/integrations/earth_live.py | 50.4 % | 125 |
| engine/integrations/browser/pane_page.py | 58.1 % | 124 |
| engine/domains/computing/sysadmin/fixes/maintenance.py | 59.4 % | 175 |
| engine/formats/health/fhir/describer.py | 59.7 % | 372 |
| engine/tools/desktop/volume.py | 59.7 % | 144 |
| engine/domains/science/mlresearch/tools/budget.py | 59.8 % | 97 |

## Split plans for the files over the line limit (parts of at most 450 lines)

Engine files still over the limit. Those that run in another process are kept whole on purpose (L5.3b, the owner's decision): each says why; the others get a plan to review, never applied by this script.

- `engine/sandbox/helpers/pylib/carlegid_arrays.py`: 914 lines (listed 914); kept whole: it runs in the agent's own Python inside the task sandbox, not in the engine: the engine starts the helper by its file path, and the helper (or the agent's script) finds the pylib modules by their folder on sys.path / PYTHONPATH (engine/tools/code/math.py, execution.py, domains/science/mathematics): they are read by file, outside the engine package, often by another environment, and a split would move code that Python must find at a fixed place
- `engine/coding/runtime_trace/py_tracer.py`: 877 lines (listed 877); kept whole: a standalone script copied, alone, next to the traced program and run inside it (engine/coding/runtime_trace/__init__.py): it imports nothing of CarlEgid and must stay one file
- `engine/sandbox/helpers/math_engine.py`: 823 lines (listed 823); kept whole: it runs in the agent's own Python inside the task sandbox, not in the engine: the engine starts the helper by its file path, and the helper (or the agent's script) finds the pylib modules by their folder on sys.path / PYTHONPATH (engine/tools/code/math.py, execution.py, domains/science/mathematics): they are read by file, outside the engine package, often by another environment, and a split would move code that Python must find at a fixed place
- `engine/sandbox/helpers/pylib/carlegid_math/analysis.py`: 773 lines (listed 773); kept whole: it runs in the agent's own Python inside the task sandbox, not in the engine: the engine starts the helper by its file path, and the helper (or the agent's script) finds the pylib modules by their folder on sys.path / PYTHONPATH (engine/tools/code/math.py, execution.py, domains/science/mathematics): they are read by file, outside the engine package, often by another environment, and a split would move code that Python must find at a fixed place
- `engine/sandbox/helpers/pylib/carlegid_math/algebra.py`: 624 lines (listed 624); kept whole: it runs in the agent's own Python inside the task sandbox, not in the engine: the engine starts the helper by its file path, and the helper (or the agent's script) finds the pylib modules by their folder on sys.path / PYTHONPATH (engine/tools/code/math.py, execution.py, domains/science/mathematics): they are read by file, outside the engine package, often by another environment, and a split would move code that Python must find at a fixed place
- `engine/sandbox/helpers/pylib/carlegid_math/noneuclid.py`: 612 lines (listed 612); kept whole: it runs in the agent's own Python inside the task sandbox, not in the engine: the engine starts the helper by its file path, and the helper (or the agent's script) finds the pylib modules by their folder on sys.path / PYTHONPATH (engine/tools/code/math.py, execution.py, domains/science/mathematics): they are read by file, outside the engine package, often by another environment, and a split would move code that Python must find at a fixed place
