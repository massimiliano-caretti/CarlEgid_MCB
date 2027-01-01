"""
Build/test adapters for the ecosystems beyond frameworks.py, split by concern (re-exported by
engine/coding/verification/build_adapters.py, the module every caller imports):
  - common.py: constants, test categories, Detection / ContainerInfo, file and tool helpers
  - discovery.py: container test setups and workspaces (JS, Python, Cargo, go.work)
  - detection.py: framework detection (JS workspaces, Deno, Bun, Bazel, late ecosystems) and build-tool helpers
  - commands.py: plan_adapter (the PlannedRun of every adapter framework) and per-package commands
  - results.py: parse_adapter and the report / output parsers (JUnit, TRX, ctest, rspec, dart, mix, minitest...)
  - selection.py: test files, impact selection, unit / integration / e2e categories
"""
