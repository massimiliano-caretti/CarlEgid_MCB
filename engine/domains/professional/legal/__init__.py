"""
Italian and EU law for everyday needs: the computations and checks of the Legal agent
(engine/domains/professional/legal/agent.py; its tools are in engine/domains/professional/legal/tools.py).

  deadlines.py   the deadline calculator (days / months / years, dies a quo, holidays, Saturday, the August
                 suspension of procedural terms, backward and free terms) with the rule applied at every step
  employment.py  TFR (severance pay) year by year and notice periods from the collective agreement's table
  contracts.py   contract review against a checklist per contract type, unfair terms of consumer contracts, the
                 legal bounds of a residential lease
  letters.py     letters from templates with the provisions cited (diffida, messa in mora, recesso, reclamo, GDPR
                 access / erasure)
  sources.py     Normattiva (the version in force at a date) and EUR-Lex addresses and article extraction; local
                 versions of an act chosen by date
  citations.py   legal citations recognised and normalised; the claim check of the agent's reports

Every result is computed by code and carries NOTICE. Legal documents read by the tools mark the chat as confidential
(engine/security/privacy/sensitive.py, category "legal"); laws are public texts and do not.
"""

NOTICE = "Technical reading, not legal advice: for a specific case, ask a lawyer."
