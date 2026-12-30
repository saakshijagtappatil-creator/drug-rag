"""The agent: fixed steps that decide where to look, look there, and put the reply together.

understand -> names -> labels, recalls and reports, as needed -> reply

The model never chooses a next step, so a question can't send the agent in circles.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from app.agent import replies
from app.agent.drugs import Drug, DrugNames
from app.agent.openfda import OpenFda, OpenFdaError
from app.agent.understand import MAX_DRUGS, Plan, Tool, understand
from app.answers.answer import Answer, Claim, Status, answer
from app.answers.ollama import ChatModel
from app.search.hybrid import Passage, Search

STEP_LIMIT = 6
REMEMBERED_QUESTIONS = 5
RISK_FIRST = " Start with the most serious risk that the passages name."


@dataclass(frozen=True)
class LabelAnswer:
    answer: Answer
    passages: tuple[Passage, ...]


@dataclass(frozen=True)
class Checked:
    """What the FDA's service said about one drug."""

    text: str
    source: str = ""


@dataclass(frozen=True)
class Reply:
    plan: Plan
    drugs: tuple[Drug, ...]
    labels: LabelAnswer | None
    recalls: tuple[Checked, ...]
    reports: tuple[Checked, ...]


class State(TypedDict, total=False):
    asked: str
    # Completed questions, so "and for children?" can be understood. Never the answers.
    history: list[str]
    plan: Plan
    drugs: tuple[Drug, ...]
    labels: LabelAnswer | None
    recalls: tuple[Checked, ...]
    reports: tuple[Checked, ...]


class Agent:
    def __init__(self, model: ChatModel, search: Search, names: DrugNames, fda: OpenFda) -> None:
        self._model = model
        self._search = search
        self._names = names
        self._fda = fda
        graph = StateGraph(State)
        graph.add_node("understand", self._understand)
        graph.add_node("names", self._find_names)
        graph.add_node("labels", self._ask_labels)
        graph.add_node("recalls", self._check_recalls)
        graph.add_node("reports", self._check_reports)
        graph.add_node("reply", _remember)
        graph.add_edge(START, "understand")
        graph.add_edge("understand", "names")
        graph.add_conditional_edges("names", _where_to_look, ["labels", "recalls", "reports"])
        graph.add_edge("labels", "reply")
        graph.add_edge("recalls", "reply")
        graph.add_edge("reports", "reply")
        graph.add_edge("reply", END)
        # In memory only: a conversation is gone when the program stops.
        saved = [Plan, Tool, Drug, LabelAnswer, Answer, Claim, Status, Passage, Checked]
        serde = JsonPlusSerializer(
            allowed_msgpack_modules=[(kind.__module__, kind.__name__) for kind in saved]
        )
        self._graph = graph.compile(checkpointer=InMemorySaver(serde=serde))

    def ask(self, question: str, conversation: str) -> Reply:
        """Questions with the same conversation id can build on each other."""
        # The tool results of the last question are cleared. Only the history stays.
        start: State = {"asked": question, "labels": None, "recalls": (), "reports": ()}
        # LangGraph can send every step to an outside service. That stays off, whatever the
        # computer's settings say.
        with tracing_context(enabled=False):
            state = self._graph.invoke(
                start,
                {"configurable": {"thread_id": conversation}, "recursion_limit": STEP_LIMIT},
            )
        return Reply(
            state["plan"], state["drugs"], state["labels"], state["recalls"], state["reports"]
        )

    def _understand(self, state: State) -> dict[str, Any]:
        return {"plan": understand(state["asked"], state.get("history", []), self._model)}

    def _find_names(self, state: State) -> dict[str, Any]:
        said = " ".join([*state.get("history", []), state["asked"]])
        found = (self._names.find(name, said) for name in state["plan"].drugs[:MAX_DRUGS])
        # Zocor and simvastatin are one drug.
        drugs = {drug.ingredients: drug for drug in reversed([d for d in found if d])}
        return {"drugs": tuple(reversed(drugs.values()))}

    def _ask_labels(self, state: State) -> dict[str, Any]:
        plan, drugs = state["plan"], state["drugs"]
        meanings = [drug.meaning for drug in drugs if drug.meaning]
        question = plan.question + (f" ({'; '.join(meanings)})" if meanings else "")
        passages = find_passages(self._search, question, plan, drugs)
        if Tool.INTERACTIONS in plan.tools:
            # Labels often open with studies that found no effect. The danger must not come last.
            question += RISK_FIRST
        return {"labels": LabelAnswer(answer(question, passages, self._model), tuple(passages))}

    def _check_recalls(self, state: State) -> dict[str, Any]:
        def check(drug: Drug) -> Checked:
            found = self._fda.recalls(drug.names or (drug.asked,), drug.ingredients)
            text = replies.recalls_text(drug, found)
            return Checked(text, replies.source("Recall records", found.updated, found.url))

        return {"recalls": _for_each(state["drugs"], "recalls", check)}

    def _check_reports(self, state: State) -> dict[str, Any]:
        def check(drug: Drug) -> Checked:
            found = self._fda.reports(drug.names or (drug.asked,), drug.ingredients)
            text = replies.reports_text(drug, found)
            return Checked(text, replies.source("Side effect reports", found.updated, found.url))

        return {"reports": _for_each(state["drugs"], "side effect reports", check)}


def _where_to_look(state: State) -> list[str]:
    tools = state["plan"].tools
    nodes = [tool.value for tool in (Tool.RECALLS, Tool.REPORTS) if tool in tools]
    return ["labels", *nodes] if {Tool.LABELS, Tool.INTERACTIONS} & set(tools) else nodes


def _remember(state: State) -> dict[str, Any]:
    history = [*state.get("history", []), state["plan"].question]
    return {"history": history[-REMEMBERED_QUESTIONS:]}


def _for_each(
    drugs: tuple[Drug, ...], what: str, check: Callable[[Drug], Checked]
) -> tuple[Checked, ...]:
    if not drugs:
        return (Checked(replies.NO_DRUG),)
    checked = []
    for drug in drugs:
        try:
            checked.append(check(drug))
        except OpenFdaError:
            checked.append(Checked(replies.failed_text(what, drug)))
    return tuple(checked)


def find_passages(
    search: Search, question: str, plan: Plan, drugs: tuple[Drug, ...]
) -> list[Passage]:
    """The best passages, best first. For an interaction, every drug's own label gets a say."""
    known = [drug for drug in drugs if drug.labels]
    if Tool.INTERACTIONS not in plan.tools or not known:
        return search.find(question)
    keep = search.settings.keep
    # The ibuprofen label may warn about warfarin when the warfarin label doesn't, or the reverse.
    also_general = Tool.LABELS in plan.tools
    each = max(1, keep // (len(known) + also_general))
    chosen: dict[Any, Passage] = {}
    for drug in known:
        found = search.find(question, labels=drug.labels)[:each]
        chosen.update((passage.chunk_id, passage) for passage in found)
    if also_general:
        for passage in search.find(question):
            if len(chosen) < keep:
                chosen.setdefault(passage.chunk_id, passage)
    return sorted(chosen.values(), key=lambda passage: -passage.score)
