import json
from pathlib import Path
from typing import Any

import pytest
from test_agent import ScriptedModel, plan
from test_evals import GOLDEN, SETTINGS
from test_search import make_passage

from app.agent.graph import LabelAnswer, Reply
from app.agent.understand import Plan, Tool
from app.answers.answer import Answer, Claim, Status
from app.evals import agent as command
from app.evals.marks import tools_below_mark
from app.evals.routing import (
    Routed,
    RoutingQuestion,
    RoutingSet,
    read_routing,
    route_all,
    routing_report,
)
from app.evals.run import Run

QUESTIONS = RoutingSet(
    verified=True,
    question=[
        RoutingQuestion(id=1, ask="testamol dose?", tools=[Tool.LABELS], drugs=["Testamol"]),
        RoutingQuestion(
            id=2,
            ask="recalled?",
            earlier=["testamol dose?"],
            tools=[Tool.RECALLS],
            drugs=["testamol"],
            complete=["testamol", "recall|withdrawn"],
            absent=["dose"],
        ),
    ],
)


def test_the_routing_questions_are_consistent() -> None:
    questions = read_routing().question
    assert len(questions) == 50
    assert {tool for q in questions for tool in q.tools} == set(Tool)
    for question in questions:
        # Every follow-up says what completing it means, and names no drug from nowhere.
        assert bool(question.earlier) == bool(question.complete), question.id
        said = " ".join([*question.earlier, question.ask]).lower()
        assert all(drug.lower() in said for drug in question.drugs), question.id


def test_right_choices_are_counted_and_wrong_ones_listed() -> None:
    model = ScriptedModel(
        plan("?", ["testamol"], "labels"),
        plan("Was the testamol dose recalled?", ["testamol"], "labels", "recalls"),
    )
    first, second = route_all(QUESTIONS, model)
    assert (first.right_tools, first.right_drugs, first.right_question) == (True, True, True)
    assert (second.right_tools, second.right_drugs, second.right_question) == (False, True, False)
    report = routing_report("test", QUESTIONS, "scripted", [first, second])
    assert "| Looked in the right places | 1 of 2 |" in report
    assert "| Completed the follow-up question | 0 of 1 |" in report
    assert "Completed as: Was the testamol dose recalled?" in report


@pytest.mark.parametrize(("right", "passes"), [(46, True), (45, False)])
def test_the_tool_choice_must_reach_its_pass_mark(right: int, passes: bool) -> None:
    [question, _] = QUESTIONS.question
    good = Plan(question="?", drugs=[], tools=[Tool.LABELS])
    wrong = Plan(question="?", drugs=[], tools=[Tool.RECALLS])
    results = [Routed(question, good if number < right else wrong) for number in range(50)]
    assert (list(tools_below_mark(results)) == []) is passes


def test_nothing_is_scored_before_a_person_has_checked_the_questions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unchecked = QUESTIONS.model_copy(update={"verified": False})
    monkeypatch.setattr(command, "read_routing", lambda: unchecked)
    with pytest.raises(SystemExit, match="person's check"):
        command.evaluate("test", routing_only=True)


class FakeAgent:
    """Answers the first question from the labels, and looks up a recall for the others."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def ask(self, question: str, conversation: str) -> Reply:
        self.asked.append(question)
        if question != "dose?":
            return Reply(Plan(question=question, drugs=[], tools=[Tool.RECALLS]), (), None, (), ())
        answer = Answer(Status.ANSWERED, (Claim(text="Take 10 mg.", passages=[1]),))
        labels = LabelAnswer(answer, (make_passage("Take 10 mg daily."),))
        return Reply(Plan(question=question, drugs=[], tools=[Tool.LABELS]), (), labels, (), ())


class Loadable(ScriptedModel):
    def load(self) -> None: ...
    def unload(self) -> None: ...


def test_the_golden_questions_run_through_the_agent_and_carry_on(tmp_path: Path) -> None:
    path = tmp_path / "agent.json"
    run = Run(path, GOLDEN, SETTINGS, "abc")
    fake: Any = FakeAgent()
    run.ask(fake, Loadable(), log=lambda _: None)
    answers = run.results.answers["scripted"]
    assert answers[1].answer.status is Status.ANSWERED
    assert answers[2].answer.reason == "It only looked in: recalls."
    assert run.results.found[2].passages == []

    again: Any = FakeAgent()
    Run(path, GOLDEN, SETTINGS, "abc").ask(again, Loadable(), log=lambda _: None)
    assert again.asked == []
    assert json.loads(path.read_text())["found"].keys() == {"1", "2", "3", "4"}
