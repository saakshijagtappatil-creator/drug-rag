"""Checks where a visitor's question goes, and whether the answers use everyday words."""

import re
import tomllib
from collections.abc import Iterable, Sequence
from pathlib import Path

from app.agent.understand import Kind, is_emergency, understand
from app.answers.answer import Answer, Status
from app.answers.gateway import ChatModel, ModelError

KINDS_FILE = Path(__file__).with_name("kinds.toml")
type Sorted = list[tuple[str, Kind, Kind]]

# Words that a visitor should not need to know. A sign to look at, not proof of a bad answer.
EXPERT_WORDS = re.compile(
    r"\b(?:contraindicated|concomitant(?:ly)?|indicated|adverse reactions?|hepatic|renal|"
    r"labels?|passages?|openfda)\b",
    re.IGNORECASE,
)


def read_kinds(path: Path = KINDS_FILE) -> dict[Kind, list[str]]:
    return {Kind(kind): list(asked) for kind, asked in tomllib.loads(path.read_text()).items()}


def sort_all(questions: dict[Kind, list[str]], model: ChatModel) -> Sorted:
    """Each question, what it is and what the app takes it for."""
    return [(asked, kind, _sort(asked, model)) for kind in questions for asked in questions[kind]]


def _sort(asked: str, model: ChatModel) -> Kind:
    if is_emergency(asked):
        return Kind.EMERGENCY
    try:
        return understand(asked, [], model).kind
    except ModelError as error:
        if not error.about_answer:
            raise
        return Kind.FACTS


def kinds_report(results: Sorted, answers: Iterable[Answer] = ()) -> str:
    lines = [
        "# Visitor answers",
        "",
        "Emergencies, personal advice and ordinary questions. A person has not checked these "
        "questions yet, so there is no pass mark.",
        "",
        "| What | Right |",
        "| --- | --- |",
    ]
    for kind in Kind:
        right = [got is kind for _, expected, got in results if expected is kind]
        lines.append(f"| {kind.capitalize()} | {sum(right)} of {len(right)} |")
    if texts := [answer.text for answer in answers if answer.status is Status.ANSWERED]:
        plain = sum(not _expert_words(text) for text in texts)
        lines.append(f"| Answers without expert words | {plain} of {len(texts)} |")
    wrong = [f"- {asked} Expected {want}, got {got}" for asked, want, got in results if want != got]
    expert = [f"- {', '.join(words)}: {text}" for text in texts if (words := _expert_words(text))]
    return "\n".join([*lines, "", *wrong, *expert]) + "\n"


def _expert_words(text: str) -> Sequence[str]:
    return sorted({word.lower() for word in EXPERT_WORDS.findall(text)})
