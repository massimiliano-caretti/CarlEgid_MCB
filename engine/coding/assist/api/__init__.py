"""
Building blocks of the API cards (engine/coding/assist/api_cards.py, the public facade that re-exports them).

  - resolver_script.py: the scripts run by the project's interpreter (import guard, RESOLVE_SCRIPT, VERSIONS_SCRIPT)
  - model.py: limits, ApiName / ApiInfo / ApiCache, shared helpers
  - runner.py: subprocess helpers of run_json_script (restricted run with the import guard, partial JSON records)
  - names.py: which external names an edit starts using (Python / JS / Go), project-local names
  - python_resolve.py: Python records and the static reading of installed versions
  - js_resolve.py: JavaScript / TypeScript resolution from the .d.ts declarations
  - go_resolve.py: Go resolution with `go doc`
  - render.py: the lines of the card within a char budget

sandbox_isolated, run_json_script, resolve_python and the entry points (api_card, version_header) stay in
api_cards.py: tests patch api_cards.sandbox_isolated / api_cards.run_json_script, which those functions read.
"""
