"""Puts the real parts together, for the API and the terminal."""

from sqlalchemy.exc import ProgrammingError

from app import trace
from app.access.assistant import Assistant, Saver, open_saver
from app.agent.drugs import DrugNames
from app.agent.graph import Agent
from app.agent.openfda import OpenFda
from app.answers.gateway import ChatModel, open_model
from app.config import get_settings
from app.db.session import get_engine
from app.ingest.embedding import BgeM3
from app.search.hybrid import Search
from app.search.rerank import BgeReranker


def build_agent(model: ChatModel, saver: Saver | None = None) -> Agent:
    key = get_settings().openfda_api_key
    fda = OpenFda(key.get_secret_value() if key else None)
    engine = get_engine()
    search = Search(engine, BgeM3(), BgeReranker())
    return Agent(model, search, DrugNames(engine, fda), fda, saver)


def build_assistant() -> Assistant:
    settings = get_settings()
    if not settings.conversation_key:
        raise ValueError("Add CONVERSATION_KEY to .env. See .env.example.")
    engine = get_engine()
    model = open_model(settings, engine)
    trace.send_traces(settings.langsmith_endpoint, settings.langsmith_api_key)
    saver = open_saver(engine, settings.conversation_key.get_secret_value())
    assistant = Assistant(engine, saver, lambda saver: build_agent(model, saver))
    try:
        assistant.delete_old()
    except ProgrammingError:
        raise ValueError("The database tables are not up to date. Run: make migrate") from None
    return assistant
