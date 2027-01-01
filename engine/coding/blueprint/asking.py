"""
A blueprint's open questions, asked through the turn's clarification path and answered by the person's next message.

    lines(blueprint)            one line per open question: the question, its choices, the suggested answer
    answer(blueprint, reply)    the person's reply fills the open questions: a choice named or numbered ("2", "la
                                seconda", "b)"), "ok" / "va bene" / "yes" / "as you suggest" = the suggested answers,
                                otherwise, with ONE open question, the reply itself; returns the questions answered
    assume(blueprint)           nobody can answer (autonomous turn, the person said never ask, a question was already
                                asked for this task): each open question takes its suggested answer, written down as a
                                visible assumption ("assumed: ...")

Pure: no I/O, no model.
"""

from __future__ import annotations

import re
import unicodedata

from engine.coding.blueprint.model import Blueprint, Question

ORDINALS = {"1": 0, "2": 1, "3": 2, "4": 3, "5": 4, "a": 0, "b": 1, "c": 2, "d": 3, "e": 4,
            "prima": 0, "primo": 0, "first": 0, "seconda": 1, "secondo": 1, "second": 1, "terza": 2, "terzo": 2,
            "third": 2, "quarta": 3, "quarto": 3, "fourth": 3}
AGREE = re.compile(r"^\s*(ok(ay)?|va bene|vabb?ene|s[iì]|yes|sure|fine|d'accordo|come (?:suggerisci|proponi|dici)|"
                   r"as you suggest|your suggestion|il suggerito|quell[ao] suggerit[ao]|default)\b", re.IGNORECASE)
ASSUMED = "assumed: {ask} -> {answer}"


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text or "").casefold())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def open_questions(blueprint: Blueprint) -> list[Question]:
    return [question for question in blueprint.questions if not question.answer]


def lines(blueprint: Blueprint) -> list[str]:
    found = []
    for position, question in enumerate(open_questions(blueprint), 1):
        choices = " / ".join(f"{index}) {choice}" for index, choice in enumerate(question.choices, 1))
        found.append(f"{position}. {question.ask}" + (f" [{choices}]" if choices else "")
                     + (f" (suggested: {question.suggested})" if question.suggested else ""))
    return found


def _choice(question: Question, part: str) -> str:
    plain = _plain(part)
    for choice in question.choices:                     # a choice named
        if _plain(choice) and _plain(choice) in plain:
            return choice
    words = re.findall(r"[a-z0-9]+", plain)
    for word in words[:3]:                              # a choice numbered or ordered
        index = ORDINALS.get(word)
        if index is not None and index < len(question.choices):
            return question.choices[index]
    return ""


def answer(blueprint: Blueprint, reply: str) -> list[str]:
    asked = open_questions(blueprint)
    if not asked or not str(reply or "").strip():
        return []
    if AGREE.match(reply) and not any(_choice(q, reply) for q in asked):
        for question in asked:
            question.answer = question.suggested
        return [q.ask for q in asked if q.answer]
    parts = [part for part in re.split(r"[\n;]+|(?<=\D)[.,](?=\s)", reply) if part.strip()]
    answered = []
    if len(asked) == 1:
        chosen = _choice(asked[0], reply) or " ".join(reply.split())[:200]
        asked[0].answer = chosen
        return [asked[0].ask]
    for position, question in enumerate(asked):
        part = parts[position] if position < len(parts) else ""
        chosen = _choice(question, part) if part else ""
        if chosen:
            question.answer = chosen
            answered.append(question.ask)
    return answered


def assume(blueprint: Blueprint) -> list[str]:
    taken = []
    for question in open_questions(blueprint):
        if not question.suggested:
            continue
        question.answer = question.suggested
        line = ASSUMED.format(ask=question.ask, answer=question.suggested)
        if line not in blueprint.assumptions:
            blueprint.assumptions.append(line)
        taken.append(line)
    return taken


__all__ = ["ASSUMED", "answer", "assume", "lines", "open_questions"]
