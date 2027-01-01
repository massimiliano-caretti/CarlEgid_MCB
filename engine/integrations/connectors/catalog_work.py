"""
CN-2 work: Todoist, Asana, Trello, ClickUp, Airtable, Baserow.

Every operation follows the service's official REST reference (the `docs` of each entry, read 2026-10-29): reads
first, the writes (a new task / card / row, closing a task, a comment) offered only with the connector's
`writes: true` and confirmed one by one. Personal tokens everywhere (no OAuth client needed).
"""

from __future__ import annotations

from engine.integrations.connectors.spec import (
    WORK, LIMIT, Auth, ConnectorSpec, Operation, flag, number, obj, strings, text,
)

CURSOR = text("The next_cursor of the previous answer, to read the next page")


def asana_data(fields: tuple[str, ...]):
    """Asana wraps every request body in {"data": {...}}."""
    def prepare(arguments: dict) -> dict:
        data = {key: arguments[key] for key in fields if arguments.get(key) not in (None, "")}
        return {**arguments, "payload": {"data": data}}
    return prepare


def airtable_records(arguments: dict) -> dict:
    record = {"fields": arguments.get("fields") or {}}
    if arguments.get("record_id"):
        record["id"] = arguments["record_id"]
    return {**arguments, "payload": {"records": [record], "typecast": bool(arguments.get("typecast"))}}


TODOIST = ConnectorSpec(
    name="todoist", label="Todoist", group=WORK, summary="the owner's Todoist projects, tasks and comments",
    docs="https://developer.todoist.com/api/v1/", base_url="https://api.todoist.com/api/v1",
    secret_hint="the personal API token (Settings > Integrations > Developer)",
    operations=(
        Operation("projects", "The projects", path="/projects", args={"limit": LIMIT, "cursor": CURSOR},
                  query=("limit", "cursor")),
        Operation("tasks", "Active tasks, optionally of one project", path="/tasks", args={
                  "project_id": text("Only this project"), "limit": LIMIT, "cursor": CURSOR},
                  query=("project_id", "limit", "cursor")),
        Operation("filter", "Tasks matching a Todoist filter (today, overdue, #Work & p1, due before: +7 days...)",
                  path="/tasks/filter", args={"query": text("The filter"), "limit": LIMIT, "cursor": CURSOR},
                  required=("query",), query=("query", "limit", "cursor")),
        Operation("task", "One task", path="/tasks/{task_id}", args={"task_id": text("The task id")},
                  required=("task_id",)),
        Operation("comments", "A task's comments", path="/comments", args={"task_id": text("The task id")},
                  required=("task_id",), query=("task_id",)),
        Operation("task_create", "Add a task", method="POST", path="/tasks", args={
                  "content": text("The task"), "description": text("Details"), "project_id": text("Project id"),
                  "due_string": text("Due in words: tomorrow 9am, every monday"),
                  "priority": number("1 (normal) ... 4 (urgent)", minimum=1, maximum=4), "labels": strings("Labels")},
                  required=("content",), body=("content", "description", "project_id", "due_string", "priority",
                                               "labels"), write=True),
        Operation("task_close", "Mark a task done", method="POST", path="/tasks/{task_id}/close",
                  args={"task_id": text("The task id")}, required=("task_id",), write=True),
    ))

ASANA = ConnectorSpec(
    name="asana", label="Asana", group=WORK, summary="the owner's Asana workspaces, projects and tasks",
    docs="https://developers.asana.com/reference/rest-api-reference", base_url="https://app.asana.com/api/1.0",
    secret_hint="a personal access token (My settings > Apps > Developer apps)",
    operations=(
        Operation("workspaces", "The workspaces", path="/workspaces", result="data"),
        Operation("projects", "A workspace's projects", path="/projects", args={"workspace": text("Workspace gid"),
                  "limit": LIMIT}, required=("workspace",), query=("workspace", "limit"), result="data"),
        Operation("tasks", "A project's tasks, or the owner's tasks in a workspace", path="/tasks", args={
                  "project": text("Project gid"), "workspace": text("Workspace gid (with assignee=me)"),
                  "assignee": text("me for the owner's tasks"), "completed_since": text("now = only open tasks"),
                  "limit": LIMIT}, query=("project", "workspace", "assignee", "completed_since", "limit"),
                  fixed_query={"opt_fields": "name,completed,due_on,assignee.name,permalink_url"}, result="data"),
        Operation("task", "One task with its notes", path="/tasks/{task_gid}", args={"task_gid": text("Task gid")},
                  required=("task_gid",), result="data"),
        Operation("stories", "A task's comments and history", path="/tasks/{task_gid}/stories",
                  args={"task_gid": text("Task gid")}, required=("task_gid",), result="data"),
        Operation("task_create", "Add a task", method="POST", path="/tasks", args={
                  "name": text("The task"), "notes": text("Details"), "workspace": text("Workspace gid"),
                  "projects": strings("Project gids"), "due_on": text("YYYY-MM-DD"), "assignee": text("me or a gid")},
                  required=("name",), body_arg="payload",
                  prepare=asana_data(("name", "notes", "workspace", "projects", "due_on", "assignee")),
                  result="data", write=True),
        Operation("task_complete", "Mark a task done", method="PUT", path="/tasks/{task_gid}",
                  args={"task_gid": text("Task gid")}, required=("task_gid",), body_arg="payload",
                  prepare=lambda a: {**a, "payload": {"data": {"completed": True}}}, result="data", write=True),
    ))

TRELLO = ConnectorSpec(
    name="trello", label="Trello", group=WORK, summary="the owner's Trello boards, lists and cards",
    docs="https://developer.atlassian.com/cloud/trello/rest/", base_url="https://api.trello.com/1",
    auth=Auth(kind="query", query={"key": "account", "token": "secret"}),
    secret_hint="the token authorised for the API key", account_hint="the API key (https://trello.com/power-ups/admin)",
    operations=(
        Operation("boards", "The owner's boards", path="/members/me/boards",
                  fixed_query={"fields": "name,url,closed", "filter": "open"}),
        Operation("lists", "A board's lists", path="/boards/{board_id}/lists", args={"board_id": text("Board id")},
                  required=("board_id",), fixed_query={"fields": "name,closed,pos"}),
        Operation("cards", "A board's or a list's cards", path="/{kind}/{container_id}/cards", args={
                  "kind": text("boards or lists", enum=["boards", "lists"]), "container_id": text("Board or list id")},
                  required=("kind", "container_id"), fixed_query={"fields": "name,desc,due,idList,url,labels"}),
        Operation("card", "One card", path="/cards/{card_id}", args={"card_id": text("Card id")},
                  required=("card_id",)),
        Operation("search", "Find cards", path="/search", args={"query": text("Words to find"), "limit": LIMIT},
                  required=("query",), query=("query", "limit=cards_limit"), fixed_query={"modelTypes": "cards"}),
        Operation("card_create", "Add a card to a list", method="POST", path="/cards", args={
                  "list_id": text("List id"), "name": text("Title"), "desc": text("Description"),
                  "due": text("Due date, ISO 8601")}, required=("list_id", "name"),
                  query=("list_id=idList", "name", "desc", "due"), write=True),
        Operation("comment", "Comment on a card", method="POST", path="/cards/{card_id}/actions/comments", args={
                  "card_id": text("Card id"), "text": text("The comment")}, required=("card_id", "text"),
                  query=("text",), write=True),
    ))

CLICKUP = ConnectorSpec(
    name="clickup", label="ClickUp", group=WORK, summary="the owner's ClickUp spaces, lists and tasks",
    docs="https://developer.clickup.com/reference/", base_url="https://api.clickup.com/api/v2",
    auth=Auth(prefix=""), secret_hint="a personal API token (pk_..., Settings > Apps)",
    operations=(
        Operation("workspaces", "The workspaces (teams)", path="/team"),
        Operation("spaces", "A workspace's spaces", path="/team/{team_id}/space", args={"team_id": text("Team id")},
                  required=("team_id",)),
        Operation("folders", "A space's folders and their lists", path="/space/{space_id}/folder",
                  args={"space_id": text("Space id")}, required=("space_id",)),
        Operation("lists", "A space's lists outside folders", path="/space/{space_id}/list",
                  args={"space_id": text("Space id")}, required=("space_id",)),
        Operation("tasks", "A list's tasks", path="/list/{list_id}/task", args={"list_id": text("List id"),
                  "include_closed": flag("Also the closed ones", default=False), "page": number("Page from 0",
                  minimum=0)}, required=("list_id",), query=("include_closed", "page")),
        Operation("task", "One task", path="/task/{task_id}", args={"task_id": text("Task id")},
                  required=("task_id",)),
        Operation("task_create", "Add a task to a list", method="POST", path="/list/{list_id}/task", args={
                  "list_id": text("List id"), "name": text("The task"), "description": text("Details"),
                  "priority": number("1 urgent ... 4 low", minimum=1, maximum=4),
                  "due_date": number("Due, Unix time in milliseconds")}, required=("list_id", "name"),
                  body=("name", "description", "priority", "due_date"), write=True),
        Operation("task_status", "Change a task's status", method="PUT", path="/task/{task_id}", args={
                  "task_id": text("Task id"), "status": text("The status name")}, required=("task_id", "status"),
                  body=("status",), write=True),
    ))

AIRTABLE = ConnectorSpec(
    name="airtable", label="Airtable", group=WORK, summary="the owner's Airtable bases, tables and records",
    docs="https://airtable.com/developers/web/api/introduction", base_url="https://api.airtable.com/v0",
    secret_hint="a personal access token with data.records:read and schema.bases:read (+ data.records:write)",
    operations=(
        Operation("bases", "The bases the token can read", path="/meta/bases", args={"offset": text("Next page")},
                  query=("offset",)),
        Operation("tables", "A base's tables and fields", path="/meta/bases/{base_id}/tables",
                  args={"base_id": text("Base id (app...)")}, required=("base_id",)),
        Operation("records", "A table's records (a formula filters them)", path="/{base_id}/{table}", args={
                  "base_id": text("Base id"), "table": text("Table name or id"),
                  "formula": text("filterByFormula, e.g. {Status} = 'Open'"), "view": text("A view's name"),
                  "limit": LIMIT, "offset": text("The offset of the previous answer")},
                  required=("base_id", "table"),
                  query=("formula=filterByFormula", "view", "limit=pageSize", "offset")),
        Operation("record", "One record", path="/{base_id}/{table}/{record_id}", args={"base_id": text("Base id"),
                  "table": text("Table name or id"), "record_id": text("Record id (rec...)")},
                  required=("base_id", "table", "record_id")),
        Operation("record_create", "Add a record", method="POST", path="/{base_id}/{table}", args={
                  "base_id": text("Base id"), "table": text("Table name or id"),
                  "fields": obj("Field name -> value"), "typecast": flag("Convert text values", default=False)},
                  required=("base_id", "table", "fields"), body_arg="payload", prepare=airtable_records, write=True),
        Operation("record_update", "Change some fields of a record", method="PATCH", path="/{base_id}/{table}",
                  args={"base_id": text("Base id"), "table": text("Table name or id"), "record_id": text("Record id"),
                        "fields": obj("Field name -> new value"), "typecast": flag("Convert text", default=False)},
                  required=("base_id", "table", "record_id", "fields"), body_arg="payload",
                  prepare=airtable_records, write=True),
    ))

BASEROW = ConnectorSpec(
    name="baserow", label="Baserow", group=WORK,
    summary="the owner's Baserow tables (baserow.io or a self-hosted server)",
    docs="https://api.baserow.io/api/redoc/ (the REST API of each database: Settings > Database tokens)",
    default_url="https://api.baserow.io", auth=Auth(prefix="Token "),
    secret_hint="a database token", notes="url: https://api.baserow.io for the cloud, else the server's address",
    operations=(
        Operation("fields", "A table's fields", path="/api/database/fields/table/{table_id}/",
                  args={"table_id": number("Table id")}, required=("table_id",)),
        Operation("rows", "A table's rows (with a search)", path="/api/database/rows/table/{table_id}/", args={
                  "table_id": number("Table id"), "search": text("Words to find"), "limit": LIMIT,
                  "page": number("Page from 1", minimum=1)}, required=("table_id",),
                  query=("search", "limit=size", "page"), fixed_query={"user_field_names": "true"}),
        Operation("row", "One row", path="/api/database/rows/table/{table_id}/{row_id}/", args={
                  "table_id": number("Table id"), "row_id": number("Row id")}, required=("table_id", "row_id"),
                  fixed_query={"user_field_names": "true"}),
        Operation("row_create", "Add a row", method="POST", path="/api/database/rows/table/{table_id}/", args={
                  "table_id": number("Table id"), "fields": obj("Field name -> value")},
                  required=("table_id", "fields"), body_arg="fields", fixed_query={"user_field_names": "true"},
                  write=True),
        Operation("row_update", "Change some fields of a row", method="PATCH",
                  path="/api/database/rows/table/{table_id}/{row_id}/", args={"table_id": number("Table id"),
                  "row_id": number("Row id"), "fields": obj("Field name -> new value")},
                  required=("table_id", "row_id", "fields"), body_arg="fields",
                  fixed_query={"user_field_names": "true"}, write=True),
    ))

WORK_SPECS = (TODOIST, ASANA, TRELLO, CLICKUP, AIRTABLE, BASEROW)
