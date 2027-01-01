"""
Read-only queries to public scientific databases (the science_db tool, engine/tools/web/science_databases.py).

  client.py   the HTTP layer: per-service rate limits, the bounded size (a bigger answer only after the user confirms
              with the size shown first), the public-only network hooks for users connected from the network, the raw
              answers saved in the chat's downloads folder with their source URL and retrieval date
  sources.py  one function per service (NCBI E-utilities, UniProt, Ensembl, RCSB PDB, AlphaFold DB, SIMBAD, VizieR,
              Gaia, MAST, NASA ADS, arXiv): documented public REST / TAP endpoints called with httpx, answers turned
              into compact text for the model

No client library is needed (astroquery lives only in the agent's Python environment): only httpx, already used by
the engine.
"""
