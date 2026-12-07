# README wording, MCP long jobs in the README, the FatturaPA schema path tested (2026-12-01)

Items: I213 M6 (README), L8.1 (README says what, never how well; no persons), F101 (schema.py tested without a
download). Offline only: no GPU, no staging instance, no download.

## L8.1: README wording

Method: `tests/tooling/test_readme_wording.py` (new). It scans the README's prose (fenced blocks dropped, inline code
blanked, so `--effort fast` or a mode named `accurate` are names, not claims) for quality or speed words (fast,
faster, best, better, accurate, efficient, instant, superior, outperforms, state of the art, high quality, ...), a
percentage, or "N x / N times faster|less|...", and fails on a line that does not point to docs/CLAIMS.md. A second
check fails on "synthetic person(s)", "person(s)" or "personality" in the prose. It is stricter than
`engine/maintenance/evaluation/claims.py` (comparatives only), which stays as it is.

| README (HEAD 959a32f8e vs this change) | before | after |
|---|---|---|
| quality / speed words without a CLAIMS link | 3 (l.121 "fast", l.139 "accurate", l.554 "fast") | 0 |
| person wording in the prose | 2 (l.9 "synthetic persons", l.261 "person's") | 0 |
| person wording in the quick-start code block | 1 ("or a person sleeps") | 0 |

Changes: the synthetic-persons sentence is gone; the stop script line says what `engine/app/stop_guard.py` really
checks (a running chat turn only); "(fast, sees images)" -> "(the small one, sees images)"; the OCR modes and the CI
stage are written as their names (`accurate`, `fast`); "the person's own words" -> "the user's own words".

Not changed (outside this task's files): the header comment of `scripts/launch/stop_carlegid.sh` still says "or a
person sleeps or rests in her night"; docs/CLAIMS.md keeps its "Words for the synthetic persons (L4.4)" section,
which `claims.experience_claims` cites. The TM-8 export manual part of L8.1 does not apply to CarlEgid (no export
folder; the private GitHub main is the distribution).

## I213 M6: README "Tools and MCP"

One paragraph after "CarlEgid as an MCP server": `ftj_` handle (30 days, kept across restarts) from start / resume,
taken by status / stop; with the 2026-07-28 tasks extension declared, start is a task (`tasks/get`, `tasks/update` for
its permission question, `tasks/cancel` = stop); results as resource links read with `resources/read`, weights never
sent; links to docs/CLIENTS.md (the example) and docs/TOOL_MODEL.md (the protocol). Facts checked against
`training/job_handles.py` (PREFIX `ftj_`, TTL_S 30 days) and TOOL_MODEL.md lines 447-512.

Checks: `tests/tooling/test_doc_paths.py`, `test_cited_paths.py`, `test_doc_counts.py`, `test_readme_architecture.py`,
`tests/unit/maintenance/test_evaluation_infra.py` (claims ledger, comparatives, experience words): all pass.
`scripts/ci/verify.sh --stage fast`: every test step passes; `version` fails because the version is raised by the
coordinator, `privacy` fails on 6 lines of files this change does not touch (vscode session.js, engine_client.js and
three test files: present at HEAD). The live part of M6 is M3 / M4's staging transcript.

## F101: engine/formats/fiscal/schema.py

Method: `tests/unit/formats/fiscal/test_fiscal_schema.py` (new, 10 tests, about 1 s). A hand-written XSD shaped like
the official FatturaPA one (target namespace, unqualified children, `versione` enumeration FPA12 / FPR12, a
`ds:Signature` reference, the `xs:import` of xmldsig-core-schema.xsd from its w3.org address) and a stub
xmldsig-core-schema.xsd next to it; the invoice is the real output of `fatturapa_write.create_invoice`.

Covered: a valid invoice gives [] (with a BOM too, with a `ds:Signature` too); a wrong element gives one
"line N: Element 'Wrong' ..." with the right line; a wrong `versione` names line 2; truncated XML gives "malformed
XML"; 60 bad values give exactly MAX_ERRORS (50) errors; no stub gives SchemaUnavailable naming the file, the folder
and the w3.org URL; an http import on a real loopback server that would answer with a valid schema gets no request
and the schema is reported unavailable; an http import resolves to the local copy by its file name; find_xsd: none,
explicit (missing / present, str or Path), the default name over the glob, the newest glob otherwise; a DOCTYPE with
an entity is refused (UnsafeDocument); invoice_bytes opens a .p7m by its suffix and a CMS file by its content, and the
extracted XML validates; no lxml gives SchemaUnavailable.

| schema.py statement coverage (coverage 7.17.3) | before | after |
|---|---|---|
| statements run / 60 | 18 (30 %) | 60 (100 %) |

Found: the engine's lxml 6.1.3 is built on libxml2 2.14.6, which has no HTTP client, so an http import cannot be
fetched even with `no_network=False` (tried in a scratch script); `no_network=True` stays as the second lock, and the
loopback test keeps the guarantee if a build with an HTTP client comes back. No defect found in schema.py.

Left (owner's OK needed): the check against the official XSDs, which need a download: FatturaPA
`Schema_del_file_xml_FatturaPA_v1.2.2.xsd` plus `xmldsig-core-schema.xsd` (w3.org), and the ISO 20022 SEPA
`pain.001` / `camt.053` schemas (sizes as in the TODO item: about 50 KB and about 100 KB each; to be confirmed at
download time), into `~/.local/share/carlegid/fiscal/`.
