"""
Automations: "turn this chat into an automation" (like the custom skills of other assistants).

From a conversation the fast model distils:
  - a reusable SKILL: the procedure of the chat written down (goal, steps, tools, inputs with defaults),
    saved in the skill library with language "procedure" (it is also found by the chats, like the scripts)
  - a SCHEDULE: a time (daily, weekly, interval, once), an event trigger (folder, web page, email)
    or "manual" (it runs only when the user asks)

The user edits the proposal and saves it: the skill and a scheduled agent task are created
linked together (scheduled_tasks.skill_id). When the task runs, the CURRENT text of the
skill is added to its prompt, so editing the skill changes what the automation does.
The result is delivered as a notification in the interface, as a push to the devices
or also by email (owner only: the mailbox is the owner's).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.memory.skill_library import PROCEDURE_LANGUAGE, skill_slug
from engine.assistant.scheduler.event_triggers import OWNER_ONLY_EVENTS
from engine.assistant.scheduler.schedule_rules import MANUAL_SCHEDULE, SCHEDULE_TYPES, ScheduleError, validate_schedule
from engine.assistant.scheduler.task_store import MAX_ALLOWED_TOOLS
from engine.core.service_views import ChatAgenda, MemoryKnowledge, Scheduling, ToolCatalogue, ToolTurn, UnattendedRun

logger = logging.getLogger(__name__)

DELIVERIES = ("notification", "push", "email")
OWNER_ONLY_DELIVERIES = ("email",)              # it uses the owner's mailbox
DEFAULT_DELIVERY = "push"
MAX_TRANSCRIPT_CHARS = 6000                     # the fast model may have a small context window: keep the prompt short
MAX_MESSAGE_CHARS = 700
MAX_STEPS = 12
MAX_PARAMETERS = 10
MAX_SKILL_CHARS = 8000
MAX_NAME_CHARS = 80
NOTIFICATION_CHARS = 600

PROPOSAL_PROMPT = """You turn a finished conversation between a user and the assistant CarlEgid into a reusable AUTOMATION.
Distil the procedure that worked so it can be repeated later without the user, and propose when to run it.

Conversation (tools used: {tools}):
{transcript}

Answer ONLY with a JSON object, no other text:
{{
  "name": "short name of the automation (max 6 words, the user's language)",
  "goal": "one sentence: what the automation produces",
  "steps": ["step 1, imperative, generic", "step 2", "..."],
  "tools": ["names of the tools the steps use, from the list above"],
  "parameters": [{{"name": "snake_case_name", "description": "what it is", "default": "value used in the chat"}}],
  "schedule": one of
     {{"type": "daily", "time": "HH:MM"}}
     {{"type": "weekly", "time": "HH:MM", "weekdays": [0, 1, 2, 3, 4]}}   (0 = Monday; weekdays = Monday to Friday)
     {{"type": "interval", "every_minutes": 60}}
     {{"type": "event", "event": "webpage", "url": "https://...", "contains": "optional text"}}
     {{"type": "event", "event": "folder", "path": "~/Downloads", "pattern": "*.pdf"}}
     {{"type": "event", "event": "email", "from": "optional sender", "subject": "optional word"}}
     {{"type": "event", "event": "feed", "url": "https://.../rss", "contains": "optional text"}}
     {{"type": "manual"}}
  "delivery": "notification" | "push" | "email"
}}
Rules: replace the specific values of the chat (cities, topics, addresses, file names) with parameters whose default is
the value used. Use the schedule the user asked for; if they did not ask, propose the most natural one (e.g. a news digest
every weekday at 08:00, a check of a page when it changes) or "manual" when repeating it makes sense only on request.
Write name, goal and steps in the language of the user."""


class AutomationError(ValueError):
    """The automation cannot be created or run (text created with msg(): it reaches the user)."""


# --------------------------------------------------------------------------- #
# Proposal from a conversation
# --------------------------------------------------------------------------- #

def used_tools(messages: list[dict]) -> list[str]:
    """Names of the tools called in the conversation, in order of first use."""
    names: list[str] = []
    for message in messages:
        for call in message.get("tool_calls") or []:
            name = call.get("name") or (call.get("function") or {}).get("name")
            if name and name not in names:
                names.append(name)
        if message.get("role") == "tool" and message.get("tool_name") and message["tool_name"] not in names:
            names.append(message["tool_name"])
    return names


def conversation_transcript(messages: list[dict]) -> str:
    """Compact text of the chat: user requests, answers and tool calls (the end matters most: it is kept)."""
    lines: list[str] = []
    for message in messages:
        role, content = message.get("role"), (message.get("content") or "").strip()
        if role == "user" and content:
            lines.append(f"USER: {content[:MAX_MESSAGE_CHARS]}")
        elif role == "assistant":
            for call in message.get("tool_calls") or []:
                arguments = json.dumps(call.get("arguments") or {}, ensure_ascii=False)[:200]
                lines.append(f"TOOL CALL: {call.get('name')} {arguments}")
            if content:
                lines.append(f"ASSISTANT: {content[:MAX_MESSAGE_CHARS]}")
        elif role == "tool":
            lines.append(f"TOOL RESULT ({message.get('tool_name')}, {'ok' if message.get('tool_ok') is not False else 'error'}): "
                         f"{content[:150]}")
    text = "\n".join(lines)
    return text if len(text) <= MAX_TRANSCRIPT_CHARS else "...\n" + text[-MAX_TRANSCRIPT_CHARS:]


def parse_json_object(text: str) -> dict[str, Any]:
    """The first JSON object in the model's reply (tolerant of code fences and extra text)."""
    text = re.sub(r"(?s)<think>.*?</think>", "", text)
    start = text.find("{")
    while start != -1:
        depth = 0
        for index in range(start, len(text)):
            depth += {"{": 1, "}": -1}.get(text[index], 0)
            if depth == 0:
                try:
                    data = json.loads(text[start:index + 1])
                    return data if isinstance(data, dict) else {}
                except json.JSONDecodeError:
                    break
        start = text.find("{", start + 1)
    return {}


def _clean_parameters(raw: Any) -> list[dict[str, str]]:
    parameters: list[dict[str, str]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        name = skill_slug(str(item.get("name") or ""))[:40]
        if not name or name == "skill" or any(p["name"] == name for p in parameters):
            continue
        value = item.get("value", item.get("default", ""))
        parameters.append({"name": name, "description": str(item.get("description") or "").strip()[:200],
                           "value": "" if value is None else str(value).strip()[:500]})
    return parameters[:MAX_PARAMETERS]


def split_schedule(raw: Any) -> tuple[str, dict]:
    """{"type": "daily", "time": "08:00"} (format of the proposal) -> ("daily", {"time": "08:00"})."""
    if not isinstance(raw, dict):
        return MANUAL_SCHEDULE, {}
    schedule_type = str(raw.get("type") or raw.get("schedule_type") or MANUAL_SCHEDULE)
    schedule = {key: value for key, value in raw.items() if key not in ("type", "schedule_type")}
    if schedule_type in ("folder", "webpage", "email", "feed"):    # {"type": "webpage", ...}: an event
        schedule_type, schedule = "event", {**schedule, "event": schedule_type}
    return schedule_type, schedule


def safe_schedule(schedule_type: str, schedule: dict, owner: bool) -> tuple[str, dict]:
    """A valid schedule for the proposal: what the model wrote, otherwise "manual" (the user picks in the dialog)."""
    if schedule_type not in (*SCHEDULE_TYPES, MANUAL_SCHEDULE):
        return MANUAL_SCHEDULE, {}
    if schedule_type == "event" and schedule.get("event") in OWNER_ONLY_EVENTS and not owner:
        return MANUAL_SCHEDULE, {}
    try:
        return schedule_type, validate_schedule(schedule_type, schedule)
    except (ScheduleError, ValueError, TypeError, KeyError):
        return MANUAL_SCHEDULE, {}


def compose_skill_text(name: str, goal: str, steps: list[str], tools: list[str], parameters: list[dict]) -> str:
    """The skill (procedure) in Markdown: what the user sees and edits in the dialog."""
    lines = [f"# {name}", "", f"Goal: {goal}", ""]
    if parameters:
        lines += ["## Inputs"]
        lines += [f"- {p['name']}" + (f" (default: {p['value']})" if p.get("value") else "")
                  + (f": {p['description']}" if p.get("description") else "") for p in parameters]
        lines.append("")
    lines += ["## Steps"] + [f"{number}. {step}" for number, step in enumerate(steps, 1)]
    if tools:
        lines += ["", "## Tools", ", ".join(tools)]
    return "\n".join(lines).strip()


def normalize_proposal(raw: dict, conversation: dict, messages: list[dict], known_tools: set[str], owner: bool) -> dict[str, Any]:
    """Proposal ready for the dialog, also when the model answered badly (fallback from the chat itself)."""
    requests = [m["content"].strip() for m in messages if m.get("role") == "user" and (m.get("content") or "").strip()]
    chat_tools = [name for name in used_tools(messages) if name in known_tools]
    name = str(raw.get("name") or conversation.get("title") or "").strip()[:MAX_NAME_CHARS] or requests[0][:MAX_NAME_CHARS]
    goal = str(raw.get("goal") or "").strip()[:400] or requests[0][:400]
    steps = [str(step).strip()[:300] for step in raw.get("steps") or [] if str(step).strip()][:MAX_STEPS] \
        if isinstance(raw.get("steps"), list) else []
    steps = steps or [request[:300] for request in requests[:MAX_STEPS]]
    model_tools = [str(t) for t in raw.get("tools") or [] if str(t) in known_tools] if isinstance(raw.get("tools"), list) else []
    tools = list(dict.fromkeys(chat_tools + model_tools))[:MAX_ALLOWED_TOOLS]
    parameters = _clean_parameters(raw.get("parameters"))
    schedule_type, schedule = safe_schedule(*split_schedule(raw.get("schedule")), owner)
    delivery = str(raw.get("delivery") or DEFAULT_DELIVERY)
    if delivery not in DELIVERIES or (delivery in OWNER_ONLY_DELIVERIES and not owner):
        delivery = DEFAULT_DELIVERY
    return {
        "name": name, "goal": goal, "steps": steps, "tools": tools, "parameters": parameters,
        "skill_text": compose_skill_text(name, goal, steps, tools, parameters),
        "schedule_type": schedule_type, "schedule": schedule,
        # Pre-approved tools are a choice of the owner only; the dialog shows them checked and editable
        "allowed_tools": tools if owner else [],
        "delivery": delivery, "owner": owner, "source_conversation_id": conversation["id"],
    }


async def propose_automation(services: ToolTurn, conversation: dict, owner: bool) -> dict[str, Any]:
    """Analyses the conversation with the fast model and returns an editable proposal."""
    messages = services.conversations.list_messages(conversation["id"])
    if not any(m.get("role") == "user" and (m.get("content") or "").strip() for m in messages):
        raise AutomationError(msg("The conversation is empty: there is nothing to automate"))
    known_tools = {tool.name for tool in services.tools.all()}
    prompt = PROPOSAL_PROMPT.format(tools=", ".join(used_tools(messages)) or "none",
                                    transcript=conversation_transcript(messages))
    model = services.settings.router.fast_model if services.router else services.settings.ollama.default_model
    raw: dict[str, Any] = {}
    try:
        reply = await services.ollama.chat(model, [{"role": "user", "content": prompt}], think=False,
                                           options={"temperature": 0.2, "num_predict": 1200})
        raw = parse_json_object(reply.get("content") or "")
    except Exception as exc:                       # model not available: the proposal is built from the chat itself
        logger.warning("Automation proposal without the model: %s", exc)
    return normalize_proposal(raw, conversation, messages, known_tools, owner)


# --------------------------------------------------------------------------- #
# Checks shared by creation, edit and test
# --------------------------------------------------------------------------- #

def check_access(owner: bool, schedule_type: str, schedule: dict, allowed_tools: list[str], delivery: str) -> None:
    """Same rules as the scheduled tasks: computer events, pre-approved tools and email delivery are for the owner."""
    if delivery not in DELIVERIES:
        raise AutomationError(msg("Invalid delivery: {delivery} (allowed: {allowed})", delivery=delivery,
                                  allowed=", ".join(DELIVERIES)))
    if owner:
        return
    if allowed_tools or delivery in OWNER_ONLY_DELIVERIES or (schedule_type == "event" and schedule.get("event") in OWNER_ONLY_EVENTS):
        raise PermissionError(msg("Only the owner of CarlEgid can create this kind of task"))


def clean_webhooks(services: Scheduling, owner: bool, endpoint_ids: list) -> list[str]:
    """
    The webhook endpoints an automation opts in to: owner only (they send data out of the computer), and only
    endpoints that exist. A network user asking for one gets a PermissionError, like the other owner-only options.
    """
    wanted = [str(i) for i in dict.fromkeys(endpoint_ids or [])]
    if not wanted:
        return []
    if not owner:
        raise PermissionError(msg("Only the owner of CarlEgid can create this kind of task"))
    store = getattr(services, "webhooks", None)
    return [endpoint_id for endpoint_id in wanted if store is not None and store.get(endpoint_id)]


def automation_options(services: Scheduling, owner: bool, data: dict) -> dict:
    """The parts of the automation JSON added by the integrations: webhooks (owner) and the inbound trigger switch."""
    return {"webhooks": clean_webhooks(services, owner, list(data.get("webhooks") or [])),
            "inbound_trigger": bool(data.get("inbound_trigger"))}


def clean_allowed_tools(services: ToolCatalogue, names: list[str]) -> list[str]:
    known = {tool.name for tool in services.tools.all()}
    return [name for name in dict.fromkeys(str(n) for n in names) if name in known][:MAX_ALLOWED_TOOLS]


def task_prompt(skill_name: str, parameters: list[dict]) -> str:
    """Prompt saved in the task: run the skill with these values (the skill text is added at run time)."""
    lines = [f'Run the automation skill "{skill_name}" (its procedure follows) and report the result.']
    if parameters:
        lines.append("Parameters:")
        lines += [f"- {p['name']}: {p.get('value', '')}" for p in parameters]
    return "\n".join(lines)


def skill_section(skill_name: str, skill_text: str) -> str:
    return f'## Skill "{skill_name}" (procedure to follow)\n{skill_text.strip()}'


def task_run_prompt(services: MemoryKnowledge, task: dict) -> str:
    """What the agent receives when a task runs: for an automation, its prompt plus the CURRENT text of the skill."""
    skill_id = task.get("skill_id")
    skill = services.skills.get(skill_id) if skill_id and services.skills else None
    if not skill or skill["user_id"] != task.get("user_id"):
        return task["prompt"]
    return f"{task['prompt']}\n\n{skill_section(skill['name'], skill['code'])}"


def _skill_description(name: str, skill_text: str) -> str:
    """One line for the skill library (search and list): the "Goal:" line, otherwise the name."""
    goal = re.search(r"(?im)^goal:\s*(.+)$", skill_text)
    return f"Automation \"{name}\": {goal.group(1).strip() if goal else name}"[:300]


# --------------------------------------------------------------------------- #
# Creation, edit, deletion
# --------------------------------------------------------------------------- #

async def create_automation(services: UnattendedRun, user_id: str | None, owner: bool, data: dict) -> dict[str, Any]:
    """Creates the skill and the scheduled task linked together. Returns the task."""
    name = str(data.get("name") or "").strip()[:MAX_NAME_CHARS]
    skill_text = str(data.get("skill_text") or "").strip()[:MAX_SKILL_CHARS]
    if not name or not skill_text:
        raise AutomationError(msg("Name and skill text are required"))
    parameters = _clean_parameters(data.get("parameters"))
    schedule_type, delivery = str(data.get("schedule_type") or MANUAL_SCHEDULE), str(data.get("delivery") or DEFAULT_DELIVERY)
    schedule = dict(data.get("schedule") or {})
    allowed = clean_allowed_tools(services, list(data.get("allowed_tools") or []))
    check_access(owner, schedule_type, schedule, list(data.get("allowed_tools") or []), delivery)
    validate_schedule(schedule_type, schedule)                  # before saving the skill: no orphan skill on errors
    extra = automation_options(services, owner, data)
    skill = await services.skills.save(name, _skill_description(name, skill_text), skill_text, user_id,
                                       language=PROCEDURE_LANGUAGE, deduplicate=False)
    automation = {"parameters": parameters, "delivery": delivery, "source_conversation_id": data.get("source_conversation_id"),
                  **extra}
    try:
        return services.scheduler.tasks.create(user_id, name, "agent_task", task_prompt(skill["name"], parameters),
                                               schedule_type, schedule, allowed_tools=allowed, skill_id=skill["id"],
                                               automation=automation)
    except Exception:
        services.skills.delete(skill["id"], user_id)
        raise


async def update_automation(services: UnattendedRun, task: dict, owner: bool, data: dict) -> dict[str, Any]:
    """Edits name, skill text, parameters, schedule, tools and delivery of an existing automation."""
    name = str(data.get("name") or task["title"]).strip()[:MAX_NAME_CHARS]
    skill_text = str(data.get("skill_text") or "").strip()[:MAX_SKILL_CHARS]
    parameters = _clean_parameters(data.get("parameters"))
    schedule_type, delivery = str(data.get("schedule_type") or MANUAL_SCHEDULE), str(data.get("delivery") or DEFAULT_DELIVERY)
    schedule = dict(data.get("schedule") or {})
    requested_tools = list(data.get("allowed_tools") or [])
    check_access(owner, schedule_type, schedule, [t for t in requested_tools if t not in task["allowed_tools"]], delivery)
    if not owner:                          # a network user keeps no pre-approved tools (they never had any)
        requested_tools = []
    validate_schedule(schedule_type, schedule)
    extra = automation_options(services, owner, data)
    skill = services.skills.get(task["skill_id"]) if task.get("skill_id") else None
    if skill and skill["user_id"] == task["user_id"] and skill_text:
        skill = await services.skills.update(skill["id"], task["user_id"], _skill_description(name, skill_text), skill_text)
    skill_name = skill["name"] if skill else skill_slug(name)
    automation = {"parameters": parameters, "delivery": delivery, "source_conversation_id": task.get("source_conversation_id"),
                  **extra}
    return services.scheduler.tasks.update(task["id"], name, task_prompt(skill_name, parameters), schedule_type, schedule,
                                           allowed_tools=clean_allowed_tools(services, requested_tools), automation=automation)


def delete_automation(services: ChatAgenda, task: dict, delete_skill: bool) -> dict[str, bool]:
    deleted = services.scheduler.tasks.delete(task["id"], task["user_id"])
    if deleted and getattr(services, "api_keys", None) is not None:
        services.api_keys.revoke_target("trigger", task["id"])     # its trigger keys would open nothing anyway
    skill_deleted = False
    if deleted and delete_skill and task.get("skill_id"):
        skill_deleted = services.skills.delete(task["skill_id"], task["user_id"])
    return {"deleted": deleted, "skill_deleted": skill_deleted}


# --------------------------------------------------------------------------- #
# Delivery of the result and runs started by hand
# --------------------------------------------------------------------------- #

async def deliver_result(services: ChatAgenda, task: dict, title: str, report: str, conversation_id: str | None) -> None:
    """
    Notification in the interface, plus push to the devices and/or email according to the task's delivery, plus the
    signed webhooks the automation opted in to (engine/integrations/webhooks.py; nothing when they are off).
    """
    from engine.integrations.webhooks import schedule_automation_webhooks

    schedule_automation_webhooks(services, task, "completed", conversation_id, report)
    delivery = task.get("delivery") or DEFAULT_DELIVERY
    tasks = services.scheduler.tasks
    tasks.notify(task["user_id"], title, report[:NOTIFICATION_CHARS] or msg("Completed."), conversation_id,
                 push=delivery != "notification")
    if delivery != "email":
        return
    from engine.security.auth.access_policy import user_is_owner

    user = services.users.get(task["user_id"]) if task["user_id"] else None
    settings = services.settings.email
    recipient = settings.address or settings.username
    if (task["user_id"] and not user_is_owner(user)) or not recipient:
        return                                     # the mailbox is the owner's (and it must be configured)
    from engine.tools.personal.email import send_email_sync

    try:
        await asyncio.to_thread(send_email_sync, settings, [recipient], title, report or str(msg("Completed.")), [])
    except Exception as exc:
        logger.warning("Automation result not sent by email: %s", exc)
        tasks.notify(task["user_id"], title, msg("The result could not be sent by email: {error}", error=str(exc)[:200]),
                     conversation_id, push=False)


async def deliver_run(services: ChatAgenda, task: dict, source: str, report: str, conversation_id: str | None,
                      outcome=None) -> str:
    """A run that answered, by its outcome (run_outcome.py; None = an answer with nothing to verify): the notice (✅
    verified or done, ⚠️ partial with why), the results inbox item (the outcome in its payload). The task's last
    status to save: "completed", or "partial: <why>"."""
    from engine.assistant.scheduler.inbox import COMPLETED, record
    from engine.assistant.scheduler.run_outcome import DONE, PARTIAL

    status, why = outcome.decide() if outcome is not None else (DONE, "")
    if status == PARTIAL:
        body = f"{msg('Partial result: {why}', why=why)}\n\n{report}".strip()
        await deliver_result(services, task, msg("⚠️ {title}", title=task["title"]), body, conversation_id)
    else:
        await deliver_result(services, task, msg("✅ {title}", title=task["title"]), report, conversation_id)
    summary = outcome.summary() if outcome is not None else {"status": DONE, "why": ""}
    record(services, task["user_id"], task["title"], source, COMPLETED, conversation_id, task_id=task["id"],
           detail=report, payload={"outcome": summary})
    return f"partial: {why}" if status == PARTIAL else "completed"


def _start_run(services: ChatAgenda, task: dict, title: str, on_done) -> str:
    """Runs an agent task now in the background (visible in the Activity panel). Returns the chat of the run."""
    from engine.assistant.scheduler.scheduler_service import RunningJob

    scheduler = services.scheduler
    if task["id"] in scheduler.running:
        raise AutomationError(msg("This automation is already running"))
    conversation_id = task.get("conversation_id")
    if not conversation_id or not services.conversations.get_conversation(conversation_id):
        conversation_id = services.conversations.create_conversation(title=title, user_id=task["user_id"])["id"]
    task = {**task, "conversation_id": conversation_id}
    running = RunningJob(task["id"], task["title"], task["kind"], task["user_id"])
    scheduler.running[running.id] = running

    async def job() -> None:
        try:
            chat, report = await scheduler.run_agent_task(task, running)
            await on_done(task, chat, report, None, running.outcome)
        except Exception as exc:
            logger.exception("Automation run failed: %s", task["title"])
            await on_done(task, conversation_id, "", exc, None)
        finally:
            scheduler.running.pop(running.id, None)

    scheduler._spawn(job(), job_id=running.id)    # tracked by the scheduler: cancelled when the engine stops
    return conversation_id


def run_saved_now(services: ChatAgenda, task: dict, source: str = "manual") -> str:
    """ "Run now" of a saved automation: the schedule does not move; outcome and chat are recorded (also in the results
    inbox, as source: manual, or triggered for the inbound trigger)."""
    from engine.assistant.scheduler.inbox import FAILED, record

    tasks = services.scheduler.tasks

    async def done(run_task: dict, chat: str, report: str, error: Exception | None, outcome=None) -> None:
        if error:
            tasks.notify(run_task["user_id"], msg("⚠️ {title}", title=run_task["title"]),
                         msg("Task failed: {error}", error=str(error)))
            tasks.record_run(run_task["id"], f"error: {error}", chat)
            from engine.integrations.webhooks import schedule_automation_webhooks
            schedule_automation_webhooks(services, run_task, "failed", chat, error=str(error))
            failed = getattr(error, "outcome", None)
            record(services, run_task["user_id"], run_task["title"], source, FAILED, chat, task_id=run_task["id"],
                   detail=str(error), payload={"outcome": failed.summary() if failed is not None
                                               else {"status": "error", "why": str(error)[:300]}})
            return
        tasks.record_run(run_task["id"], await deliver_run(services, run_task, source, report, chat, outcome), chat)

    run_task = {**task, "prompt": task_run_prompt(services, task)}
    run_task.pop("skill_id", None)                 # the skill is already in the prompt
    conversation_id = _start_run(services, run_task, f"⏰ {task['title']}", done)
    tasks.record_run(task["id"], "running", conversation_id)
    return conversation_id


def run_test(services: UnattendedRun, user_id: str | None, owner: bool, data: dict) -> str:
    """ "Run once now" from the dialog, before saving: same prompt, tools and limits the automation would have."""
    name = str(data.get("name") or "").strip()[:MAX_NAME_CHARS] or "automation"
    skill_text = str(data.get("skill_text") or "").strip()[:MAX_SKILL_CHARS]
    if not skill_text:
        raise AutomationError(msg("Name and skill text are required"))
    requested_tools = list(data.get("allowed_tools") or [])
    check_access(owner, MANUAL_SCHEDULE, {}, requested_tools, DEFAULT_DELIVERY)
    parameters = _clean_parameters(data.get("parameters"))
    skill_name = skill_slug(name)
    task = {
        "id": new_id(), "user_id": user_id, "title": name, "kind": "agent_task", "conversation_id": None,
        "prompt": f"{task_prompt(skill_name, parameters)}\n\n{skill_section(skill_name, skill_text)}",
        "allowed_tools": clean_allowed_tools(services, requested_tools), "delivery": "notification",
    }
    tasks = services.scheduler.tasks

    async def done(run_task: dict, chat: str, report: str, error: Exception | None, outcome=None) -> None:
        title = msg("🧪 Test of {title}", title=name)
        body = msg("Task failed: {error}", error=str(error)) if error else (report[:NOTIFICATION_CHARS] or msg("Completed."))
        tasks.notify(user_id, title, body, chat, push=False)

    return _start_run(services, task, f"🧪 {name}", done)
