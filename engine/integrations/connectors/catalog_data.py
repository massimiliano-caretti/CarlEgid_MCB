"""
CN-4 databases: Qdrant, Elasticsearch, OpenSearch (their REST APIs, no library), DuckDB, Redis, MySQL / MariaDB,
MongoDB (their Python drivers, in CarlEgid's environment since 2026-10-29 and imported only when called;
drivers.py says the install command and its size when one is missing).

Read-only by default: SQL must be ONE read statement (engine/coding/language_packs/sqlkit.is_read_only_sql) and runs
in a read-only session or connection; Redis takes only the read commands of drivers.REDIS_READ; MongoDB only
find / count / aggregate without $out / $merge. The writes (`execute`, an upsert, a document) exist only with the
connector's `writes: true`, each one confirmed in a dialog.
"""

from __future__ import annotations

from engine.integrations.connectors.spec import (
    DATABASES, DRIVER, LIMIT, Auth, ConnectorSpec, Operation, flag, number, obj, strings, text,
)

COLLECTION = text("The collection's name")
INDEX = text("Index name or pattern (logs-*)")
SQL = text("ONE SQL statement")
ROWS = number("Rows at most", minimum=1, maximum=1000, default=100)


def _search_operations() -> tuple[Operation, ...]:
    """The Elasticsearch / OpenSearch REST calls (the two APIs agree on these)."""
    return (
        Operation("health", "The cluster's health", path="/_cluster/health"),
        Operation("indices", "The indices with their size and document count", path="/_cat/indices",
                  fixed_query={"format": "json", "bytes": "mb"}),
        Operation("mapping", "An index's fields", path="/{index}/_mapping", args={"index": INDEX},
                  required=("index",)),
        Operation("search", "Search an index with the query DSL", method="POST", path="/{index}/_search", args={
                  "index": INDEX, "query": obj("The request body: {\"query\": {...}, \"size\": 10, \"sort\": [...], "
                  "\"aggs\": {...}}")}, required=("index",), body_arg="query"),
        Operation("count", "How many documents match a query", method="POST", path="/{index}/_count", args={
                  "index": INDEX, "query": obj("{\"query\": {...}}")}, required=("index",), body_arg="query"),
        Operation("document", "One document by id", path="/{index}/_doc/{doc_id}", args={"index": INDEX,
                  "doc_id": text("Document id")}, required=("index", "doc_id")),
        Operation("index_document", "Write a document (created or replaced)", method="PUT",
                  path="/{index}/_doc/{doc_id}", args={"index": INDEX, "doc_id": text("Document id"),
                  "document": obj("The document")}, required=("index", "doc_id", "document"), body_arg="document",
                  write=True),
    )


QDRANT = ConnectorSpec(
    name="qdrant", label="Qdrant", group=DATABASES, summary="collections and points of a Qdrant vector database",
    docs="https://api.qdrant.tech/api-reference", default_url="http://localhost:6333",
    auth=Auth(kind="header", header="api-key", optional=True),
    secret_hint="the API key (none for a local server without one)",
    operations=(
        Operation("collections", "The collections", path="/collections", result="result"),
        Operation("collection", "One collection's configuration and size", path="/collections/{collection}",
                  args={"collection": COLLECTION}, required=("collection",), result="result"),
        Operation("scroll", "Read points with their payload (a filter selects them)", method="POST",
                  path="/collections/{collection}/points/scroll", args={"collection": COLLECTION, "limit": LIMIT,
                  "filter": obj("Qdrant filter {\"must\": [...]}"), "offset": text("next_page_offset of the "
                  "previous answer")}, required=("collection",), body=("limit", "filter", "offset"),
                  fixed_body={"with_payload": True, "with_vector": False}, result="result"),
        Operation("query", "Nearest points to a vector or to a point id", method="POST",
                  path="/collections/{collection}/points/query", args={"collection": COLLECTION,
                  "query": {"description": "A vector (list of numbers) or a point id", "anyOf": [
                      {"type": "array", "items": {"type": "number"}}, {"type": "string"}, {"type": "integer"}]},
                  "limit": LIMIT, "filter": obj("Qdrant filter"), "using": text("Named vector")},
                  required=("collection", "query"), body=("query", "limit", "filter", "using"),
                  fixed_body={"with_payload": True}, result="result"),
        Operation("count", "How many points match a filter", method="POST",
                  path="/collections/{collection}/points/count", args={"collection": COLLECTION,
                  "filter": obj("Qdrant filter")}, required=("collection",), body=("filter",),
                  fixed_body={"exact": True}, result="result"),
        Operation("upsert", "Write points (id, vector, payload)", method="PUT",
                  path="/collections/{collection}/points", args={"collection": COLLECTION, "points": {
                      "type": "array", "description": "The points", "items": {"type": "object", "properties": {
                          "id": {"description": "Point id (integer or UUID)", "anyOf": [{"type": "integer"},
                                                                                        {"type": "string"}]},
                          "vector": {"type": "array", "items": {"type": "number"}, "description": "The vector"},
                          "payload": obj("Its payload")}}}},
                  required=("collection", "points"), body=("points",), fixed_query={"wait": "true"},
                  result="result", write=True),
    ))

ELASTICSEARCH = ConnectorSpec(
    name="elasticsearch", label="Elasticsearch", group=DATABASES, summary="the indices of an Elasticsearch cluster",
    docs="https://www.elastic.co/docs/api/doc/elasticsearch/", default_url="http://localhost:9200",
    auth=Auth(prefix="ApiKey "), secret_hint="an API key (base64 id:key, Kibana > Stack Management > API keys) "
                                            "with read privileges on the indices",
    operations=_search_operations())

OPENSEARCH = ConnectorSpec(
    name="opensearch", label="OpenSearch", group=DATABASES, summary="the indices of an OpenSearch cluster",
    docs="https://docs.opensearch.org/latest/api-reference/", default_url="https://localhost:9200",
    auth=Auth(kind="basic"), secret_hint="the password of a user with read permissions on the indices",
    account_hint="the user name", operations=_search_operations())

DUCKDB = ConnectorSpec(
    name="duckdb", label="DuckDB", group=DATABASES,
    summary="SQL over a DuckDB database file, and over Parquet / CSV / JSON files through it (on this computer)",
    docs="https://duckdb.org/docs/stable/clients/python/overview", auth=Auth(kind="none"),
    dependency="duckdb", dependency_mb=20.0, account_hint="options.database = the .duckdb file (\"\" = in memory)",
    notes="Read-only connection (read_only=True); external access stays as DuckDB allows (files on this computer).",
    operations=(
        Operation("tables", "The tables and views with their columns", runner=DRIVER),
        Operation("query", "Run one read-only SQL statement (SELECT / WITH / DESCRIBE / SUMMARIZE...)",
                  args={"sql": SQL, "limit": ROWS}, required=("sql",), runner=DRIVER),
        Operation("execute", "Run one SQL statement that changes the database", args={"sql": SQL},
                  required=("sql",), runner=DRIVER, write=True),
    ))

REDIS = ConnectorSpec(
    name="redis", label="Redis", group=DATABASES, summary="keys and values of a Redis server",
    docs="https://redis.io/docs/latest/commands/ (redis-py client)", default_url="redis://localhost:6379/0",
    auth=Auth(kind="none"), dependency="redis", dependency_mb=1.0,
    secret_hint="the password (ACL user in `account`), none for a local server without one",
    operations=(
        Operation("scan", "Keys matching a pattern (SCAN, never KEYS)", args={"pattern": text("Glob, e.g. user:*",
                  default="*"), "limit": ROWS}, runner=DRIVER),
        Operation("command", "One read command: GET, MGET, HGETALL, LRANGE, SMEMBERS, ZRANGE, TYPE, TTL, INFO...",
                  args={"command": text("The command name"), "args": strings("Its arguments")},
                  required=("command",), runner=DRIVER),
        Operation("write_command", "One command that changes data: SET, DEL, EXPIRE, HSET, LPUSH, SADD, ZADD...",
                  args={"command": text("The command name"), "args": strings("Its arguments")},
                  required=("command",), runner=DRIVER, write=True),
    ))

MYSQL = ConnectorSpec(
    name="mysql", label="MySQL / MariaDB", group=DATABASES, summary="SQL over a MySQL or MariaDB database",
    docs="https://dev.mysql.com/doc/refman/8.4/en/ and https://pymysql.readthedocs.io/",
    default_url="localhost:3306", auth=Auth(kind="none"), dependency="pymysql", dependency_mb=0.2,
    secret_hint="the password", account_hint="the user name; options.database = the database",
    notes="Reads run in a READ ONLY transaction; a user with SELECT privileges only is the safest choice.",
    operations=(
        Operation("tables", "The tables of the database with their row estimates", runner=DRIVER),
        Operation("columns", "A table's columns", args={"table": text("Table name")}, required=("table",),
                  runner=DRIVER),
        Operation("query", "Run one read-only SQL statement", args={"sql": SQL, "limit": ROWS}, required=("sql",),
                  runner=DRIVER),
        Operation("execute", "Run one SQL statement that changes data", args={"sql": SQL}, required=("sql",),
                  runner=DRIVER, write=True),
    ))

MONGODB = ConnectorSpec(
    name="mongodb", label="MongoDB", group=DATABASES, summary="collections and documents of a MongoDB database",
    docs="https://www.mongodb.com/docs/languages/python/pymongo-driver/current/",
    default_url="mongodb://localhost:27017", auth=Auth(kind="none"), dependency="pymongo", dependency_mb=1.5,
    secret_hint="the password", account_hint="the user name; options.database = the database",
    operations=(
        Operation("collections", "The database's collections", runner=DRIVER),
        Operation("find", "Documents matching a filter", args={"collection": COLLECTION,
                  "filter": obj("MongoDB filter, e.g. {\"status\": \"open\"}"), "projection": obj("Fields to keep"),
                  "sort": obj("Field -> 1 / -1"), "limit": ROWS}, required=("collection",), runner=DRIVER),
        Operation("count", "How many documents match a filter", args={"collection": COLLECTION,
                  "filter": obj("MongoDB filter")}, required=("collection",), runner=DRIVER),
        Operation("aggregate", "An aggregation pipeline (no $out / $merge)", args={"collection": COLLECTION,
                  "pipeline": {"type": "array", "items": {"type": "object", "additionalProperties": True},
                               "description": "The stages"}, "limit": ROWS},
                  required=("collection", "pipeline"), runner=DRIVER),
        Operation("insert", "Insert one document", args={"collection": COLLECTION, "document": obj("The document")},
                  required=("collection", "document"), runner=DRIVER, write=True),
        Operation("update", "Update the documents matching a filter", args={"collection": COLLECTION,
                  "filter": obj("Which documents"), "update": obj("Update operators, e.g. {\"$set\": {...}}"),
                  "many": flag("All the matches, not only the first", default=False)},
                  required=("collection", "filter", "update"), runner=DRIVER, write=True),
    ))

DATA_SPECS = (QDRANT, ELASTICSEARCH, OPENSEARCH, DUCKDB, REDIS, MYSQL, MONGODB)
