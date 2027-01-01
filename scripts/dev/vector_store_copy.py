"""
The owner's commands for the vector stores of the document collections (FEAT-22, knowledge.pgvector): copy a
collection from the local index to PostgreSQL and back, choose a collection's store, link a collection another
computer published. Every copy is idempotent and never deletes anything on the side it reads.

    python scripts/dev/vector_store_copy.py list                    collections, their store and namespace; the server's
    python scripts/dev/vector_store_copy.py health                  the server through CarlEgid's helper
    python scripts/dev/vector_store_copy.py push <collection>       local index -> its namespace (this computer's stale
                                                                    records there pruned, nobody else's)
    python scripts/dev/vector_store_copy.py pull <collection>       its namespace -> local index (missing chunks added)
    python scripts/dev/vector_store_copy.py use <collection> local|pgvector|default
    python scripts/dev/vector_store_copy.py link <collection> <namespace>    read a namespace another computer filled
    python scripts/dev/vector_store_copy.py unlink <collection>

<collection> is its id or its name (unique). It works on the engine's own database (paths.database_file) while the
engine runs (SQLite WAL); the server is the one of knowledge.pgvector_dsn (the switch need not be on to copy).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def open_index():
    from engine.core.settings import get_settings
    from engine.knowledge.knowledge_index import KnowledgeIndex
    from engine.storage.database import Database

    settings = get_settings()
    database = Database(settings.paths.database_file, settings.paths.conversations_file)
    index = KnowledgeIndex(database, None, settings.memory.embedding_model, [], options=settings.knowledge)
    index.data_dir = Path(settings.paths.data_dir)
    return index


def find(index, name_or_id: str) -> dict:
    rows = [dict(r) for r in index._db.query("SELECT * FROM knowledge_collections WHERE id = ? OR name = ? COLLATE NOCASE",
                                             (name_or_id, name_or_id))]
    if len(rows) != 1:
        raise SystemExit(f"{len(rows)} collections match {name_or_id!r}: use its id (list)")
    return rows[0]


async def run(args) -> int:
    from engine.knowledge.vector_stores.migration import pull_collection, push_collection
    from engine.knowledge.vector_stores.selection import collection_store, set_collection_store, store_of

    index = open_index()

    async def progress(text: str) -> None:
        print(text, flush=True)

    if args.command == "list":
        for row in index._db.query("SELECT * FROM knowledge_collections ORDER BY name COLLATE NOCASE"):
            row = dict(row)
            print(f"{row['id']}  {row['name']:30}  store={row.get('vector_store') or '(setting)'}"
                  f"  effective={collection_store(index.options, row)}  namespace={row.get('store_namespace') or row['id']}")
        try:
            for space in await store_of(index).namespaces():
                print(f"server: {space['namespace']}  {space['model']}  {space['dims']} dims  updated {space['updated_at']}")
        except Exception as exc:                          # no server: the local list is still useful
            print(f"server: not reached ({exc})")
        return 0
    if args.command == "health":
        print(json.dumps(await store_of(index).health(), indent=1))
        return 0
    row = find(index, args.collection)
    if args.command == "push":
        print(json.dumps(await push_collection(index, row, progress)))
    elif args.command == "pull":
        print(json.dumps(await pull_collection(index, row, progress)))
    elif args.command == "use":
        set_collection_store(index, row["id"], store="" if args.store == "default" else args.store)
        print(f"{row['name']}: store {args.store}")
    elif args.command == "link":
        set_collection_store(index, row["id"], namespace=args.namespace)
        print(f"{row['name']}: reads namespace {args.namespace}")
    elif args.command == "unlink":
        set_collection_store(index, row["id"], namespace="")
        print(f"{row['name']}: reads its own namespace")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Vector stores of the document collections (FEAT-22)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    commands.add_parser("health")
    for name in ("push", "pull", "unlink"):
        commands.add_parser(name).add_argument("collection")
    use = commands.add_parser("use")
    use.add_argument("collection")
    use.add_argument("store", choices=["local", "pgvector", "default"])
    link = commands.add_parser("link")
    link.add_argument("collection")
    link.add_argument("namespace")
    args = parser.parse_args(argv)
    try:
        return asyncio.run(run(args))
    finally:
        from engine.knowledge.vector_stores import pgvector_store
        pgvector_store.stop_workers()


if __name__ == "__main__":
    raise SystemExit(main())
