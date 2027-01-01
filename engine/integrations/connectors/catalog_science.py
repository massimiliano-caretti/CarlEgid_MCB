"""
CN-5 science / ML: Hugging Face Hub, Zenodo, OSF, Kaggle, MLflow, Zotero. Read-only except MLflow's set_tag.

Endpoints from the services' documentation (read 2026-10-29):

  huggingface  huggingface.co/docs/hub/api: GET /api/models|datasets|spaces?search=&author=&sort=&limit=, GET
               /api/models|datasets/{repo_id}; a token (Bearer) only for gated / private repositories
  zenodo       developers.zenodo.org: GET /api/records?q=&size=&sort=, GET /api/records/{id}; public records need no
               token
  osf          developer.osf.io (JSON:API v2): GET /v2/nodes/?filter[title]=, /v2/nodes/{id}/, /v2/nodes/{id}/files/,
               /v2/preprints/?filter[title]=; a personal access token (Bearer) for private projects
  kaggle       the Kaggle public API v1 (github.com/Kaggle/kaggle-api): GET /api/v1/datasets/list?search=,
               /competitions/list?search=, /kernels/list?search=; HTTP Basic with the user name (account) and the key
  mlflow       mlflow.org/docs/latest/api_reference/rest-api.html (REST 2.0): experiments/search (POST),
               experiments/get, runs/search (POST, a read), runs/get, metrics/get-history, registered-models/search;
               set-tag is the one write. The owner's tracking server (often http://127.0.0.1:5000): no auth, or a
               Bearer token
  zotero       www.zotero.org/support/dev/web_api/v3/basics: https://api.zotero.org/{users|groups}/{id}/items?q=,
               /items/top, /items/{key}, /collections, /collections/{key}/items; header Zotero-API-Key,
               Zotero-API-Version 3
scholarly.py (OpenAlex, Crossref, arXiv, PubMed, Semantic Scholar, DBLP) is the academic agent's and is not
duplicated here.
"""

from __future__ import annotations

from typing import Any

from engine.integrations.connectors.spec import (
    LIMIT, SCIENCE, Auth, ConnectorSpec, Operation, choice, ident, keep, number, strings, text,
)

REPO = ident("Repository id, owner/name")
PAGE = number("Page", minimum=1)
SORT_HF = choice("Sort", ("downloads", "likes", "lastModified", "trendingScore"))
HF_LIST = ("id", "author", "downloads", "likes", "pipeline_tag", "library_name", "lastModified", "tags", "private",
           "gated")


def _hf_search(kind: str) -> Operation:
    return Operation(f"search_{kind}", f"Search {kind} on the Hub", path=f"/api/{kind}", args={
        "search": text("Words"), "author": ident("Owner"), "filter": text("Tag, e.g. text-generation"),
        "sort": SORT_HF, "limit": LIMIT}, query=("search", "author", "filter", "sort", "limit"),
        fixed_query={"direction": "-1"}, shape=keep(HF_LIST))


def _hf_repo(answer: Any) -> Any:
    if not isinstance(answer, dict):
        return answer
    return {**keep(HF_LIST + ("sha", "cardData"))(answer),
            "files": [item.get("rfilename") for item in (answer.get("siblings") or [])][:200]}


HUGGINGFACE = ConnectorSpec(
    name="huggingface", label="Hugging Face Hub", group=SCIENCE,
    summary="models, datasets and Spaces: search and repository details",
    docs="https://huggingface.co/docs/hub/api", base_url="https://huggingface.co", auth=Auth(optional=True),
    secret_hint="an access token (read), only for gated or private repositories", read_only=True,
    keywords=r"hugging\s*face|\bhf hub\b|huggingface\.co",
    operations=(
        _hf_search("models"), _hf_search("datasets"), _hf_search("spaces"),
        Operation("model", "One model: tags, library, downloads, files", path="/api/models/{repo_id}",
                  args={"repo_id": REPO}, required=("repo_id",), slash_path=("repo_id",), shape=_hf_repo),
        Operation("dataset", "One dataset: tags, card data, files", path="/api/datasets/{repo_id}",
                  args={"repo_id": REPO}, required=("repo_id",), slash_path=("repo_id",), shape=_hf_repo),
    ))


def _zenodo_record(item: Any) -> Any:
    if not isinstance(item, dict):
        return item
    meta = item.get("metadata") or {}
    return {"id": item.get("id"), "doi": item.get("doi") or meta.get("doi"), "title": meta.get("title"),
            "creators": [c.get("name") for c in meta.get("creators") or [] if isinstance(c, dict)][:20],
            "publication_date": meta.get("publication_date"),
            "resource_type": (meta.get("resource_type") or {}).get("type"), "access_right": meta.get("access_right"),
            "url": (item.get("links") or {}).get("self_html"),
            "files": [f.get("key") for f in item.get("files") or [] if isinstance(f, dict)][:50]}


def _zenodo_hits(answer: Any) -> Any:
    hits = (answer.get("hits") or {}) if isinstance(answer, dict) else {}
    return {"total": hits.get("total"), "records": [_zenodo_record(item) for item in hits.get("hits") or []]}


ZENODO = ConnectorSpec(
    name="zenodo", label="Zenodo", group=SCIENCE,
    summary="open research records (datasets, software, papers): search and details",
    docs="https://developers.zenodo.org/", base_url="https://zenodo.org", auth=Auth(optional=True),
    secret_hint="a personal access token (only for restricted records)", read_only=True, keywords=r"\bzenodo\b",
    operations=(
        Operation("search", "Search published records (Elasticsearch query syntax)", path="/api/records", args={
                  "q": text("Query"), "size": LIMIT, "page": PAGE,
                  "sort": choice("Order", ("bestmatch", "mostrecent"))},
                  query=("q", "size", "page", "sort"), shape=_zenodo_hits),
        Operation("record", "One record", path="/api/records/{record_id}", args={"record_id": ident("Record id")},
                  required=("record_id",), shape=_zenodo_record),
    ))


def _osf(answer: Any) -> Any:
    data = answer.get("data", answer) if isinstance(answer, dict) else answer

    def one(item: Any) -> Any:
        if not isinstance(item, dict):
            return item
        attributes = item.get("attributes") or {}
        return {"id": item.get("id"), "type": item.get("type"),
                **{key: attributes.get(key) for key in ("title", "name", "description", "date_created",
                                                        "date_modified", "public", "category", "kind", "size")
                   if key in attributes},
                "url": (item.get("links") or {}).get("html")}

    return [one(item) for item in data] if isinstance(data, list) else one(data)


OSF_NODE = ident("Project id")
OSF = ConnectorSpec(
    name="osf", label="OSF (Open Science Framework)", group=SCIENCE, summary="projects, preprints and their files",
    docs="https://developer.osf.io/", base_url="https://api.osf.io/v2", auth=Auth(optional=True),
    secret_hint="a personal access token (only for private projects)", read_only=True,
    keywords=r"\bosf\b|open science framework",
    operations=(
        Operation("search_projects", "Public projects whose title contains the words", path="/nodes/",
                  args={"title": text("Title words")}, required=("title",), query=("title=filter[title]",),
                  shape=_osf),
        Operation("project", "One project", path="/nodes/{node_id}/", args={"node_id": OSF_NODE},
                  required=("node_id",), shape=_osf),
        Operation("files", "Files of a project (OSF Storage)", path="/nodes/{node_id}/files/osfstorage/",
                  args={"node_id": OSF_NODE}, required=("node_id",), shape=_osf),
        Operation("search_preprints", "Preprints whose title contains the words", path="/preprints/",
                  args={"title": text("Title words")}, required=("title",), query=("title=filter[title]",),
                  shape=_osf),
    ))

KAGGLE = ConnectorSpec(
    name="kaggle", label="Kaggle", group=SCIENCE, summary="datasets, competitions and notebooks: search",
    docs="https://github.com/Kaggle/kaggle-api", base_url="https://www.kaggle.com/api/v1", auth=Auth(kind="basic"),
    secret_hint="the API key (the 'key' of kaggle.json)", account_hint="the Kaggle user name of the key",
    read_only=True, keywords=r"\bkaggle\b",
    operations=(
        Operation("search_datasets", "Datasets matching the words", path="/datasets/list",
                  args={"search": text("Words"), "page": PAGE}, query=("search", "page"),
                  shape=keep(("ref", "title", "subtitle", "totalBytes", "lastUpdated", "downloadCount", "voteCount",
                              "licenseName", "url"))),
        Operation("search_competitions", "Competitions matching the words", path="/competitions/list",
                  args={"search": text("Words")}, query=("search",),
                  shape=keep(("ref", "title", "deadline", "category", "reward", "teamCount", "url"))),
        Operation("search_notebooks", "Notebooks matching the words", path="/kernels/list",
                  args={"search": text("Words")}, query=("search",),
                  shape=keep(("ref", "title", "author", "lastRunTime", "totalVotes", "language"))),
    ))

MLFLOW_API = "/api/2.0/mlflow"
RUN_ID = ident("Run id")
MLFLOW = ConnectorSpec(
    name="mlflow", label="MLflow tracking server", group=SCIENCE,
    summary="experiments, runs, metrics and registered models", default_url="http://127.0.0.1:5000",
    docs="https://mlflow.org/docs/latest/api_reference/rest-api.html", auth=Auth(optional=True),
    secret_hint="a token, only when the server asks for one (Databricks)", keywords=r"\bmlflow\b",
    operations=(
        Operation("search_experiments", "Experiments (filter: MLflow search syntax)", method="POST",
                  path=f"{MLFLOW_API}/experiments/search",
                  args={"filter": text("e.g. name LIKE 'bert%'"), "max_results": LIMIT},
                  body=("filter", "max_results")),
        Operation("experiment", "One experiment", path=f"{MLFLOW_API}/experiments/get",
                  args={"experiment_id": ident("Id")}, required=("experiment_id",), query=("experiment_id",)),
        Operation("search_runs", "Runs of experiments (filter: e.g. metrics.rmse < 1)", method="POST",
                  path=f"{MLFLOW_API}/runs/search", args={
                  "experiment_ids": {**strings("Experiment ids"), "maxItems": 20}, "filter": text("Filter"),
                  "max_results": LIMIT, "order_by": {**strings("e.g. metrics.rmse ASC"), "maxItems": 5}},
                  required=("experiment_ids",), body=("experiment_ids", "filter", "max_results", "order_by")),
        Operation("run", "One run: params, metrics, tags", path=f"{MLFLOW_API}/runs/get", args={"run_id": RUN_ID},
                  required=("run_id",), query=("run_id",)),
        Operation("metric_history", "Every value of one metric of a run", path=f"{MLFLOW_API}/metrics/get-history",
                  args={"run_id": RUN_ID, "metric_key": ident("Metric")}, required=("run_id", "metric_key"),
                  query=("run_id", "metric_key")),
        Operation("search_models", "Registered models", path=f"{MLFLOW_API}/registered-models/search",
                  args={"filter": text("e.g. name LIKE 'prod%'"), "max_results": LIMIT},
                  query=("filter", "max_results")),
        Operation("set_tag", "Set a tag on a run", method="POST", path=f"{MLFLOW_API}/runs/set-tag",
                  args={"run_id": RUN_ID, "key": ident("Tag"), "value": text("Value")},
                  required=("run_id", "key", "value"), body=("run_id", "key", "value"), write=True),
    ))


def _zotero(answer: Any) -> Any:
    def one(item: Any) -> Any:
        if not isinstance(item, dict):
            return item
        data = item.get("data") or {}
        creators = [" ".join(filter(None, (c.get("firstName"), c.get("lastName")))) or c.get("name")
                    for c in data.get("creators") or [] if isinstance(c, dict)]
        return {"key": item.get("key"), "type": data.get("itemType"), "title": data.get("title") or data.get("name"),
                "creators": creators[:20], "date": data.get("date"), "DOI": data.get("DOI"), "url": data.get("url"),
                "collections": data.get("collections"), "tags": [t.get("tag") for t in data.get("tags") or []][:20]}

    return [one(item) for item in answer] if isinstance(answer, list) else one(answer)


JSON = {"format": "json"}
ZOTERO = ConnectorSpec(
    name="zotero", label="Zotero (cloud library)", group=SCIENCE,
    summary="items and collections of a Zotero web library",
    docs="https://www.zotero.org/support/dev/web_api/v3/basics",
    base_url="https://api.zotero.org/{library_type}/{library_id}",
    auth=Auth(kind="header", header="Zotero-API-Key", optional=True), headers={"Zotero-API-Version": "3"},
    defaults={"library_type": "users"}, choices={"library_type": ("users", "groups")},
    secret_hint="an API key (zotero.org/settings/keys, read access; only for a private library)", read_only=True,
    keywords=r"\bzotero\b",
    notes="options.library_id: the user id shown at zotero.org/settings/keys, or a group id with options.library_type "
          "groups",
    operations=(
        Operation("search", "Items matching the words", path="/items", args={
                  "q": text("Words (title, creator, year)"), "limit": LIMIT,
                  "qmode": choice("Where to look", ("titleCreatorYear", "everything"))},
                  query=("q", "limit", "qmode"), fixed_query=JSON, shape=_zotero),
        Operation("top_items", "Top-level items, newest first", path="/items/top", args={"limit": LIMIT},
                  query=("limit",), fixed_query={**JSON, "sort": "dateModified"}, shape=_zotero),
        Operation("item", "One item", path="/items/{item_key}", args={"item_key": ident("Item key")},
                  required=("item_key",), fixed_query=JSON, shape=_zotero),
        Operation("collections", "Collections", path="/collections", args={"limit": LIMIT}, query=("limit",),
                  fixed_query=JSON, shape=_zotero),
        Operation("collection_items", "Items of a collection", path="/collections/{collection_key}/items",
                  args={"collection_key": ident("Collection key"), "limit": LIMIT}, required=("collection_key",),
                  query=("limit",), fixed_query=JSON, shape=_zotero),
    ))

SCIENCE_SPECS = (HUGGINGFACE, ZENODO, OSF, KAGGLE, MLFLOW, ZOTERO)
