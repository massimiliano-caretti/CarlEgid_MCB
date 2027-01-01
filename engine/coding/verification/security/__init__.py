"""
Modules of the deterministic security / quality gate; engine/coding/verification/security_gate.py is the facade
that re-exports every name (import from there).

  common            levels, severities, limits, tool-output helpers (_json_in, _read, ...)
  secret_scan       secret rules, scan_secrets / mask_secrets, is_gitignored, secret_note
  sast              built-in SAST rules, bandit / semgrep parsers
  dependencies      manifests / lockfiles, new_dependencies, project_dependencies
  vulnerabilities   Vulnerability, audit tool parsers (pip-audit, npm audit, cargo audit, govulncheck...)
  licenses          normalize_license, license_verdict, npm / cargo license lookup
  sbom              CycloneDX 1.5 SBOM (build_sbom, purl)
  outcome           SecurityOutcome
  gate              SecurityGate (orchestration)
"""
