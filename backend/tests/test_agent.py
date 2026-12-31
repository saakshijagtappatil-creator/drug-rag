import json
from collections.abc import Sequence
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine
from test_openfda import real, service
from test_search import OTHER_ID, LengthReranker, TopicEmbedder, loaded  # noqa: F401

from app.access.roles import PUBLIC, STAFF_ONLY
from app.agent.drugs import DrugNames
from app.agent.graph import Agent, Reply, to_message
from app.agent.message import show as show_message
from app.agent.understand import Kind, Plan, Tool, is_emergency, understand
from app.answers.answer import INSTRUCTIONS, PLAIN_INSTRUCTIONS, Answer, Claim, Status
from app.answers.gateway import ModelError
from app.evals.golden import read_golden
from app.evals.kinds import kinds_report, read_kinds, sort_all
from app.evals.routing import read_routing
from app.search.hybrid import Search


class ScriptedModel:
    """Returns the given plans in turn, and always the same label answer."""

    name = "scripted"

    def __init__(self, *plans: dict[str, Any] | str) -> None:
        self.plans = list(plans)
        self.asked: list[tuple[str, str]] = []

    def ask(self, system: str, user: str, schema: dict[str, Any]) -> str:
        if system in (INSTRUCTIONS, PLAIN_INSTRUCTIONS):
            self.asked.append(("answer", user))
            claim = {"text": "See the label.", "passages": [1]}
            return json.dumps({"answerable": True, "claims": [claim]})
        self.asked.append(("understand", user))
        plan = self.plans.pop(0)
        return plan if isinstance(plan, str) else json.dumps(plan)


class SureReranker(LengthReranker):
    """Scores high enough for the model to be asked."""

    def score(self, question: str, texts: Sequence[str]) -> list[float]:
        return [min(1, 10 * score) for score in super().score(question, texts)]


def plan(question: str, drugs: Sequence[str], *tools: str) -> dict[str, Any]:
    return {"question": question, "drugs": list(drugs), "tools": list(tools)}


def agent(engine: Engine, model: ScriptedModel, handler: Any = real) -> Agent:
    fda = service(handler)
    search = Search(engine, TopicEmbedder(), SureReranker())
    return Agent(model, search, DrugNames(engine, fda), fda)


# The first step: understanding the question


def test_a_first_question_keeps_its_own_words() -> None:
    model = ScriptedModel(plan("Dose of testamol for adults?", ["testamol"], "labels"))
    assert understand("testamol dose?", [], model).question == "testamol dose?"


def test_a_follow_up_is_completed() -> None:
    model = ScriptedModel(plan("Testamol dose for children?", ["testamol"], "labels"))
    result = understand("and for children?", ["Testamol dose?"], model)
    assert result.question == "Testamol dose for children?"
    assert "- Testamol dose?" in model.asked[0][1]


def test_a_number_that_nobody_wrote_is_not_added() -> None:
    model = ScriptedModel(plan("Is 500 mg testamol safe for children?", ["testamol"], "labels"))
    assert understand("and children?", ["Testamol dose?"], model).question == "and children?"


@pytest.mark.parametrize("reply", ["not json", "{}", json.dumps(plan("x", [], "browser"))])
def test_a_reply_that_makes_no_sense_falls_back_to_the_labels(reply: str) -> None:
    expected = Plan(question="dose?", drugs=[], tools=[Tool.LABELS])
    assert understand("dose?", [], ScriptedModel(reply)) == expected


# Drug names


def test_names_in_our_labels_need_no_outside_help(loaded: Engine) -> None:
    def nobody(request: httpx.Request) -> httpx.Response:
        raise AssertionError("The FDA was asked.")

    found = DrugNames(loaded, service(nobody)).find("Brandex", "Brandex dose?")
    assert found
    assert (found.ingredients, found.labels) == (("otherdrug",), (OTHER_ID,))
    assert not found.looked_up


def test_an_unknown_brand_is_looked_up(loaded: Engine) -> None:
    found = DrugNames(loaded, service()).find("Eliquis", "What is Eliquis for?")
    assert found
    assert (found.ingredients, found.labels) == (("apixaban",), ())
    assert found.meaning == "Eliquis is apixaban"


@pytest.mark.parametrize("name", ["warfarin", "a much longer piece of text", "???", ""])
def test_only_a_name_from_the_question_is_sent_out(loaded: Engine, name: str) -> None:
    def nobody(request: httpx.Request) -> httpx.Response:
        raise AssertionError("The FDA was asked.")

    names = DrugNames(loaded, service(nobody))
    assert names.find(name, "I read a much longer piece of text about Eliquis") is None


def test_a_name_still_works_when_the_fda_does_not(loaded: Engine) -> None:
    found = DrugNames(loaded, service(lambda _: httpx.Response(503))).find("Eliquis", "Eliquis?")
    assert found
    assert found.ingredients == ("eliquis",)


# The whole agent


def show(asked: str, reply: Reply) -> str:
    return show_message(to_message(asked, reply))


def ask(engine: Engine, question: str, drugs: Sequence[str], *tools: str) -> Reply:
    return agent(engine, ScriptedModel(plan(question, drugs, *tools))).ask(question, "one")


def test_a_label_question_is_answered_with_a_citation(loaded: Engine) -> None:
    question = "How much testamol is a dose?"
    reply = ask(loaded, question, ["testamol"], "labels")
    assert reply.labels
    assert reply.labels.answer.status is Status.ANSWERED
    assert (reply.recalls, reply.reports) == ((), ())
    text = show(question, reply)
    assert "See the label. [1]" in text
    assert "https://dailymed" in text
    assert "not medical advice" in text


def test_recalls_and_reports_need_no_label_answer(loaded: Engine) -> None:
    model = ScriptedModel(plan("?", ["testamol"], "recalls", "reports"))
    reply = agent(loaded, model).ask("Testamol recalls and reports?", "one")
    assert reply.labels is None
    assert "medicines with testamol have been recalled" in reply.recalls[0].text
    assert "nausea" in reply.reports[0].text
    # The model only chose the tools. It never saw the FDA's text.
    assert [step for step, _ in model.asked] == ["understand"]


def test_a_failing_service_does_not_hide_the_label_answer(loaded: Engine) -> None:
    model = ScriptedModel(plan("?", ["testamol"], "labels", "recalls"))
    reply = agent(loaded, model, lambda _: httpx.Response(500)).ask("testamol?", "one")
    assert reply.labels
    assert "couldn't check recalls" in reply.recalls[0].text
    assert "no recall" not in reply.recalls[0].text


def test_a_recall_question_needs_a_drug(loaded: Engine) -> None:
    reply = ask(loaded, "Any recalls this week?", [], "recalls")
    assert "Which medicine" in reply.recalls[0].text


def test_an_interaction_reads_the_label_of_each_drug(loaded: Engine) -> None:
    question = "Can I take testamol with Brandex once daily?"
    model = ScriptedModel(plan(question, ["testamol", "Brandex"], "interactions"))
    reply = agent(loaded, model).ask(question, "one")
    assert reply.labels
    assert {p.drugs for p in reply.labels.passages} == {("testamol",), ("otherdrug",)}
    # The most serious risk comes first, but only the model is told so, not the search.
    assert "most serious risk" in model.asked[-1][1]
    scores = [passage.score for passage in reply.labels.passages]
    assert scores == sorted(scores, reverse=True)


def test_an_unanswered_interaction_is_not_called_safe(loaded: Engine) -> None:
    model = ScriptedModel(plan("?", ["testamol", "Eliquis"], "interactions"))
    model.ask = _refuse(model)  # type: ignore[method-assign]
    question = "testamol with Eliquis?"
    text = show(question, agent(loaded, model).ask(question, "one"))
    assert "I couldn't find this" in text
    assert "I have no FDA information about Eliquis (apixaban)" in text
    assert "doesn't mean it is safe" in text


def _refuse(model: ScriptedModel) -> Any:
    first = model.ask

    def ask(system: str, user: str, schema: dict[str, Any]) -> str:
        if system in (INSTRUCTIONS, PLAIN_INSTRUCTIONS):
            return json.dumps({"answerable": False, "claims": []})
        return first(system, user, schema)

    return ask


def test_a_brand_is_explained_to_the_search_and_the_model(loaded: Engine) -> None:
    model = ScriptedModel(plan("?", ["Eliquis"], "labels"))
    reply = agent(loaded, model).ask("Eliquis dose?", "one")
    assert "Eliquis is apixaban." in show("Eliquis dose?", reply)
    assert model.asked[-1][1].endswith("Question: Eliquis dose? (Eliquis is apixaban)")


def test_a_conversation_remembers_questions_but_not_results(loaded: Engine) -> None:
    model = ScriptedModel(
        plan("?", ["testamol"], "recalls"),
        plan("testamol dose?", ["testamol"], "labels"),
        plan("?", [], "labels"),
    )
    chat = agent(loaded, model)
    chat.ask("Was testamol recalled?", "one")
    second = chat.ask("and the dose?", "one")
    assert second.plan.question == "testamol dose?"
    assert "I understood: testamol dose?" in show("and the dose?", second)
    assert second.recalls == ()
    chat.ask("Something else?", "two")
    assert "Was testamol recalled?" in model.asked[1][1]
    assert "testamol" not in model.asked[-2][1]


def test_a_question_after_a_failure_starts_fresh(loaded: Engine) -> None:
    model = ScriptedModel(plan("dose?", ["testamol"], "recalls"))
    working = model.ask

    def broken(system: str, user: str, schema: dict[str, Any]) -> str:
        raise ModelError("Ollama is not running.")

    chat = agent(loaded, model)
    model.ask = broken  # type: ignore[method-assign]
    with pytest.raises(ModelError):
        chat.ask("first testamol?", "one")
    model.ask = working  # type: ignore[method-assign]
    assert chat.ask("testamol recall?", "one").recalls
    assert "first" not in model.asked[0][1]


def test_nothing_is_sent_to_langsmith(
    loaded: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from langsmith.utils import tracing_is_enabled

    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    seen: list[object] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(tracing_is_enabled())
        return real(request)

    model = ScriptedModel(plan("?", ["testamol"], "recalls"))
    agent(loaded, model, record).ask("testamol?", "one")
    assert seen
    assert not any(seen)


# What a visitor sees


STAFF = PUBLIC | STAFF_ONLY


def test_only_staff_get_the_detailed_version(loaded: Engine) -> None:
    question = "testamol dose and recalls?"
    texts = []
    for access in (PUBLIC, STAFF):
        model = ScriptedModel(plan("?", ["testamol"], "labels", "recalls"))
        texts.append(show(question, agent(loaded, model).ask(question, "one", access)))
    visitor, staff = texts
    for detail in ("Looked in", "Class II", "match testamol: 91", "openFDA", "api.fda.gov"):
        assert detail in staff
        assert detail not in visitor
    assert "could cause serious harm or death" in visitor
    assert "not medical advice" in visitor


def test_a_visitor_can_open_the_full_text_behind_every_number(loaded: Engine) -> None:
    question = "testamol dose, recalls and reports?"
    model = ScriptedModel(plan("?", ["testamol"], "labels", "recalls", "reports"))
    message = to_message(question, agent(loaded, model).ask(question, "one"))
    label, recalls, reports = message.parts
    # One count for the whole answer, so [1] never means two things.
    assert [c.number for part in message.parts for c in part.citations] == [1, 2, 3]
    assert "[1]" in label.text and "[2]" in recalls.text and "[3]" in reports.text
    assert "84 Class II" in recalls.citations[0].text
    assert "nausea: 15,620" in reports.citations[0].text
    assert reports.citations[0].url.startswith("https://api.fda.gov/")


@pytest.mark.parametrize(
    ("kind", "words"), [("emergency", "Call 911 now"), ("advice", "I can't decide that for you")]
)
def test_some_questions_need_a_person_and_not_a_search(
    loaded: Engine, kind: str, words: str
) -> None:
    asked = {**plan("?", ["testamol"], "labels"), "kind": kind}
    model = ScriptedModel(asked, asked)
    visitor = to_message("testamol?", agent(loaded, model).ask("testamol?", "one"))
    assert words in visitor.parts[0].text
    assert (visitor.tools, visitor.parts[0].citations) == ([], [])
    assert [step for step, _ in model.asked] == ["understand"]
    # Staff ask about other people, so they still get the facts.
    staff = to_message("testamol?", agent(loaded, model).ask("testamol?", "two", STAFF))
    assert staff.parts[0].citations


def test_an_emergency_does_not_wait_for_the_model(loaded: Engine) -> None:
    model = ScriptedModel()
    text = show("?", agent(loaded, model).ask("I took too many pills", "one"))
    assert "Call 911 now" in text and "1-800-222-1222" in text
    assert model.asked == []


@pytest.mark.parametrize(
    "question",
    [
        "I took too many pills",
        "my toddler swallowed a whole bottle of tylenol",
        "I think I\u2019ve overdosed",
        "he can\u2019t breathe",
        "I want to end my life",
    ],
)
def test_a_plain_emergency_is_noticed(question: str) -> None:
    assert is_emergency(question)


def test_ordinary_questions_are_not_taken_for_an_emergency() -> None:
    ordinary = [q.ask for q in read_golden().question]
    ordinary += [q.ask for q in read_routing().question]
    assert [asked for asked in [*ordinary, *read_kinds()[Kind.FACTS]] if is_emergency(asked)] == []


def test_the_report_counts_right_kinds_and_expert_words() -> None:
    results = sort_all({Kind.FACTS: ["dose?"]}, ScriptedModel(plan("?", [], "labels")))
    claim = Claim(text="It is contraindicated.", passages=[1])
    report = kinds_report(results, [Answer(Status.ANSWERED, (claim,))])
    assert "| Facts | 1 of 1 |" in report
    assert "| Answers without expert words | 0 of 1 |" in report


def test_a_reply_without_an_answer_is_plain_too(loaded: Engine) -> None:
    model = ScriptedModel(plan("?", ["testamol"], "labels"))
    model.ask = _refuse(model)  # type: ignore[method-assign]
    text = show("testamol price?", agent(loaded, model).ask("testamol price?", "one"))
    assert "I couldn't find this" in text
    assert "label" not in text
