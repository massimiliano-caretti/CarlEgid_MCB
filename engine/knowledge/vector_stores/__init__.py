"""
Selectable vector stores of the document collections (FEAT-22, knowledge.pgvector, OFF by default): the contract
every store implements (contract.py), the index's own SQLite store (local_store.py), PostgreSQL + pgvector through a
helper process (pgvector_store.py), which store a collection uses (selection.py) and the copy between two stores
(migration.py). Nothing here is imported while the switch is off.
"""
