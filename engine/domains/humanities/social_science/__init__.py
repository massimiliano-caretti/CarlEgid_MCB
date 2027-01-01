"""
Social science: the computed parts of the "analyst" domain agent (engine/domains/humanities/social_science/agent.py).

Every number the agent reports comes from here (or from R / PSPP run by these modules), never from the model.

  modules      the agent's MODULES (one per software / method): tools, playbook, triggers, file formats,
               dependencies; built-in ones and the ones a CarlEgid package registers
  corpus       IRaMuTeQ corpora (`****` lines with `*variable_modality`): parse, check, write, build from tables /
               documents / speaker transcripts, anonymise with a protected mapping
  textstats    forms, frequencies, hapax, specificities (Lafon, hypergeometric), concordances, repeated segments
  stats        exact hypergeometric tails and test values (v-test) shared by text and factorial analyses
  factorial    CA, MCA and PCA by SVD (NumPy), test values of categories, Ward clustering of the factor scores,
               description of the classes (catdes-style v-tests): SPAD-like exploratory analysis
  data         tables read for the analyses: CSV / TSV here, SPSS / Stata / SAS / R / Excel / ODS through the agent's
               Python (agent_helpers/socialscience_data.py, sandboxed)
  rengine      R scripts with a fixed seed (rainette Reinert, FactoMineR MCA / HCPC, the user's own R), run sandboxed
  spss         SPSS syntax written from a request, run headless with PSPP, errors located, .spv converted
  formats      ELAN .eaf, networks (GEXF / GraphML / Pajek), qualitative coding (REFI-QDA .qdpx, QualCoder,
               Taguette), IRaMuTeQ result folders
  svgplot      factor maps as SVG files (shown in the side panel)
"""
