"""The agent: fixed steps that decide where to look, look there, and put the reply together.

understand -> names -> labels, recalls and reports, as needed -> manual, for staff only -> reply

The model never chooses a next step, so a question can't send the agent in circles.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal, TypedDict

from langgraph.channels import UntrackedValue
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context

from app import trace
from app.access.roles import PUBLIC, STAFF_ONLY
from app.agent import replies
from app.agent.drugs import Drug, DrugNames
from app.agent.message import (
    MANUAL_NOTE,
    MANUAL_SILENT,
    Citation,
    Message,
    Part,
    guidance,
    notes,
    plain_part,
    text_part,
)
from app.agent.openfda import OpenFda, OpenFdaError
from app.agent.understand import MAX_DRUGS, Kind, Plan, Tool, is_emergency, understand
from app.answers.answer import (
    INSTRUCTIONS,
    MANUAL_INSTRUCTIONS,
    MANUAL_MIN_SCORE,
    PLAIN_INSTRUCTIONS,
    Answer,
    Status,
    answer,
)
from app.answers.gateway import ChatModel
from app.search.hybrid import Passage, Search

STEP_LIMIT = 6
REMEMBERED_QUESTIONS = 5
SAVED_MESSAGES = 50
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
    # For a visitor, who sees a short text and can open the full one.
    citation: Citation | None = None


@dataclass(frozen=True)
class Reply:
    plan: Plan
    drugs: tuple[Drug, ...]
    labels: LabelAnswer | None
    recalls: tuple[Checked, ...]
    reports: tuple[Checked, ...]
    # Only for people who may read the staff manual.
    manual: LabelAnswer | None = None
    # For a visitor: everyday words.
    plain: bool = False


@dataclass(frozen=True)
class Reader:
    """Who is asking. It is passed along with each question and never saved."""

    access: frozenset[str] = PUBLIC

    @property
    def plain(self) -> bool:
        """Staff get the detailed version, and everyone else everyday words."""
        return not self.access & STAFF_ONLY


class State(TypedDict, total=False):
    """Only history and messages are saved. Postgres would keep plain text unencrypted, so the rest
    is marked as untracked."""

    # Completed questions, so "and for children?" can be understood. Never the answers.
    history: list[str]
    messages: list[Message]
    asked: Annotated[str, UntrackedValue]
    plan: Annotated[Plan, UntrackedValue]
    drugs: Annotated[tuple[Drug, ...], UntrackedValue]
    labels: Annotated[LabelAnswer | None, UntrackedValue]
    recalls: Annotated[tuple[Checked, ...], UntrackedValue]
    reports: Annotated[tuple[Checked, ...], UntrackedValue]
    manual: Annotated[LabelAnswer | None, UntrackedValue]


def saved_types() -> JsonPlusSerializer:
    """Only these can be read back from a saved conversation, whatever the saved bytes say."""
    kinds = (Message, Tool, Status)
    return JsonPlusSerializer(
        allowed_msgpack_modules=[(kind.__module__, kind.__name__) for kind in kinds]
    )


class Agent:
    def __init__(
        self,
        model: ChatModel,
        search: Search,
        names: DrugNames,
        fda: OpenFda,
        saver: BaseCheckpointSaver[Any] | None = None,
    ) -> None:
        """Without a saver, conversations are gone when the program stops."""
        self._model = model
        self._search = search
        self._names = names
        self._fda = fda
        graph = StateGraph(State, context_schema=Reader)
        graph.add_node("understand", self._understand)
        graph.add_node("names", self._find_names)
        graph.add_node("labels", self._ask_labels)
        graph.add_node("recalls", self._check_recalls)
        graph.add_node("reports", self._check_reports)
        # After the labels, not beside them: two searches at once would share one GPU.
        graph.add_node("manual", self._read_manual)
        graph.add_node("reply", _remember)
        graph.add_edge(START, "understand")
        graph.add_conditional_edges("understand", _can_answer, ["names", "reply"])
        graph.add_conditional_edges("names", _where_to_look, ["labels", "recalls", "reports"])
        graph.add_edge("labels", "manual")
        graph.add_edge("recalls", "manual")
        graph.add_edge("reports", "manual")
        graph.add_edge("manual", "reply")
        graph.add_edge("reply", END)
        self._graph = graph.compile(checkpointer=saver or InMemorySaver(serde=saved_types()))

    def ask(self, question: str, conversation: str, access: frozenset[str] = PUBLIC) -> Reply:
        """Questions with the same conversation id can build on each other."""
        # LangGraph can send every step to an outside service. That stays off, whatever the
        # computer's settings say.
        with tracing_context(enabled=False):
            state = self._graph.invoke(
                {"asked": question},
                {"configurable": {"thread_id": conversation}, "recursion_limit": STEP_LIMIT},
                context=Reader(access),
                # Saves once, at the end, and not after every step.
                durability="exit",
            )
        return _reply(state, Reader(access))

    def _understand(self, state: State, runtime: Runtime[Reader]) -> dict[str, Any]:
        asked = state["asked"]
        if runtime.context.plain and is_emergency(asked):
            # Without the model: this answer must not wait for it, or fail with it.
            plan = Plan(question=asked, drugs=[], tools=[Tool.LABELS], kind=Kind.EMERGENCY)
            return {"plan": plan}
        with trace.step("understand"):
            return {"plan": understand(asked, state.get("history", []), self._model)}

    def _find_names(self, state: State) -> dict[str, Any]:
        said = " ".join([*state.get("history", []), state["asked"]])
        found = (self._names.find(name, said) for name in state["plan"].drugs[:MAX_DRUGS])
        # Zocor and simvastatin are one drug.
        drugs = {drug.ingredients: drug for drug in reversed([d for d in found if d])}
        return {"drugs": tuple(reversed(drugs.values()))}

    def _ask_labels(self, state: State, runtime: Runtime[Reader]) -> dict[str, Any]:
        plan, drugs = state["plan"], state["drugs"]
        meanings = [drug.meaning for drug in drugs if drug.meaning]
        question = plan.question + (f" ({'; '.join(meanings)})" if meanings else "")
        with trace.step("search labels", "RETRIEVER"):
            passages = find_passages(self._search, question, plan, drugs)
        if Tool.INTERACTIONS in plan.tools:
            # Labels often open with studies that found no effect. The danger must not come last.
            question += RISK_FIRST
        instructions = PLAIN_INSTRUCTIONS if runtime.context.plain else INSTRUCTIONS
        found = answer(question, passages, self._model, instructions)
        return {"labels": LabelAnswer(found, tuple(passages))}

    def _check_recalls(self, state: State, runtime: Runtime[Reader]) -> dict[str, Any]:
        def check(drug: Drug) -> Checked:
            found = self._fda.recalls(drug.names or (drug.asked,), drug.ingredients)
            text = replies.recalls_text(drug, found)
            source = replies.source("Recall records", found.updated, found.url)
            if not runtime.context.plain:
                return Checked(text, source)
            record = _record("FDA recall records", found.updated, text, found.url)
            plain = replies.plain_recalls_text(drug, found)
            return Checked(plain, source, record if found.total else None)

        with trace.step("recalls", "TOOL"):
            return {"recalls": _for_each(state["drugs"], "recalls", check)}

    def _check_reports(self, state: State, runtime: Runtime[Reader]) -> dict[str, Any]:
        def check(drug: Drug) -> Checked:
            found = self._fda.reports(drug.names or (drug.asked,), drug.ingredients)
            text = replies.reports_text(drug, found)
            source = replies.source("Side effect reports", found.updated, found.url)
            if not runtime.context.plain:
                return Checked(text, source)
            record = _record("Side effect reports to the FDA", found.updated, text, found.url)
            plain = replies.plain_reports_text(drug, found)
            return Checked(plain, source, record if found.total else None)

        with trace.step("reports", "TOOL"):
            return {"reports": _for_each(state["drugs"], "side effect reports", check)}

    def _read_manual(self, state: State, runtime: Runtime[Reader]) -> dict[str, Any]:
        access = runtime.context.access & STAFF_ONLY
        if not access:
            return {"manual": None}
        question = state["plan"].question
        with trace.step("search manual", "RETRIEVER"):
            # The database gets the reader's own access, so it would refuse anyone else too.
            passages = tuple(self._search.find(question, access=access))
        found = answer(question, passages, self._model, MANUAL_INSTRUCTIONS, MANUAL_MIN_SCORE)
        return {"manual": LabelAnswer(found, passages)}


def _can_answer(state: State, runtime: Runtime[Reader]) -> str:
    """An emergency or a personal decision needs a person, not a search."""
    facts = state["plan"].kind is Kind.FACTS
    return "names" if facts or not runtime.context.plain else "reply"


def _where_to_look(state: State) -> list[str]:
    tools = state["plan"].tools
    nodes = [tool.value for tool in (Tool.RECALLS, Tool.REPORTS) if tool in tools]
    return ["labels", *nodes] if {Tool.LABELS, Tool.INTERACTIONS} & set(tools) else nodes


def _reply(state: dict[str, Any], reader: Reader) -> Reply:
    return Reply(
        state["plan"],
        state.get("drugs", ()),
        state.get("labels"),
        state.get("recalls", ()),
        state.get("reports", ()),
        state.get("manual"),
        reader.plain,
    )


def _remember(state: State, runtime: Runtime[Reader]) -> dict[str, Any]:
    history = [*state.get("history", []), state["plan"].question]
    message = to_message(state["asked"], _reply(dict(state), runtime.context))
    return {
        "history": history[-REMEMBERED_QUESTIONS:],
        "messages": [*state.get("messages", []), message][-SAVED_MESSAGES:],
    }


def to_message(asked: str, reply: Reply) -> Message:
    """What the person sees. An empty answer is left out when the staff manual has one."""
    if reply.plain and reply.plan.kind is not Kind.FACTS:
        return guidance(asked, reply.plan.kind)
    plan, parts = reply.plan, []
    manual = reply.manual if reply.manual and _answered(reply.manual) else None
    together = Tool.INTERACTIONS in plan.tools
    # "I don't know" about an interaction always stays, because it comes with a warning.
    if reply.labels and (_answered(reply.labels) or together or not manual):
        result = reply.labels.answer
        extra = (
            replies.interaction_notes(reply.drugs, _answered(reply.labels), plain=reply.plain)
            if together
            else []
        )
        part = text_part("labels", result, reply.labels.passages, extra)
        parts.append(plain_part(part, result, 0) if reply.plain else part)
    if reply.drugs or not manual:
        records = [_records("recalls", checked) for checked in reply.recalls]
        records += [_records("reports", checked) for checked in reply.reports]
        for part in records:
            used = sum(len(earlier.citations) for earlier in parts)
            parts.append(plain_part(part, None, used) if reply.plain else part)
    if manual:
        parts.append(text_part("manual", manual.answer, manual.passages, [MANUAL_NOTE]))
    remarks = notes(plan, [drug.meaning for drug in reply.drugs])
    if reply.manual and not manual:
        remarks.append(MANUAL_SILENT)
    return Message(
        question=asked,
        understood=plan.question if plan.question != asked else "",
        tools=plan.tools,
        notes=remarks,
        parts=parts,
        plain=reply.plain,
    )


def _records(place: Literal["recalls", "reports"], checked: Checked) -> Part:
    # Without a source, the FDA was not asked or did not answer.
    status = Status.ANSWERED if checked.source else Status.NOT_FOUND
    citations = [checked.citation] if checked.citation else []
    return Part(
        place=place, status=status, text=checked.text, source=checked.source, citations=citations
    )


def _record(label: str, updated: str, text: str, url: str) -> Citation:
    """The full FDA text behind a short one."""
    try:
        day = date.fromisoformat(updated)
    except ValueError:
        day = None
    return Citation(
        number=1, label=label, company="FDA", effective_date=day, section=label, text=text, url=url
    )


def _answered(found: LabelAnswer) -> bool:
    return found.answer.status is Status.ANSWERED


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
