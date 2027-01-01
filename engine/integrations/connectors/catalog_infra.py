"""
CN-3 dev / infra: Docker and Podman (their Engine API on the local socket, separate from CarlEgid's task sandbox),
Kubernetes, Proxmox VE, Grafana, Prometheus, Loki, Jenkins, SSH / SFTP (asyncssh: sftp.py) and NAS / SMB
(smbprotocol: smb.py). S3 and the AWS / Azure / GCP read-only APIs are catalog_cloud.py.

Every operation follows the official API reference (`docs`, read 2026-10-29): reads (lists, states, logs, metrics),
and with `writes: true` the few actions an owner asks for (start / stop / restart a container or a VM, scale a
deployment, start a build), each confirmed in a dialog. The Docker socket is root-equivalent: CarlEgid only sends
the calls of this catalogue to it.
"""

from __future__ import annotations

import struct

from engine.integrations.connectors.spec import (
    INFRA, LIMIT, PLANNED, SMB, SSH, Auth, ConnectorSpec, Operation, flag, number, strings, text,
)

CONTAINER = text("Container id or name")
NAMESPACE = text("The namespace")
NODE = text("The Proxmox node's name")
TAIL = number("Last lines", minimum=1, maximum=2000, default=200)
ENTRIES = number("Entries at most", minimum=1, maximum=1000, default=200)
MAX_BYTES = number("Bytes at most (2 MB)", minimum=1, maximum=2_000_000, default=2_000_000)
CONTENT = text("The file's text (or base64 for binary content)")
BASE64 = text("The file's content as base64 (binary files), instead of content")
OVERWRITE = flag("Replace an existing file", default=False)


def _file_operations(runner: str, where: str) -> tuple[Operation, ...]:
    """List / stat / read, and the three writes (upload, mkdir, remove) of a remote file system."""
    path = text(f"Path {where}")
    return (
        Operation("list", "A folder's entries (name, type, size, modification time)",
                  args={"path": text(f"Folder {where}", default="."), "limit": ENTRIES},
                  runner=runner),
        Operation("stat", "One path's type, size and times", args={"path": path}, required=("path",), runner=runner),
        Operation("read", "A file's content (text, or base64 when binary; 2 MB at most)",
                  args={"path": path, "max_bytes": MAX_BYTES}, required=("path",), runner=runner),
        Operation("upload", "Write a file (never replaces one unless overwrite)", args={
                  "path": path, "content": CONTENT, "base64": BASE64, "overwrite": OVERWRITE},
                  required=("path",), runner=runner, write=True),
        Operation("mkdir", "Create a folder", args={"path": path}, required=("path",), runner=runner, write=True),
        Operation("remove", "Delete one file or one empty folder", args={"path": path}, required=("path",),
                  runner=runner, write=True),
    )


def docker_log_lines(raw: bytes) -> str:
    """Docker's log stream: frames of [stream, 0, 0, 0, size (big-endian)] + payload, or plain text with a TTY."""
    if len(raw) < 8 or raw[0] not in (0, 1, 2) or raw[1:4] != b"\x00\x00\x00":
        return raw.decode("utf-8", errors="replace")
    out, index = [], 0
    while index + 8 <= len(raw):
        size = struct.unpack(">I", raw[index + 4:index + 8])[0]
        out.append(raw[index + 8:index + 8 + size].decode("utf-8", errors="replace"))
        index += 8 + size
    return "".join(out)


def jenkins_job(arguments: dict) -> dict:
    """A job inside folders, "team/app", is /job/team/job/app on Jenkins."""
    parts = [part for part in str(arguments.get("job") or "").split("/") if part and part != ".."]
    return {**arguments, "job": "/job/".join(parts)}


def _engine_operations() -> tuple[Operation, ...]:
    """The Docker Engine API calls (Podman's compatible API answers the same)."""
    return (
        Operation("info", "The engine's version, containers and images count", path="/info"),
        Operation("containers", "The containers (the stopped ones too)", path="/containers/json",
                  fixed_query={"all": "true"}),
        Operation("container", "One container's configuration and state", path="/containers/{container}/json",
                  args={"container": CONTAINER}, required=("container",)),
        Operation("logs", "A container's last log lines", path="/containers/{container}/logs", args={
                  "container": CONTAINER, "tail": TAIL}, required=("container",), query=("tail",),
                  fixed_query={"stdout": "1", "stderr": "1", "timestamps": "1", "tail": "200"},
                  parse=docker_log_lines),
        Operation("stats", "A container's CPU, memory and network use now", path="/containers/{container}/stats",
                  args={"container": CONTAINER}, required=("container",), fixed_query={"stream": "false"}),
        Operation("images", "The images", path="/images/json"),
        Operation("container_action", "Start, stop or restart a container", method="POST",
                  path="/containers/{container}/{action}", args={"container": CONTAINER, "action": text(
                      "What to do", enum=["start", "stop", "restart"])}, required=("container", "action"),
                  write=True),
    )


DOCKER = ConnectorSpec(
    name="docker", label="Docker", group=INFRA,
    summary="containers and images of the Docker engine of this computer (not CarlEgid's own sandbox)",
    docs="https://docs.docker.com/reference/api/engine/", default_url="unix:///var/run/docker.sock",
    auth=Auth(kind="none"), program="docker",
    notes="url: unix:///var/run/docker.sock (or a tcp://... with TLS in a later step); the user needs access to "
          "the socket", operations=_engine_operations())

PODMAN = ConnectorSpec(
    name="podman", label="Podman", group=INFRA,
    summary="containers and images of the owner's Podman (its Docker-compatible API)",
    docs="https://docs.podman.io/en/latest/_static/api.html", default_url="unix:///run/user/1000/podman/podman.sock",
    auth=Auth(kind="none"), program="podman",
    notes="start the socket once: systemctl --user enable --now podman.socket", operations=_engine_operations())

KUBERNETES = ConnectorSpec(
    name="kubernetes", label="Kubernetes", group=INFRA, summary="namespaces, pods, deployments and logs of a cluster",
    docs="https://kubernetes.io/docs/reference/kubernetes-api/", default_url="https://127.0.0.1:6443",
    secret_hint="a service-account token bound to the `view` ClusterRole", account_hint="ca_file = the cluster CA",
    operations=(
        Operation("namespaces", "The namespaces", path="/api/v1/namespaces"),
        Operation("nodes", "The nodes and their state", path="/api/v1/nodes"),
        Operation("pods", "A namespace's pods", path="/api/v1/namespaces/{namespace}/pods", args={
                  "namespace": NAMESPACE, "selector": text("Label selector, e.g. app=web")},
                  required=("namespace",), query=("selector=labelSelector",)),
        Operation("pod_logs", "A pod's last log lines", path="/api/v1/namespaces/{namespace}/pods/{pod}/log", args={
                  "namespace": NAMESPACE, "pod": text("Pod name"), "container": text("Container (several in the "
                  "pod)"), "tail": TAIL}, required=("namespace", "pod"), query=("container", "tail=tailLines"),
                  text=True),
        Operation("deployments", "A namespace's deployments", path="/apis/apps/v1/namespaces/{namespace}/deployments",
                  args={"namespace": NAMESPACE}, required=("namespace",)),
        Operation("services", "A namespace's services", path="/api/v1/namespaces/{namespace}/services",
                  args={"namespace": NAMESPACE}, required=("namespace",)),
        Operation("events", "A namespace's recent events", path="/api/v1/namespaces/{namespace}/events",
                  args={"namespace": NAMESPACE, "limit": LIMIT}, required=("namespace",), query=("limit",)),
        Operation("scale", "Set a deployment's replicas", method="PATCH",
                  path="/apis/apps/v1/namespaces/{namespace}/deployments/{name}/scale", args={
                      "namespace": NAMESPACE, "name": text("Deployment"), "replicas": number("Replicas", minimum=0)},
                  required=("namespace", "name", "replicas"), body_arg="patch",
                  headers={"Content-Type": "application/merge-patch+json"},
                  prepare=lambda a: {**a, "patch": {"spec": {"replicas": a.get("replicas")}}}, write=True),
    ))

PROXMOX = ConnectorSpec(
    name="proxmox", label="Proxmox VE", group=INFRA, summary="nodes, virtual machines and containers of Proxmox VE",
    docs="https://pve.proxmox.com/pve-docs/api-viewer/", default_url="https://pve.local:8006",
    auth=Auth(prefix="PVEAPIToken="), secret_hint="USER@REALM!TOKENID=SECRET of an API token with PVEAuditor",
    notes="a self-signed certificate: ca_file (preferred) or verify_tls: false (said by the doctor)",
    operations=(
        Operation("version", "The Proxmox version", path="/api2/json/version", result="data"),
        Operation("nodes", "The nodes with CPU, memory and uptime", path="/api2/json/nodes", result="data"),
        Operation("resources", "Every VM, container and storage of the cluster", path="/api2/json/cluster/resources",
                  args={"type": text("vm, storage or node", enum=["vm", "storage", "node"])}, query=("type",),
                  result="data"),
        Operation("vm_status", "A virtual machine's state", path="/api2/json/nodes/{node}/qemu/{vmid}/status/current",
                  args={"node": NODE, "vmid": number("VM id")}, required=("node", "vmid"), result="data"),
        Operation("containers", "A node's LXC containers", path="/api2/json/nodes/{node}/lxc", args={"node": NODE},
                  required=("node",), result="data"),
        Operation("storage", "A node's storage and its use", path="/api2/json/nodes/{node}/storage",
                  args={"node": NODE}, required=("node",), result="data"),
        Operation("tasks", "A node's recent tasks (backups, migrations)", path="/api2/json/nodes/{node}/tasks",
                  args={"node": NODE, "limit": LIMIT}, required=("node",), query=("limit",), result="data"),
        Operation("vm_action", "Start, shut down or reboot a VM", method="POST",
                  path="/api2/json/nodes/{node}/qemu/{vmid}/status/{action}", args={"node": NODE,
                  "vmid": number("VM id"), "action": text("What to do", enum=["start", "shutdown", "reboot"])},
                  required=("node", "vmid", "action"), result="data", write=True),
    ))

GRAFANA = ConnectorSpec(
    name="grafana", label="Grafana", group=INFRA, summary="dashboards, data sources and alert rules of Grafana",
    docs="https://grafana.com/docs/grafana/latest/developers/http_api/", default_url="http://localhost:3000",
    secret_hint="a service account token with the Viewer role",
    operations=(
        Operation("health", "Grafana's health", path="/api/health"),
        Operation("search", "Find dashboards", path="/api/search", args={"query": text("Words in the title"),
                  "limit": LIMIT}, query=("query", "limit"), fixed_query={"type": "dash-db"}),
        Operation("dashboard", "One dashboard's panels and queries", path="/api/dashboards/uid/{uid}",
                  args={"uid": text("Dashboard uid")}, required=("uid",)),
        Operation("datasources", "The data sources", path="/api/datasources"),
        Operation("alert_rules", "The alert rules", path="/api/v1/provisioning/alert-rules"),
    ))

PROMETHEUS = ConnectorSpec(
    name="prometheus", label="Prometheus", group=INFRA, summary="metrics, targets and alerts of Prometheus",
    docs="https://prometheus.io/docs/prometheus/latest/querying/api/", default_url="http://localhost:9090",
    auth=Auth(optional=True), secret_hint="a bearer token when the server asks for one",
    operations=(
        Operation("query", "A PromQL query at one moment", path="/api/v1/query", args={"query": text("PromQL"),
                  "time": text("RFC 3339 or Unix time (now when empty)")}, required=("query",),
                  query=("query", "time"), result="data"),
        Operation("query_range", "A PromQL query over a time range", path="/api/v1/query_range", args={
                  "query": text("PromQL"), "start": text("From"), "end": text("Until"),
                  "step": text("Resolution, e.g. 60s")}, required=("query", "start", "end", "step"),
                  query=("query", "start", "end", "step"), result="data"),
        Operation("targets", "The scrape targets and their health", path="/api/v1/targets",
                  fixed_query={"state": "active"}, result="data"),
        Operation("alerts", "The firing and pending alerts", path="/api/v1/alerts", result="data"),
        Operation("label_values", "The values of a label", path="/api/v1/label/{label}/values",
                  args={"label": text("Label name, e.g. job")}, required=("label",), result="data"),
    ))

LOKI = ConnectorSpec(
    name="loki", label="Loki", group=INFRA, summary="the logs stored in Grafana Loki",
    docs="https://grafana.com/docs/loki/latest/reference/loki-http-api/", default_url="http://localhost:3100",
    auth=Auth(optional=True), secret_hint="a bearer token when the server asks for one",
    operations=(
        Operation("query_range", "Log lines of a LogQL query over a time range", path="/loki/api/v1/query_range",
                  args={"query": text("LogQL, e.g. {job=\"nginx\"} |= \"error\""), "start": text("From (RFC 3339 "
                  "or Unix ns)"), "end": text("Until"), "limit": LIMIT}, required=("query",),
                  query=("query", "start", "end", "limit"), fixed_query={"direction": "backward"}, result="data"),
        Operation("labels", "The label names", path="/loki/api/v1/labels", result="data"),
        Operation("label_values", "The values of a label", path="/loki/api/v1/label/{label}/values",
                  args={"label": text("Label name")}, required=("label",), result="data"),
    ))

JENKINS = ConnectorSpec(
    name="jenkins", label="Jenkins", group=INFRA, summary="jobs, builds and console logs of Jenkins",
    docs="https://www.jenkins.io/doc/book/using/remote-access-api/", default_url="http://localhost:8080",
    auth=Auth(kind="basic"), secret_hint="an API token of the user", account_hint="the user name",
    operations=(
        Operation("jobs", "The jobs and their last state", path="/api/json",
                  fixed_query={"tree": "jobs[name,color,url,lastBuild[number,result,timestamp]]"}),
        Operation("job", "One job (folders as team/app)", path="/job/{job}/api/json", args={"job": text("Job name")},
                  required=("job",), raw_path=("job",), prepare=jenkins_job),
        Operation("build", "One build's result (number or lastBuild)", path="/job/{job}/{build}/api/json", args={
                  "job": text("Job name"), "build": text("Build number or lastBuild / lastFailedBuild")},
                  required=("job", "build"), raw_path=("job",), prepare=jenkins_job),
        Operation("console", "A build's console log", path="/job/{job}/{build}/consoleText", args={
                  "job": text("Job name"), "build": text("Build number or lastBuild")}, required=("job", "build"),
                  raw_path=("job",), prepare=jenkins_job, text=True),
        Operation("build_start", "Start a build", method="POST", path="/job/{job}/build",
                  args={"job": text("Job name")}, required=("job",), raw_path=("job",), prepare=jenkins_job,
                  write=True),
    ))


SSH_SPEC = ConnectorSpec(
    name="ssh", label="SSH / SFTP", group=INFRA,
    summary="files of the owner's server over SFTP, and the commands the owner allowed",
    docs="https://asyncssh.readthedocs.io/en/latest/api.html", default_url="ssh://server.lan:22",
    auth=Auth(kind="basic"), dependency="asyncssh", dependency_mb=3.0,
    secret_hint="the password, or an unencrypted private key (OpenSSH / PEM text) dedicated to CarlEgid; "
                "none with options.agent: true (a key with a passphrase, unlocked by ssh-add)",
    account_hint="the SSH user; options.known_hosts (default ~/.ssh/known_hosts), options.commands (the allowed "
                 "command names)",
    notes="The host key is always checked against known_hosts (an unknown host is refused with its fingerprint); "
          "~/.ssh/config, the SSH agent and the default keys are never used; commands only from options.commands, "
          "arguments quoted.",
    operations=(*_file_operations(SSH, "on the server (relative to the user's home, or absolute)"),
                Operation("run", "Run one allowed command (options.commands) with its arguments",
                          args={"command": text("The command's name, exactly as in the allow-list"),
                                "args": strings("Its arguments (each passed as one word, never through a shell)")},
                          required=("command",), runner=SSH)))

SMB_SPEC = ConnectorSpec(
    name="smb", label="NAS / SMB", group=INFRA, summary="files of a NAS or Windows share (SMB 2 / 3)",
    docs="https://github.com/jborean93/smbprotocol (smbclient)", default_url="smb://nas.lan",
    auth=Auth(kind="basic"), dependency="smbclient", dependency_mb=1.5,
    secret_hint="the password of the NAS user", account_hint="the NAS user (DOMAIN\\user in a domain); "
                                                             "options.share = the share",
    notes="Paths stay inside options.share (no '..', no ':' streams); options.encrypt: true asks for SMB 3 "
          "encryption.",
    operations=_file_operations(SMB, "inside the share (\"\" = its root)"))


def _planned(name: str, label: str, summary: str, docs: str, notes: str, dependency: str = "",
             mb: float = 0.0) -> ConnectorSpec:
    return ConnectorSpec(name=name, label=label, group=INFRA, summary=summary, docs=docs, status=PLANNED,
                         dependency=dependency, dependency_mb=mb, notes=notes)


PLANNED_INFRA = (
    # nothing planned left: SSH / SMB are native (sftp.py, smb.py), S3 and the clouds are catalog_cloud.py
)

INFRA_SPECS = (DOCKER, PODMAN, KUBERNETES, PROXMOX, GRAFANA, PROMETHEUS, LOKI, JENKINS, SSH_SPEC, SMB_SPEC,
               *PLANNED_INFRA)
