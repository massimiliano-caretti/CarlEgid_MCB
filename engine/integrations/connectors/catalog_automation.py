"""
CN-6 design / automation: Figma, n8n, Node-RED, MQTT.

Endpoints from the services' documentation (read 2026-10-29):

  figma    developers.figma.com/docs/rest-api: https://api.figma.com/v1 with header X-Figma-Token (personal access
           token, scopes file_content:read, file_comments:read; comments:write only for post_comment): /me,
           /files/{key}?depth=, /files/{key}/nodes?ids=, /files/{key}/comments, /images/{key}?ids=&format=,
           /teams/{id}/projects, /projects/{id}/files
  n8n      docs.n8n.io/api/: the owner's instance, {url}/api/v1 with header X-N8N-API-KEY: /workflows, /workflows/{id},
           /executions, /executions/{id}; activate / deactivate are writes
  node_red nodered.org/docs/api/admin/: the owner's editor address (often http://127.0.0.1:1880), header
           Node-RED-API-Version: v2, a Bearer token only when adminAuth is on: GET /flows, /flow/{id}, /nodes,
           /settings, /diagnostics; POST /inject/{id} (an inject node's button) is the one write
  mqtt     a broker protocol, not REST (mqtt.py, paho-mqtt 2.x, approved by the owner 2026-10-29): subscribe for a
           bounded time / message count, publish the one write
Not here: the Blender and FreeCAD bridges (headless Blender is already create_3d_model's and the graphics agent's, FreeCAD the mechanics
agent's; a live bridge into a running GUI would execute code there: an owner decision).
"""

from __future__ import annotations

from typing import Any

from engine.integrations.connectors.spec import (
    AUTOMATION, LIMIT, MQTT, Auth, ConnectorSpec, Operation, choice, flag, ident, keep, number, strings, text,
)

FILE_KEY = ident("File key (from the file's URL)")
NODE_IDS = text("Node ids, comma-separated")


def _figma_file(answer: Any) -> Any:
    if not isinstance(answer, dict):
        return answer
    document = answer.get("document") or {}

    def outline(node: dict, depth: int) -> dict:
        item = {"id": node.get("id"), "name": node.get("name"), "type": node.get("type")}
        if depth > 0 and node.get("children"):
            item["children"] = [outline(child, depth - 1) for child in node["children"][:200]]
        return item

    return {**keep(("name", "lastModified", "version", "editorType", "role"))(answer),
            "pages": [outline(page, 1) for page in document.get("children") or []]}


def _figma_comments(answer: Any) -> Any:
    if not isinstance(answer, dict):
        return answer
    return [keep(("id", "message", "created_at", "resolved_at"))(c) | {"user": (c.get("user") or {}).get("handle")}
            for c in answer.get("comments") or []]


FIGMA = ConnectorSpec(
    name="figma", label="Figma", group=AUTOMATION,
    summary="design files: pages and frames, nodes, comments, rendered images",
    docs="https://developers.figma.com/docs/rest-api/", base_url="https://api.figma.com/v1",
    auth=Auth(kind="header", header="X-Figma-Token"),
    secret_hint="a personal access token (file_content:read, file_comments:read; comments:write for post_comment)",
    keywords=r"\bfigma\b",
    operations=(
        Operation("me", "The signed-in user", path="/me", shape=keep(("id", "handle", "email"))),
        Operation("file", "A file's pages and top frames", path="/files/{file_key}", args={"file_key": FILE_KEY},
                  required=("file_key",), fixed_query={"depth": 2}, shape=_figma_file),
        Operation("nodes", "Some nodes of a file in full", path="/files/{file_key}/nodes",
                  args={"file_key": FILE_KEY, "ids": NODE_IDS}, required=("file_key", "ids"), query=("ids",),
                  fixed_query={"depth": 2}),
        Operation("comments", "Comments of a file", path="/files/{file_key}/comments", args={"file_key": FILE_KEY},
                  required=("file_key",), shape=_figma_comments),
        Operation("images", "Render nodes: temporary image URLs", path="/images/{file_key}", args={
                  "file_key": FILE_KEY, "ids": NODE_IDS, "format": choice("Image format", ("png", "jpg", "svg", "pdf")),
                  "scale": {**number("Scale", minimum=0.01, maximum=4), "type": "number"}},
                  required=("file_key", "ids"), query=("ids", "format", "scale")),
        Operation("team_projects", "Projects of a team", path="/teams/{team_id}/projects",
                  args={"team_id": ident("Team id (from the team's URL)")}, required=("team_id",)),
        Operation("project_files", "Files of a project", path="/projects/{project_id}/files",
                  args={"project_id": ident("Project id")}, required=("project_id",)),
        Operation("post_comment", "Add a comment to a file", method="POST", path="/files/{file_key}/comments",
                  args={"file_key": FILE_KEY, "message": text("Comment")}, required=("file_key", "message"),
                  body=("message",), write=True),
    ))

N8N_WORKFLOW = keep(("id", "name", "active", "createdAt", "updatedAt", "tags"))
N8N_EXECUTION = keep(("id", "workflowId", "status", "mode", "startedAt", "stoppedAt", "finished"))
WORKFLOW_ID = ident("Workflow id")


def _data(inner):
    """n8n lists come as {"data": [...], "nextCursor": ...}."""
    return lambda answer: [inner(item) for item in (answer.get("data") or [])] if isinstance(answer, dict) else answer


def _n8n_workflow(answer: Any) -> Any:
    if not isinstance(answer, dict):
        return answer
    return {**N8N_WORKFLOW(answer), "nodes": [keep(("name", "type", "disabled"))(n) for n in answer.get("nodes") or []]}


N8N = ConnectorSpec(
    name="n8n", label="n8n", group=AUTOMATION, summary="workflows and their executions on the owner's n8n",
    docs="https://docs.n8n.io/api/", default_url="http://127.0.0.1:5678",
    auth=Auth(kind="header", header="X-N8N-API-KEY"), secret_hint="an API key (Settings > n8n API)",
    keywords=r"\bn8n\b",
    operations=(
        Operation("workflows", "Workflows", path="/api/v1/workflows", args={
                  "active": flag("Only active (true) or inactive (false) ones"), "name": text("Name"), "limit": LIMIT},
                  query=("active", "name", "limit"), shape=_data(N8N_WORKFLOW)),
        Operation("workflow", "One workflow: its nodes and connections", path="/api/v1/workflows/{workflow_id}",
                  args={"workflow_id": WORKFLOW_ID}, required=("workflow_id",), shape=_n8n_workflow),
        Operation("executions", "Recent executions", path="/api/v1/executions", args={
                  "workflow_id": WORKFLOW_ID, "limit": LIMIT,
                  "status": choice("Status", ("error", "success", "waiting", "canceled"))},
                  query=("workflow_id=workflowId", "status", "limit"), shape=_data(N8N_EXECUTION)),
        Operation("execution", "One execution", path="/api/v1/executions/{execution_id}",
                  args={"execution_id": ident("Execution id")}, required=("execution_id",), shape=N8N_EXECUTION),
        Operation("activate", "Activate a workflow", method="POST", path="/api/v1/workflows/{workflow_id}/activate",
                  args={"workflow_id": WORKFLOW_ID}, required=("workflow_id",), write=True, shape=N8N_WORKFLOW),
        Operation("deactivate", "Deactivate a workflow", method="POST",
                  path="/api/v1/workflows/{workflow_id}/deactivate", args={"workflow_id": WORKFLOW_ID},
                  required=("workflow_id",), write=True, shape=N8N_WORKFLOW),
    ))


def _node_red_flows(answer: Any) -> Any:
    flows = answer.get("flows") if isinstance(answer, dict) else answer
    if not isinstance(flows, list):
        return answer
    tabs = {item.get("id"): {"id": item.get("id"), "label": item.get("label"), "disabled": item.get("disabled", False),
                             "nodes": 0} for item in flows if isinstance(item, dict) and item.get("type") == "tab"}
    for item in flows:
        if isinstance(item, dict) and item.get("z") in tabs:
            tabs[item["z"]]["nodes"] += 1
    return {"rev": answer.get("rev") if isinstance(answer, dict) else None, "tabs": list(tabs.values()),
            "nodes": len(flows)}


NODE_RED = ConnectorSpec(
    name="node_red", label="Node-RED", group=AUTOMATION,
    summary="flows, installed nodes and settings of the owner's Node-RED", docs="https://nodered.org/docs/api/admin/",
    default_url="http://127.0.0.1:1880", auth=Auth(optional=True), headers={"Node-RED-API-Version": "v2"},
    secret_hint="the admin token, only when adminAuth is on", keywords=r"node[\s-]?red",
    operations=(
        Operation("flows", "The flow tabs and how many nodes each has", path="/flows", shape=_node_red_flows),
        Operation("flow", "One flow tab with its nodes", path="/flow/{flow_id}", args={"flow_id": ident("Tab id")},
                  required=("flow_id",)),
        Operation("nodes", "Installed node modules", path="/nodes",
                  shape=lambda a: keep(("id", "module", "version", "enabled"))(a) if isinstance(a, list) else a),
        Operation("settings", "Runtime settings", path="/settings"),
        Operation("diagnostics", "Runtime diagnostics (versions, OS, memory)", path="/diagnostics"),
        Operation("inject", "Press an inject node's button", method="POST", path="/inject/{node_id}",
                  args={"node_id": ident("Inject node id")}, required=("node_id",), write=True),
    ))

MQTT_SPEC = ConnectorSpec(
    name="mqtt", label="MQTT", group=AUTOMATION,
    summary="messages of the owner's MQTT broker (sensors, home automation): listen to topics, publish",
    docs="https://eclipse.dev/paho/files/paho.mqtt.python/html/client.html", default_url="mqtt://broker.lan:1883",
    auth=Auth(kind="basic", optional=True), dependency="paho", dependency_mb=0.2,
    secret_hint="the broker password (none for an anonymous broker)",
    account_hint="the broker user; mqtts:// or options.tls: true = TLS (ca_file = the broker's CA)",
    keywords=r"\bmqtt|mosquitto|zigbee2mqtt|\bbroker\b",
    notes="subscribe listens for at most 60 s / 500 messages and disconnects; payloads cut at 4 KB by default "
          "(base64 when binary); publish (retain off unless asked) is the one write.",
    operations=(
        Operation("subscribe", "Listen to topic filters (+ and # allowed) for some seconds; retained messages "
                  "arrive at once", args={
                      "topics": strings("Topic filters, e.g. home/+/temperature or zigbee2mqtt/#"),
                      "seconds": number("How long to listen", minimum=1, maximum=60, default=5),
                      "max_messages": number("Messages at most", minimum=1, maximum=500, default=50),
                      "payload_bytes": number("Bytes kept of each payload", minimum=16, maximum=65536,
                                              default=4096),
                      "qos": number("QoS of the subscription", minimum=0, maximum=1, default=0)},
                  required=("topics",), runner=MQTT),
        Operation("publish", "Publish one message on one topic (no wildcard)", args={
                      "topic": text("The topic, e.g. home/livingroom/lamp/set"),
                      "payload": text("The message text (JSON as text)"),
                      "base64": text("The message as base64 (binary), instead of payload"),
                      "qos": number("QoS", minimum=0, maximum=1, default=0),
                      "retain": flag("The broker keeps it as the topic's last value", default=False)},
                  required=("topic",), runner=MQTT, write=True),
    ))

AUTOMATION_SPECS = (FIGMA, N8N, NODE_RED, MQTT_SPEC)
