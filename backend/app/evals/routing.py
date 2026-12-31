"""Scores the agent's first step: the right tools, the right drugs and complete follow-ups."""

import hashlib
import re
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from app.agent.understand import ROUTER_VERSION, Plan, Tool, understand
from app.answers.gateway import ChatModel, ModelError

ROUTING_FILE = Path(__file__).with_name("routing.toml")


class RoutingQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    ask: str
    tools: list[Tool] = Field(min_length=1)
    drugs: list[str]
    earlier: list[str] = []
    complete: list[str] = []
    absent: list[str] = []


class RoutingSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verified: bool
    question: list[RoutingQuestion]

    @property
    def fingerprint(self) -> str:
        content = "\n".join(question.model_dump_json() for question in self.question)
        return hashlib.sha256(content.encode()).hexdigest()[:12]


@dataclass(frozen=True)
class Routed:
    question: RoutingQuestion
    # None when the model gave no usable reply.
    plan: Plan | None

    @property
    def right_tools(self) -> bool:
        return self.plan is not None and set(self.plan.tools) == set(self.question.tools)

    @property
    def right_drugs(self) -> bool:
        return self.plan is not None and {d.casefold() for d in self.plan.drugs} == {
            d.casefold() for d in self.question.drugs
        }

    @property
    def right_question(self) -> bool:
        if self.plan is None:
            return False
        full = self.plan.question
        return all(_has(full, words) for words in self.question.complete) and not any(
            _has(full, words) for words in self.question.absent
        )


def _has(text: str, words: str) -> bool:
    """`words` may be the start of a longer word, and "a|b" means a or b."""
    return any(re.search(rf"\b{re.escape(word)}", text, re.IGNORECASE) for word in words.split("|"))


def read_routing(path: Path = ROUTING_FILE) -> RoutingSet:
    questions = RoutingSet.model_validate(tomllib.loads(path.read_text()))
    ids = [question.id for question in questions.question]
    if len(set(ids)) != len(ids):
        raise ValueError("Two routing questions have the same id.")
    return questions


def route_all(questions: RoutingSet, model: ChatModel) -> list[Routed]:
    results = []
    for question in questions.question:
        plan = None
        try:
            plan = understand(question.ask, question.earlier, model)
        except ModelError as error:
            if not error.about_answer:
                raise
        results.append(Routed(question, plan))
    return results


def routing_report(name: str, questions: RoutingSet, model: str, results: Sequence[Routed]) -> str:
    follow_ups = [result for result in results if result.question.earlier]
    lines = [
        f"# Tool choice: {name}",
        "",
        f"{model}, instructions {ROUTER_VERSION}, questions {questions.fingerprint}.",
        "",
        "| What | Right |",
        "| --- | --- |",
        f"| Looked in the right places | {_share([r.right_tools for r in results])} |",
        f"| Picked out the right medicines | {_share([r.right_drugs for r in results])} |",
        f"| Completed the follow-up question | {_share([r.right_question for r in follow_ups])} |",
        "",
        "## What went wrong",
        "",
    ]
    wrong = [r for r in results if not (r.right_tools and r.right_drugs and r.right_question)]
    for result in wrong:
        expected = f"{', '.join(result.question.tools)}; {', '.join(result.question.drugs)}"
        plan = result.plan
        got = f"{', '.join(plan.tools)}; {', '.join(plan.drugs)}" if plan else "no usable reply"
        lines.append(f"- Question {result.question.id}: {result.question.ask}")
        lines.append(f"  - Expected {expected}")
        lines.append(f"  - Got {got}")
        if plan and plan.question != result.question.ask:
            lines.append(f"  - Completed as: {plan.question}")
    return "\n".join([*lines, *([] if wrong else ["Nothing."])]) + "\n"


def _share(right: Sequence[bool]) -> str:
    return f"{sum(right)} of {len(right)}"
