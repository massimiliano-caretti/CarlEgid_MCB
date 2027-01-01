"""
The Legal domain agent: Italian (and EU) law for everyday needs, with the acts read from official sources.

It finds and reads the acts in force (Normattiva, the version valid at a date; EUR-Lex for EU law; local Akoma Ntoso /
NIR files), reviews contracts against a checklist per type (leases 4+4 / 3+2 / transitional / students, employment,
purchase, services, consumer: missing clauses, unfair terms), drafts letters from templates with the provisions
cited (diffida, messa in mora, recesso, reclamo, GDPR access / erasure), computes deadlines (dies a quo, holidays,
the August suspension) and employment figures (TFR, notice), and reads the documents of the field with the existing
tools (legislation, word_revisions, pdf_redaction_check, digital_signature, pec_mail, pct_check).

It cites ONLY what a tool returned: the acceptance check of its runs compares every "art. N <act>" and every court
decision of its report with the outputs of its tools (report_check, engine/domains/professional/legal/citations.py). Offered on specific
legal words (never "legge" or "contratto" alone), on its file formats, or "@legal"; owner only; the deadline
calculator stays in the main loop as a keyword-only read.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, Dependency, OnlineService
from engine.domains.professional.legal.citations import report_problems
from engine.domains.professional.legal.tools import (LegalContractReviewTool, LegalDeadlineTool, LegalEmploymentTool,  # noqa: F401  (main_tools: the .md)
                                      LegalLetterTool, LegalSourceTool)

PUBLIC = "Public law texts, anonymous request: only the act's identifier is sent, never the user's documents."
NORMATTIVA = OnlineService("normattiva", "Normattiva (online)", "Italian acts in force, the version valid at a date",
                           consent=False, note=PUBLIC)
EURLEX = OnlineService("eurlex", "EUR-Lex (online)", "EU regulations and directives, consolidated texts",
                       consent=False, note=PUBLIC)

AGENT = load_agent(
    Path(__file__).with_name("legal.md"),
    agent_tools=(LegalSourceTool, LegalContractReviewTool, LegalLetterTool, LegalEmploymentTool),
    dependencies=(
        Dependency("python_docx", "python-docx", ENGINE, "docx", "letters written as .docx, contracts in .docx read",
                   "MIT", {"any": "pip install python-docx (in CarlEgid's engine environment)"},
                   url="https://github.com/python-openxml/python-docx"),
        Dependency("pypdf", "pypdf", ENGINE, "pypdf", "contracts and court documents in PDF read", "BSD-3-Clause",
                   {"any": "pip install pypdf (in CarlEgid's engine environment)"},
                   url="https://github.com/py-pdf/pypdf"),
    ),
    online=(NORMATTIVA, EURLEX),
    report_check=report_problems,
)
