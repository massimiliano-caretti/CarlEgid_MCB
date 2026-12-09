"""
PC-2.1 in the interface (node with the small fake DOM of test_review_interface.py):

  - the answer's badge (components/cloud_badge.js): the most important fact first ("This turn used the cloud" or
    "Cloud step skipped"), then the model, the cost (≈ when a count was estimated), why it escalated (after which
    local model), the tokens and calls, how it ended, today's spend as words and a meter; icons hidden from screen
    readers, the badge a labelled note; none for an idle step; put, replaced and removed at the top of the answer;
  - a call's card: the model, the call, the tokens, the cost, what was sent (new since the previous call);
  - Settings > Programming's cloud step section: the state in words first, then the spend, the price, the approval;
    the reason it would not run when it would not;
  - the project dialog's "never leaves this computer" switch;
  - every new script parses.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

CHANGED_JS = ["components/cloud_badge.js", "components/cloud_step_settings.js", "components/expert_card.js",
              "components/metrics_requests.js", "components/projects_bar.js", "components/verification_card.js"]

IMPORTS = """
const { cloudBadge, showCloudBadge, renderCloudCard, money } = await import("__JS__/components/cloud_badge.js");
const { renderCloudStepSettings, neverLeavesField } = await import("__JS__/components/cloud_step_settings.js");
const used = { state: "ended", model: "claude-x@anthropic", reason: "", outcome: "max_steps", where: "",
  why: { code: "verification", count: 2, after: "qwen3-coder:30b" }, calls: 5, steps: 4, input_tokens: 12300,
  output_tokens: 1200, cost: 0.0712, currency: "USD", estimated: false, budget: 2, spent_today: 0.42,
  local_model: "qwen3-coder:30b" };
const skipped = { state: "skipped", model: "claude-x@anthropic", outcome: "never_leaves", where: "Clinic", why: {},
  calls: 0, cost: 0, currency: "USD", budget: 2, spent_today: null };
"""


def node(script: str) -> dict:
    return run_node(IMPORTS + script)


def test_javascript_syntax():
    for name in CHANGED_JS:
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr)


@needs_node
def test_the_badge_says_the_most_important_fact_first():
    out = node("""
    const badge = cloudBadge(used);
    const head = badge.children[0];
    const meter = walk(badge).find((n) => n.getAttribute("role") === "meter");
    const local = cloudBadge(skipped);
    console.log(JSON.stringify({
      classes: badge.className, role: badge.getAttribute("role"), label: badge.getAttribute("aria-label"),
      head: head.children.map((n) => n.textContent), iconHidden: head.children[0].getAttribute("aria-hidden"),
      lines: badge.children.slice(1).map((n) => n.textContent),
      meter: [meter.getAttribute("aria-label"), meter.getAttribute("data-level"), meter.getAttribute("aria-valuenow")],
      local: [local.className, local.children[0].children.map((n) => n.textContent), local.children[1].textContent,
              local.children.length],
      estimated: cloudBadge({ ...used, estimated: true }).children[0].children[3].textContent,
      none: [cloudBadge(null), cloudBadge({ state: "idle" })],
      money: [money(0.0712, "USD"), money(1.5, "EUR"), money(0.000465, "USD")],
    }));
    """)
    assert out["classes"] == "cloud-badge state-used" and out["role"] == "note"
    assert out["label"] == "This turn used the cloud · claude-x@anthropic · 0.07 USD"
    assert out["head"] == ["☁", "This turn used the cloud", "claude-x@anthropic", "0.07 USD"]
    assert out["iconHidden"] == "true"
    assert out["lines"][0] == "Why: the verification failed 2 times · after the local model qwen3-coder:30b"
    assert "5 calls" in out["lines"][1] and "tokens in" in out["lines"][1] and "tokens out" in out["lines"][1]
    assert out["lines"][2] == "then back to qwen3-coder:30b after 4 steps"
    assert out["lines"][3].startswith("Today: 0.42 USD of 2.00 USD")
    assert out["meter"] == ["Today: 0.42 USD of 2.00 USD", "low", "0.42"]
    assert out["local"][0] == "cloud-badge state-skipped"
    assert out["local"][1] == ["🔒", "Cloud step skipped", "claude-x@anthropic"]
    assert out["local"][2] == "Why skipped: this chat never leaves this computer (set by Clinic)"
    assert out["local"][3] == 2                                         # no meter without today's spend
    assert out["estimated"] == "≈ 0.07 USD" and out["none"] == [None, None]
    assert out["money"] == ["0.07 USD", "1.50 EUR", "0.0005 USD"]       # four decimals under one cent


@needs_node
def test_the_badge_is_put_replaced_and_removed_at_the_top_of_the_answer():
    out = node("""
    const body = document.createElement("div");
    body.querySelector = (selector) => body.children.find((n) => n._cls.has("cloud-badge")) || null;
    body.append(document.createElement("p"));
    showCloudBadge(body, used);
    const first = body.children.map((n) => n.className);
    showCloudBadge(body, skipped);
    const second = body.children.map((n) => n.className);
    showCloudBadge(body, undefined);
    console.log(JSON.stringify({ first, second, third: body.children.map((n) => n.className) }));
    """)
    assert out["first"] == ["cloud-badge state-used", ""]
    assert out["second"] == ["cloud-badge state-skipped", ""] and out["third"] == [""]


@needs_node
def test_a_call_card_shows_what_was_sent_and_what_it_cost():
    out = node("""
    const card = renderCloudCard({ role: "cloud_step", model: "claude-x@anthropic", call: 2, input_tokens: 120,
      output_tokens: 7, cost: 0.000465, currency: "USD", estimated: false, endpoint: "claude-x, https://api.x",
      chars_sent: 30, secrets_masked: 1, detail: "a strategy reset did not solve the problem", whole_request: false,
      messages: [{ role: "assistant", content: "Reading it." }], error: "" });
    console.log(JSON.stringify({ tag: card.tagName, summary: card.children[0].textContent,
      body: card.children[1].children.map((n) => n.textContent) }));
    """)
    assert out["tag"] == "DETAILS"
    assert out["summary"].startswith("☁Cloud step: claude-x@anthropic · call 2") and "0.0005 USD" in out["summary"]
    assert out["body"][0] == "Sent to claude-x, https://api.x: 30 characters, 1 secrets masked"
    assert out["body"][1] == "Why: a strategy reset did not solve the problem"
    assert out["body"][2] == "What was sent (new since the previous call)"
    assert out["body"][3] == "[assistant]\nReading it."


@needs_node
def test_settings_say_the_state_first_and_why_it_would_not_run():
    out = node("""
    const state = (fields) => ({ on: true, model: "claude-x@anthropic", chain: ["q", "claude-x@anthropic"],
      usable: true, problem: "", never_leaves: false, approval: "ask", max_steps: 12, currency: "USD", budget: 2,
      today: { date: "2026-12-09", spent: 1.5, left: 0.5, calls: 3, turns: 1 },
      price: { input: 3, output: 15, per: "1M tokens" }, recent: [{ date: "2026-12-09", spent: 1.5, currency: "USD",
      calls: 3 }], ...fields });
    const shown = async (fields) => {
      const body = document.createElement("div");
      renderCloudStepSettings(body, { request: async (path) => { if (path !== "/api/system/cloud-step") throw 0;
        return state(fields); } });
      await tick(); await tick();
      return body;
    };
    const ready = await shown({});
    const view = ready.children[2].children[0];
    const spent = (await shown({ usable: false, problem: "budget_used" })).children[2].children[0];
    const local = (await shown({ usable: false, problem: "never_leaves", never_leaves: true })).children[2].children[0];
    const failed = document.createElement("div");
    renderCloudStepSettings(failed, { request: async () => { throw new Error("Owner only"); } });
    await tick(); await tick();
    console.log(JSON.stringify({ title: ready.children[0].textContent,
      busy: ready.children[2].getAttribute("aria-busy"),
      first: view.children[0].textContent, role: view.children[0].getAttribute("role"),
      meter: walk(view).find((n) => n.getAttribute("role") === "meter").getAttribute("data-level"),
      rows: view.children.slice(2, 7).map((n) => n.textContent),
      spent: spent.children[0].textContent, local: local.children[0].textContent,
      failed: failed.children[2].textContent }));
    """)
    assert out["title"] == "Cloud step" and out["busy"] is None and out["role"] == "status"
    assert out["first"] == "☁Ready: a stuck coding turn reaches claude-x@anthropic after the local models."
    assert out["meter"] == "mid"
    assert out["rows"][0] == "Calls today3 · 1 turns" and out["rows"][1] == "Modelclaude-x@anthropic"
    assert out["rows"][2] == "Price3 / 15 USD per million input / output tokens"
    assert out["rows"][3] == "Approvalasks before the first call of each turn"
    assert out["spent"] == "⊘Today's budget is used up: the cloud step waits for tomorrow."
    assert out["local"].startswith("🔒Nothing leaves this computer") and out["failed"] == "Owner only"


@needs_node
def test_the_project_switch():
    out = node("""
    const create = document.createElement;            // an input has its `checked` property, as in a browser
    document.createElement = (tag) => Object.assign(create(tag), tag === "input" ? { checked: false } : {});
    const off = neverLeavesField({ never_leaves: 0 });
    const on = neverLeavesField({ never_leaves: 1 });
    const box = walk(off.element).find((n) => n.tagName === "INPUT");
    const before = off.value();
    box.checked = true;
    console.log(JSON.stringify({ before, after: off.value(), on: on.value(), text: off.element.textContent }));
    """)
    assert out["before"] is False and out["after"] is True and out["on"] is True
    assert out["text"].startswith("🔒Never leaves this computer") and "whatever else is set" in out["text"]
