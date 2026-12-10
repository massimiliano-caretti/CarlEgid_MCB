"""
PC-3.1 in the interface (node with the small fake DOM of test_review_interface.py):

  - the tool card's badge (components/sandbox_badge.js): which sandbox ran the tool's commands, the most important
    fact first ("Session container · <image>", "Bubblewrap"), the network when on, why not the container in its
    label; icons hidden from screen readers; drawn once per result (replaced, never doubled); none without a card;
  - the sandbox card is not drawn as a separate attachment (turn_views.js) and loads only when one comes
    (chat_events.js, chat_view.js: a dynamic import);
  - Settings > Programming's "Session container" section: the state in words first, the runtime, each project's
    image present or missing with the command to get it, the containers running; after the cloud step section;
  - the live metrics' line of the session containers: hidden while off, then the count and one row per container;
  - every new or changed script parses.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

CHANGED_JS = ["components/sandbox_badge.js", "components/session_container_settings.js",
              "components/metrics_containers.js", "components/metrics_sections.js", "components/turn_views.js",
              "components/chat_view.js", "chat_events.js", "components/settings_panel.js",
              "components/verification_card.js"]

IMPORTS = """
const { showSandboxBadge, sandboxText } = await import("__JS__/components/sandbox_badge.js");
const { renderSessionContainerSettings, renderProgrammingSections } =
  await import("__JS__/components/session_container_settings.js");
const { containersLine } = await import("__JS__/components/metrics_containers.js");
const IMAGE = "docker.io/library/python:3.12-slim";
const session = { kind: "container", session: true, runtime: "podman", image: IMAGE, container: "carlegid-a-b",
  network: "off" };
const fallback = { kind: "bubblewrap", network: "on", session_reason: "image_missing", session_image: IMAGE };
function step() {
  const summary = document.createElement("summary");
  const state = document.createElement("span");
  summary.append(document.createElement("span"), state);
  const details = document.createElement("details");
  details.append(summary);
  return { details, state, summary };
}
"""


def node(script: str) -> dict:
    return run_node(IMPORTS + script)


def test_javascript_syntax():
    for name in CHANGED_JS:
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr)


def test_the_sandbox_card_is_drawn_on_the_tool_card_not_as_an_attachment():
    views = (JS / "components" / "turn_views.js").read_text(encoding="utf-8")
    assert 'file.kind === "artifact" || file.kind === "sandbox") return;' in views
    for name in ("chat_events.js", "components/chat_view.js"):
        text = (JS / name).read_text(encoding="utf-8")
        assert 'file?.kind === "sandbox"' in text and "sandbox_badge.js\").then((m) => m.showSandboxBadge(" in text
        assert "import { showSandboxBadge }" not in text            # loaded only when a card comes
    settings = (JS / "components" / "settings_panel.js").read_text(encoding="utf-8")
    assert "renderProgrammingSections as ownerSections" in settings and "ownerSections(body, this.client)" in settings


@needs_node
def test_the_badge_says_which_sandbox_ran_first():
    out = node("""
    const one = step();
    const turn = { toolSteps: new Map([["c1", one]]) };
    showSandboxBadge(turn, { call_id: "c1", attachments: [{ kind: "sandbox", runs: [session] }] });
    showSandboxBadge(turn, { call_id: "c1", attachments: [{ kind: "sandbox", runs: [session, fallback] }] });
    const groups = one.summary.children.filter((n) => n._cls.has("sandbox-badges"));
    const badges = groups[0].children;
    const other = step();
    showSandboxBadge({ toolSteps: new Map([["c2", other]]) }, { call_id: "c2", attachments: [] });
    console.log(JSON.stringify({
      groups: groups.length, order: one.summary.children.map((n) => n.className),
      texts: badges.map((n) => n.children[1].textContent), classes: badges.map((n) => n.className),
      icon: badges[0].children[0].getAttribute("aria-hidden"), role: badges[0].getAttribute("role"),
      label: badges[1].getAttribute("aria-label"), network: badges[1].children[2].textContent,
      none: other.summary.children.length,
      text: sandboxText({ kind: "host", network: "on" }),
    }));
    """)
    assert out["groups"] == 1 and out["order"] == ["", "sandbox-badges", ""]          # before the state, once
    assert out["texts"] == ["Session container · docker.io/library/python:3.12-slim", "Bubblewrap"]
    assert out["classes"] == ["sandbox-badge kind-session", "sandbox-badge kind-bubblewrap"]
    assert out["icon"] == "true" and out["role"] == "note"
    assert out["label"] == ("Sandbox: Bubblewrap · network on · not the session container: the image "
                            "docker.io/library/python:3.12-slim is not on this computer: CarlEgid never downloads it")
    assert out["network"] == "· network on" and out["none"] == 2
    assert out["text"]["text"] == "Not isolated" and out["text"]["kind"] == "host"


@needs_node
def test_settings_say_the_state_first_then_each_projects_image():
    out = node("""
    const state = (fields) => ({ on: true, idle_s: 900, setup_timeout_s: 600,
      runtime: { name: "podman", path: "/usr/bin/podman", rootless: true }, default_image: IMAGE,
      projects: [
        { name: "app", path: "/p/app", image: IMAGE, source: "default", file: "", present: true, size_mb: 43, get: "",
          refused: [], error: "", build: "" },
        { name: "web", path: "/p/web", image: "ghcr.io/acme/node:22", source: "sandbox.yaml",
          file: ".carlegid/sandbox.yaml", present: false, size_mb: null, get: "podman pull ghcr.io/acme/node:22",
          refused: ["/home/u/notes: inside your home folder"], error: "", build: "" },
        { name: "broken", path: "/p/broken", image: IMAGE, source: "default", file: "", present: false,
          size_mb: 43, get: "", refused: [], error: "sandbox.yaml: unknown key network", build: "" }],
      running: [{ name: "carlegid-a-b", runtime: "podman", image: IMAGE, project: "app", network: false, busy: true,
        runs: 4, uptime_s: 600, idle_s: 0 }], ...fields });
    const shown = async (fields, render = renderSessionContainerSettings) => {
      const body = document.createElement("div");
      const asked = [];
      render(body, { request: async (path) => { asked.push(path);
        if (path === "/api/system/session-container") return state(fields);
        return { usable: false, problem: "off", today: {}, recent: [] }; } });
      await tick(); await tick();
      return { body, asked };
    };
    const { body } = await shown({});
    const view = body.children[2].children[0];
    const head = view.children[0];
    const lists = view.children.filter((n) => n._cls.has("session-projects"));
    const projects = lists[0].children;
    const off = (await shown({ on: false })).body.children[2].children[0].children[0].textContent;
    const none = (await shown({ runtime: { name: "" } })).body.children[2].children[0];
    const both = await shown({}, renderProgrammingSections);
    console.log(JSON.stringify({
      title: body.children[0].textContent, head: head.textContent, role: head.getAttribute("role"),
      iconHidden: head.children[0].getAttribute("aria-hidden"),
      rows: view.children.slice(1, 4).map((n) => n.textContent),
      listLabel: lists[0].getAttribute("aria-label"), project: projects.map((n) => n.textContent),
      classes: projects.map((n) => n.className), running: lists[1].children[0].textContent, off,
      noRuntime: [none.children[0].textContent, none.children[1].textContent],
      asked: both.asked, titles: both.body.children.filter((n) => n.tagName === "H4").map((n) => n.textContent),
    }));
    """)
    assert out["title"] == "Session container"
    assert out["head"] == ("⬇On, but some project images are not on this computer (2): "
                           "those sessions run in bubblewrap.")
    assert out["role"] == "status" and out["iconHidden"] == "true"
    assert out["rows"] == ["Container runtimePodman (rootless)",
                           "Stops after15 min without use, and when the chat is deleted or CarlEgid stops",
                           "Default image" + "docker.io/library/python:3.12-slim"]
    assert out["listLabel"] == "Images of the open projects"
    assert out["project"][0] == "✓app · docker.io/library/python:3.12-slim · the sandbox's default image " \
                                "(agent.sandbox_container_image) · on this computer"
    assert out["project"][1].startswith("⬇web · ghcr.io/acme/node:22 · from .carlegid/sandbox.yaml · not on this "
                                        "computer (size not known in advance)To get it once, run: podman pull "
                                        "ghcr.io/acme/node:22")
    assert out["project"][1].endswith("Not mounted: /home/u/notes: inside your home folder")
    assert out["project"][2] == "⚠broken · cannot be used: sandbox.yaml: unknown key network"
    assert out["classes"] == ["session-project state-present", "session-project state-missing",
                              "session-project state-error"]
    assert out["running"] == "▶app · docker.io/library/python:3.12-slim · running a command · network off · " \
                             "commands: 4 · up 10 min"
    assert out["off"] == "🛡Off: every command runs in bubblewrap."
    assert out["noRuntime"][0].endswith("neither Podman nor Docker is installed: commands run in bubblewrap.")
    assert out["noRuntime"][1] == "Container runtimenone found: install Podman (preferred, rootless) or Docker"
    # PC-3.3: the remote workspaces' sandbox follows (remote_isolation_settings.js)
    assert out["asked"] == ["/api/system/cloud-step", "/api/system/session-container", "/api/remote/hosts"]
    assert out["titles"] == ["Cloud step", "Session container", "Remote workspaces (SSH)"]


@needs_node
def test_the_metrics_line_is_hidden_while_off_then_lists_the_containers():
    out = node("""
    const line = containersLine();
    line.update(null);
    const hidden = line.node.hidden;
    line.update({ on: true, count: 0, busy: 0, containers: [] });
    const empty = [line.node.hidden, line.node.children[1].textContent];
    line.update({ on: true, count: 2, busy: 1, containers: [
      { name: "a", runtime: "podman", image: IMAGE, project: "app", network: false, busy: true, runs: 3, idle_s: 0 },
      { name: "b", runtime: "podman", image: IMAGE, project: "app", network: true, busy: false, runs: 1,
        idle_s: 75 }] });
    console.log(JSON.stringify({ hidden, empty, title: line.node.children[0].textContent,
      summary: line.node.children[1].textContent, role: line.node.children[1].getAttribute("role"),
      rows: line.node.children[2].children.map((n) => n.textContent),
      icon: line.node.children[2].children[0].children[0].getAttribute("aria-hidden") }));
    """)
    assert out["hidden"] is True and out["empty"][0] is False
    assert out["empty"][1] == "None running now: a coding session starts its container at its first command."
    assert out["title"] == "Session containers" and out["role"] == "status"
    assert out["summary"] == "Running: 2 · running a command now: 1"
    assert out["rows"] == ["▶app · docker.io/library/python:3.12-slim · podman · running a command · "
                           "network off · "
                           "commands: 3",
                           "📦app · docker.io/library/python:3.12-slim · podman · idle for 1 min 15 s · "
                           "network on · "
                           "commands: 1"]
    assert out["icon"] == "true"
