"""
DESK-11: the streaming planner's Driver on the real desktop path: every step is ONE step of the chat's desktop session
(session.run_step), exactly as the model's desktop tools (chat_desktop.py) and the instant commands (instant_steps.py):
the same session and claim, gate, mode, per-program card, trusted confirmation card, journal, stop switch and watchdog.
Imported only by plan_turn.py while desktop_agent.streaming_planner is on; never at start-up.

  prepare    the target found NOW, on a new observation: by its accessible label (targets.by_label: none or several
             stop the plan), a pixel or the focus (chat_desktop.build_plan, the tools' own path); a private program
             refused; the gate's risk of the real action read (send-like or not)
  run        guide and simulation: run_step shows it, zero input. Background: only the element's own action or text
             (AT-SPI), never escalated. Direct: the element's own action or text where it has one, else the pointer
             at its centre / the keys / the opener. The tool's ordinary permission (mouse_click, keyboard_type,
             keyboard_key, open_path) is asked as the tool framework asks it; a step the gate confirms gets the
             trusted card instead (run_step); the target is identified again right before the input
  seen       a text shown anywhere the accessibility exposes (private programs and CarlEgid's own never read)
  witness    what tells whether a send-like step went: the program's own witness (WITNESSES, e.g. a sent counter) or
             the step's -> change; None when there is none (an uncertain send then stops for the owner)
  check      the independent final check: the program's own checker (CHECKERS) and the plan's expect lines read on
             the screen, each one only evidence when it CHANGED since the plan began (the baseline read at its
             start). The model's words are never evidence
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from typing import Awaitable, Callable

from engine.tools.desktop import chat_desktop
from engine.tools.desktop import gate as desktop_gate
from engine.tools.desktop import modes as desktop_modes
from engine.tools.desktop import roles
from engine.tools.desktop import session as desk
from engine.tools.desktop.plan_run import REFUSED, REPLAN, STOPPED, Prepared, Ran, StepError
from engine.tools.desktop.plan_steps import Step

POLL_S = 0.05
# A program's own witness of a send (a sent counter, the sent folder's size) and its own final checker, by the
# program's name (lower case). Empty by default: the tests and a future per-program module register them
WITNESSES: dict[str, Callable[[], Awaitable[str | None]]] = {}
CHECKERS: dict[str, Callable[[str], Awaitable[tuple[bool | None, str]]]] = {}
BUTTON = {"click": "left", "double_click": "left", "right_click": "right"}
TOOL_OF = {"click": "mouse_click", "double_click": "mouse_click", "right_click": "mouse_click",
           "type": "keyboard_type", "key": "keyboard_key", "open": "open_path"}


def _norm(text: str) -> str:
    return " ".join(str(text or "").split()).casefold()


class DesktopDriver:
    def __init__(self, context):
        self.context = context
        self.chat = context.conversation_id
        self.session: desk.DesktopSession | None = None
        self.baseline: set | None = None
        self.apps: set[str] = set()
        self.chosen: list = []                             # DESK-12: targets the motor role's model picked

    # ---- the session
    async def start(self) -> None:
        try:
            session = await chat_desktop.session_for(self.context)
        except desk.DesktopBusy as exc:
            raise StepError(f"the desktop is in use: {exc}", REFUSED) from None
        except desk.SessionRefused as exc:
            raise StepError(str(exc), STOPPED if "stopped" in str(exc) else REFUSED) from None
        from engine.tools.web.browser import turn_user_texts

        session.scope = replace(session.scope, goal=" ".join(turn_user_texts(self.context))[:2000])  # the owner's words
        self.session = session
        session.journal.write("plan_start", False, mode=session.scope.mode)
        self.baseline = await asyncio.to_thread(self._snapshot)

    def stopped(self) -> bool:
        session = self.session
        return session is not None and (session.switch.tripped is not None or not session.alive())

    def journal(self, kind: str, **fields) -> None:
        if self.session is not None and self.session.state == desk.ACTIVE:
            self.session.journal.write(kind, False, **fields)

    @property
    def advisors(self) -> roles.Advisors:
        """DESK-12: the session's role models (none by default: every role is rules + the chat's model)."""
        return getattr(self.session, "advisors", None) or roles.RULES_ONLY

    @property
    def mode(self) -> str:
        return self.session.scope.mode if self.session is not None else desktop_modes.GUIDE

    # ---- what the screen exposes
    def _nodes(self) -> list[dict]:
        from engine.tools.desktop import privacy

        resolver = chat_desktop._resolver()
        resolver.observe()
        carlegid = desktop_gate.CarlEgidIdentity.here()
        nodes = []
        for window in resolver._atspi_windows():
            app, title = str(window.get("app") or ""), str(window.get("title") or "")
            if privacy.excluded(app, title) or carlegid.owns(desktop_gate.Target(app=app, window=title,
                                                                                 pid=window.get("pid") or None)):
                continue
            nodes += [{**node, "_app": app} for node in resolver._dump(window)]
        return nodes

    def _snapshot(self) -> set:
        try:
            return {(_norm(node.get("name")), _norm("" if node.get("role") == "password text" else node.get("text")))
                    for node in self._nodes()}
        except Exception:                                  # no reader: nothing is evidence of a change
            return set()

    def _shown(self, text: str) -> bool:
        wanted = _norm(text)
        try:
            return any(wanted and (wanted == _norm(node.get("name")) or wanted in _norm(node.get("name"))
                                   or (node.get("role") != "password text" and wanted in _norm(node.get("text"))))
                       for node in self._nodes())
        except Exception:
            return False

    async def seen(self, text: str, seconds: float) -> float | None:
        began = time.monotonic()
        while True:
            if await asyncio.to_thread(self._shown, text):
                return round((time.monotonic() - began) * 1000, 1)
            if time.monotonic() - began >= seconds or self.stopped():
                return None
            await asyncio.sleep(POLL_S)

    # ---- one step: found now
    async def prepare(self, step: Step) -> Prepared:
        if self.session is None or self.stopped():
            raise StepError("the desktop session is not running", STOPPED)
        plan = await asyncio.to_thread(self._plan, step)
        if isinstance(plan, Exception):                    # DESK-12: several targets, the motor role's model asked
            plan = await self._chosen(step, plan)
        if plan.error:
            raise StepError(f"{step.words()}: {plan.error}", REFUSED if "private program" in plan.error else REPLAN)
        real = plan.real
        decision = desktop_gate.decide(real, "ask")
        target = real.target
        app = (target.app if target is not None else "").lower()
        if app:
            self.apps.add(app)
        key = "|".join((real.kind, app, _norm(target.window if target else ""),
                        _norm(target.name if target else "") or real.keys or str(plan.point or "")))
        return Prepared(step, decision.risk, decision.verdict, key, app, plan)

    async def _chosen(self, step: Step, ambiguous) -> chat_desktop._Plan:
        """DESK-12: the motor role's model picks one of the candidates the rules found (re-identified before the
        input like any target); no pick: the question, as without it."""
        described = [f"{item.target.role or 'element'} \"{item.target.name}\" in \"{item.target.window}\""
                     + (f" at {item.centre()}" if item.centre() else "") for item in ambiguous.candidates]
        goal = self.session.scope.goal if self.session is not None else ""
        index = await self.advisors.target(step.words(), goal, described)
        if index is None:
            return chat_desktop._Plan(error=ambiguous.question())
        self.journal("role_choice", role=roles.MOTOR, step=step.index, choice=index + 1, of=len(described))
        self.chosen.append(ambiguous.candidates[index].identity)
        return await asyncio.to_thread(self._plan, step, ambiguous.candidates[index])

    def _again(self, located):
        """The target found again now; one the motor role's model picked among several is the candidate with
        exactly its identity (none or several: gone, the step is stale)."""
        from engine.tools.desktop import targets

        resolver = chat_desktop._resolver()
        if located.identity not in self.chosen:
            return resolver.again(located)
        resolver.observe()
        try:
            return resolver.by_label(located.target.name, located.target.role, located.target.window)
        except targets.AmbiguousTarget as exc:
            wanted = replace(located.identity, observation=None)
            same = [item for item in exc.candidates if not replace(item.identity, observation=None).changes(wanted)]
            return same[0] if len(same) == 1 else None
        except LookupError:
            return None

    def _plan(self, step: Step, chosen=None):
        from engine.tools.desktop import privacy, targets

        mode = self.mode
        if step.verb == "open":
            kind = chat_desktop._open_kind(step.target)
            real = desktop_gate.DesktopAction(kind=kind, target=desktop_gate.Target(
                role={"open_url": "web address", "open_folder": "folder"}.get(kind, "file"), name=step.target[:300]))
            plan = chat_desktop._Plan(action=real, real=real, words=f"open the {real.target.role} {step.target}")
            if mode == desktop_modes.BACKGROUND:
                plan.why_not = chat_desktop.OPEN_NOT_IN_BACKGROUND
        elif step.label:
            resolver = chat_desktop._resolver()
            try:
                if chosen is None:
                    resolver.observe()
                located = chosen or resolver.by_label(step.label, "", step.window)
            except targets.AmbiguousTarget as exc:
                if self.advisors.target is not None:
                    return exc                             # DESK-12: the motor role's model chooses (prepare)
                return chat_desktop._Plan(error=exc.question())
            except targets.TargetNotFound as exc:
                return chat_desktop._Plan(error=str(exc))
            kind = "type" if step.verb == "type" else step.verb
            real = desktop_gate.DesktopAction(kind=kind, target=located.target, text=step.text)
            plan = chat_desktop._Plan(action=real, real=real, identity=located.identity, located=located,
                                      words=step.words(), point=located.centre())
            if kind == "type" and not located.editable:
                plan.why_not = f"\"{located.target.name}\" takes no text through its accessibility"
                if mode == desktop_modes.DIRECT:
                    plan.error = f"{plan.why_not}: click it first, then type"
            elif kind == "click" and located.click_action:
                plan.via = desktop_modes.VIA_ELEMENT
            elif kind == "type":
                plan.via = desktop_modes.VIA_ELEMENT
            elif mode == desktop_modes.BACKGROUND:
                plan.why_not = f"\"{located.target.name}\" has no accessible action" if kind == "click" else \
                    f"a {kind.replace('_', ' ')} needs the pointer"
            elif plan.point is None and mode == desktop_modes.DIRECT:
                plan.error = f"\"{located.target.name}\" has no place on the screen: click X Y after a screenshot"
            if mode == desktop_modes.BACKGROUND and plan.via != desktop_modes.VIA_ELEMENT and not plan.why_not:
                plan.why_not = "it needs the pointer or the keyboard"
            private = privacy.excluded(located.target.app, located.target.window)
            if private:
                plan.error = chat_desktop.PRIVATE.format(app=located.target.app or located.target.window)
        else:
            tool, arguments = self._tool_call(step)
            plan = chat_desktop.build_plan(tool, arguments, self.chat, mode)
            if plan.error or plan.action is None:
                return chat_desktop._Plan(error=plan.error or f"{step.words()}: the target cannot be found")
        if mode == desktop_modes.GUIDE:
            plan.action = replace(plan.real, kind="point", text="", keys="")
        return plan

    @staticmethod
    def _tool_call(step: Step) -> tuple[str, dict]:
        if step.verb == "type":
            return "keyboard_type", {"text": step.text}
        if step.verb == "key":
            return "keyboard_key", {"keys": step.keys}
        return "mouse_click", {"x": step.x, "y": step.y, "button": BUTTON.get(step.verb, "left"),
                               "double": step.verb == "double_click"}

    # ---- one step: through the session
    async def run(self, prepared: Prepared) -> Ran:
        session, step, plan = self.session, prepared.step, prepared.payload
        if session is None or self.stopped():
            raise StepError("the desktop was stopped", STOPPED)
        if not await self._ordinary_permission(prepared):
            return Ran("not_confirmed", detail="the owner did not allow it")
        holder: dict = {}
        verify = self.advisors.step if step.acting and not step.consequence else None
        before = await asyncio.to_thread(self._snapshot) if verify is not None else None
        try:
            record = await session.run_step(session.owner, self._phases(prepared, holder))
        except desk.SessionEnded as exc:
            raise StepError(str(exc), STOPPED) from None
        except desk.SessionRefused as exc:
            raise StepError(str(exc), REFUSED) from None
        except asyncio.CancelledError:
            raise
        except Exception as exc:                           # raised after the intent was journalled: unknown
            from engine.tools.desktop import actions

            executor = holder.get("executor")
            inputs = executor.inputs if executor is not None else None
            if isinstance(exc, (actions.NotInMode, actions.InputRefused)) and not inputs:
                return Ran("not_in_mode" if isinstance(exc, actions.NotInMode) else "failed", inputs=0,
                           detail=str(exc)[:200])
            return Ran("error", inputs=inputs, detail=f"{type(exc).__name__}: {str(exc)[:160]}")
        outcome = holder.get("outcome")
        detail = record.refusal or (record.execution.detail if record.execution else "")
        if record.status == "not_in_mode" and plan.why_not:
            detail = desktop_modes.NOT_IN_BACKGROUND.format(why=plan.why_not)
        elif record.status == "not_permitted" and record.decision is not None:
            detail = "; ".join(record.decision.reasons) or record.decision.risk
        elif record.status == "guided" and step.acting:
            detail = f"{plan.words} -> {chat_desktop._target_words(plan.real)}{chat_desktop._where(plan, {})}"
        elif record.status == "simulated" and record.decision is not None:
            detail = f"-> {chat_desktop._target_words(plan.real)}: the safety gate would " \
                     f"{chat_desktop.VERDICT_WORDS.get(record.decision.verdict, record.decision.verdict)}"
        if verify is not None and record.status == "done" and not (outcome is not None and outcome.verified):
            after = await asyncio.to_thread(self._snapshot)   # DESK-12: the verify role's model, may only deny
            seen, why = await verify(step.words(), [" ".join(item) for item in sorted(after - before)],
                                     [" ".join(item) for item in sorted(before - after)])
            if not seen:
                self.journal("role_verdict", role=roles.VERIFY, step=step.index, why=why[:160])
                return Ran("failed", detail=why[:300], inputs=outcome.inputs if outcome is not None else None)
        return Ran(record.status, ok=record.status == "done", detail=detail[:300],
                   inputs=outcome.inputs if outcome is not None else (0 if "execute" not in record.stages else None),
                   verified=bool(outcome is not None and outcome.verified))

    async def _ordinary_permission(self, prepared: Prepared) -> bool:
        """The tool's ordinary permission, as the tool framework asks it before a desktop tool runs (full access and
        "always allow" apply); none where nothing is sent or the gate asks its own trusted card."""
        if not desktop_modes.executes(self.mode) or prepared.verdict != desktop_gate.ASK:
            return True
        if self.mode == desktop_modes.BACKGROUND and prepared.payload.via != desktop_modes.VIA_ELEMENT:
            return True                                    # refused by the gate: no dialog for what is not sent
        permissions = getattr(getattr(self.context, "services", None), "permissions", None)
        request = getattr(permissions, "request", None)
        if request is None:
            return False
        step = prepared.step
        tool = TOOL_OF[step.verb]
        arguments = {"open_path": {"target": step.target}, "keyboard_key": {"keys": step.keys},
                     "keyboard_type": {"text": step.text}}.get(tool) or \
            ({"x": step.x, "y": step.y} if step.label == "" else {"label": step.label})
        summary = f"{prepared.payload.words} -> {chat_desktop._target_words(prepared.payload.real)}"
        return bool(await request(self.chat, tool, arguments, summary, self.context.emit))

    def _phases(self, prepared: Prepared, holder: dict) -> desk.StepPhases:
        session, step, plan = self.session, prepared.step, prepared.payload
        mode = session.scope.mode

        async def observe():
            return desk.Observation(version=session.steps, texts=chat_desktop._screen_texts(self.chat))

        async def plan_step(_observation):
            return desk.PlannedStep(plan.action, {"via": plan.via, "step": step.index, "line": step.line},
                                    plan.words, plan.identity)

        async def execute(_step):
            outcome = await self._execute(step, plan, mode, holder)
            holder["outcome"] = outcome
            return desk.Execution(outcome.ok, "; ".join(part for part in (outcome.detail, outcome.consequence) if part))

        async def verify(_step, execution):
            return desk.Verification(execution.ok, execution.detail)

        async def identify(_step):
            if plan.located is not None:
                again = await asyncio.to_thread(self._again, plan.located)
                return again.identity if again is not None else None
            if step.verb == "open":
                return plan.identity
            from engine.tools.desktop import gated

            built = await asyncio.to_thread(gated.resolve, *self._tool_call(step), self.chat)
            return None if isinstance(built, str) else built[1]

        async def confirm(card):
            tool = TOOL_OF[step.verb]
            return await chat_desktop._ask_owner(tool, {"step": step.line}, self.context, card, plan)

        release = None
        if mode == desktop_modes.DIRECT:
            from engine.tools.desktop import stop as desktop_stop

            release = desktop_stop.release_inputs_now
        from engine.tools.desktop.confirm import answerable

        return desk.StepPhases(observe, plan_step, execute, verify, policy="ask",
                               confirm=confirm if answerable(self.context) else None, identify=identify,
                               release=release)

    async def _execute(self, step: Step, plan, mode: str, holder: dict):
        if step.verb == "open":
            from engine.tools.desktop import actions

            executor = actions.Executor(mode=mode, scope_apps=frozenset({desktop_modes.ANY_APP}))
            if chat_desktop.executor_launch is not None:
                executor.launch = chat_desktop.executor_launch
            holder["executor"] = executor
            return await getattr(executor, plan.real.kind)(step.target)
        executor = chat_desktop._executor(mode, chat_desktop._resolver())
        holder["executor"] = executor
        located = plan.located
        if plan.via == desktop_modes.VIA_ELEMENT and located is not None:
            return await (executor.element_type(located, step.text) if step.verb == "type"
                          else executor.element_click(located))
        if step.verb == "type":
            return await executor.type_text(step.text, located=located)
        if step.verb == "key":
            return await executor.keys(step.keys)
        x, y = plan.point if located is not None else (step.x, step.y)
        return await executor.click(int(x), int(y), BUTTON.get(step.verb, "left"),
                                    2 if step.verb == "double_click" else 1, located=located)

    # ---- the send's witness and the final check
    async def witness(self, prepared: Prepared) -> str | None:
        own = WITNESSES.get(prepared.app)
        if own is not None:
            try:
                return await own()
            except Exception:
                return None
        if prepared.step.consequence:
            return "shown" if await asyncio.to_thread(self._shown, prepared.step.consequence) else "absent"
        return None

    async def check(self, run) -> tuple[bool | None, str]:
        found, against = [], []
        for app in sorted(self.apps):
            own = CHECKERS.get(app)
            if own is None:
                continue
            try:
                agrees, evidence = await own(self.session.scope.goal if self.session else "")
            except Exception as exc:
                agrees, evidence = None, f"the checker of {app} failed: {exc}"
            (found if agrees is True else against).append(f"{app}: {evidence}")
        if run.expects:
            nodes = await asyncio.to_thread(self._nodes_or_none)
            for step in run.expects:
                verdict = self._expected(step, nodes)
                (found if verdict.startswith("changed") else against).append(f"\"{step.label}\" {verdict}")
        if against:
            return False, "; ".join(against + found)
        if not found:
            return None, "no evidence of the final state (no expect line, no checker of the program)"
        if self.advisors.done is not None:               # DESK-12: the decide role's model may only veto "done"
            nodes = await asyncio.to_thread(self._nodes_or_none) or []
            texts = [f"{node.get('name', '')} {'' if node.get('role') == 'password text' else node.get('text', '')}"
                     for node in nodes]
            agrees, why = await self.advisors.done(self.session.scope.goal if self.session else "", "; ".join(found),
                                                   [text for text in texts if text.strip()])
            if not agrees:
                return False, "; ".join([why] + found)
        return True, "; ".join(found)

    def _nodes_or_none(self) -> list[dict] | None:
        try:
            return self._nodes()
        except Exception:
            return None

    def _expected(self, step: Step, nodes: list[dict] | None) -> str:
        if nodes is None:
            return "cannot be read"
        label, value = _norm(step.label), _norm(step.text)
        matches = [node for node in nodes if _norm(node.get("name")) == label
                   or (not value and label in _norm(node.get("name")))]
        if value:
            matches = [node for node in matches if node.get("role") != "password text"
                       and (value in _norm(node.get("text")) or value == _norm(node.get("name")))]
        if not matches:
            return "not shown"
        baseline = self.baseline or set()
        fresh = [node for node in matches if (_norm(node.get("name")), _norm(node.get("text"))) not in baseline]
        return "changed since the plan began" if fresh else "already so before the plan: not evidence"


__all__ = ["CHECKERS", "DesktopDriver", "WITNESSES"]
