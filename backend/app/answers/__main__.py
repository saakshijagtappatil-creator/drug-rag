"""Ask questions in the terminal: `make ask`."""

from uuid import uuid4

from app.agent import replies
from app.agent.drugs import DrugNames
from app.agent.graph import Agent, LabelAnswer, Reply
from app.agent.openfda import OpenFda
from app.agent.understand import MAX_DRUGS, Tool
from app.answers.answer import Status
from app.answers.ollama import ChatModel, ModelError, Ollama
from app.config import get_settings
from app.db.session import get_engine
from app.ingest.embedding import BgeM3
from app.search.hybrid import Passage, Search
from app.search.rerank import BgeReranker

FOOTER = (
    "From FDA data. This is not medical advice: ask a doctor or pharmacist.\n"
    "In an emergency, call your local emergency number (911 in the US)."
)


def build_agent(model: ChatModel) -> Agent:
    key = get_settings().openfda_api_key
    fda = OpenFda(key.get_secret_value() if key else None)
    engine = get_engine()
    return Agent(model, Search(engine, BgeM3(), BgeReranker()), DrugNames(engine, fda), fda)


def describe(number: int, passage: Passage) -> str:
    return (
        f"[{number}] {passage.label} ({passage.company}), {passage.effective_date}\n"
        f"    {passage.section}\n"
        f"    {passage.source_url}"
    )


def show(asked: str, reply: Reply) -> str:
    parts = []
    if reply.plan.question != asked:
        parts.append(f"I understood: {reply.plan.question}")
    parts.append(f"Looked in: {', '.join(reply.plan.tools)}")
    parts += [f"{drug.meaning}." for drug in reply.drugs if drug.meaning]
    if len(reply.plan.drugs) > MAX_DRUGS:
        parts.append(f"I can check {MAX_DRUGS} drugs at a time, so I left out the others.")
    if reply.labels:
        parts.append(_show_labels(reply, reply.labels))
    parts += [
        f"{checked.text}\n\nSource: {checked.source}" if checked.source else checked.text
        for checked in [*reply.recalls, *reply.reports]
    ]
    return "\n\n".join([*parts, FOOTER])


def _show_labels(reply: Reply, labels: LabelAnswer) -> str:
    result, passages = labels.answer, labels.passages
    parts = [result.text]
    if Tool.INTERACTIONS in reply.plan.tools:
        parts += replies.interaction_notes(reply.drugs, result.status is Status.ANSWERED)
    if result.status is Status.ANSWERED:
        cited = sorted({number for claim in result.claims for number in claim.passages})
        parts.append("\n".join(describe(number, passages[number - 1]) for number in cited))
    elif result.status is Status.REJECTED:
        parts.append(f"Why: {result.reason}")
    return "\n\n".join(parts)


def main() -> None:
    settings = get_settings()
    print("Loading the search models...")
    model = Ollama(settings.answer_model, settings.ollama_url)
    agent = build_agent(model)
    conversation = str(uuid4())
    print(
        f"Answers come from {model.name}. You can ask follow-up questions.\n"
        'Type "new" to start over. Press Enter on an empty line to stop.'
    )
    while question := _read():
        if question.casefold() == "new":
            conversation = str(uuid4())
            print("Started over.")
            continue
        try:
            print(f"\n{show(question, agent.ask(question, conversation))}")
        except ModelError as error:
            print(error)


def _read() -> str:
    try:
        return input("\nQuestion: ").strip()
    except EOFError:
        return ""


if __name__ == "__main__":
    main()
