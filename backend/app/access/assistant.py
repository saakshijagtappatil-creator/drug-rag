"""The one way to ask a question or open a conversation. Every permission is checked here.

A conversation that isn't yours looks the same as one that doesn't exist.
"""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cached_property
from uuid import UUID, uuid4

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.encrypted import EncryptedSerializer
from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool
from sqlalchemy import ColumnElement, Engine, and_, delete, func, insert, select, text, update

from app import trace
from app.access.activity import Action, record
from app.access.users import User
from app.agent.graph import Agent, saved_types, to_message
from app.agent.message import Message
from app.answers.gateway import ModelError
from app.db.models import Thread

KEEP_FOR = timedelta(days=30)

type Saver = PostgresSaver


class NotFound(Exception):
    """There is no such conversation, or it belongs to someone else."""


@dataclass(frozen=True)
class Conversation:
    id: UUID
    last_used_at: datetime
    first_question: str


def open_saver(engine: Engine, key: str) -> Saver:
    """Saves conversations in Postgres, encrypted with AES."""
    try:
        secret = bytes.fromhex(key)
    except ValueError:
        secret = b""
    if len(secret) != 32:
        raise ValueError("CONVERSATION_KEY must have 64 characters, 0 to 9 and a to f.")
    address = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    pool: ConnectionPool[Connection[DictRow]] = ConnectionPool(
        address,
        min_size=1,
        max_size=4,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        open=True,
        name="conversations",
    )
    return PostgresSaver(
        pool, serde=EncryptedSerializer.from_pycryptodome_aes(saved_types(), key=secret)
    )


class Assistant:
    def __init__(self, engine: Engine, saver: Saver, build: Callable[[Saver], Agent]) -> None:
        self._engine = engine
        self._saver = saver
        self._build = build
        # The models share one GPU, so questions wait their turn.
        self._turn = threading.Lock()

    @cached_property
    def _agent(self) -> Agent:
        """Loading the search models takes a while, so only when they are needed."""
        return self._build(self._saver)

    def ask(
        self, user: User, question: str, conversation: UUID | None = None
    ) -> tuple[UUID, Message]:
        started = time.monotonic()
        thread = conversation or self._start(user)
        if conversation:
            self._check(user, conversation)
        tools: list[str] = []
        result = "failed"
        try:
            with trace.step("question", "AGENT") as span:
                with self._turn:
                    reply = self._agent.ask(question, str(thread), user.role.access)
                    # Older states of the conversation repeat the same text.
                    self._saver.prune([str(thread)])
                message = to_message(question, reply)
                tools = [tool.value for tool in message.tools]
                result = _result(message)
                span.add({trace.TOOLS: tools, trace.RESULT: result})
        except ModelError as error:
            if error.about_answer:
                result = "no answer"
            raise
        finally:
            took = round(1000 * (time.monotonic() - started))
            if result == "failed" and not conversation:
                self._remove(thread)
            record(
                self._engine,
                Action.QUESTION,
                user.id,
                tools=tools,
                result=result,
                milliseconds=took,
            )
        if not self._touch(user, thread):
            # Deleted while the answer was being written.
            self._saver.delete_thread(str(thread))
        return thread, message

    def conversations(self, user: User) -> list[Conversation]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(Thread.id, Thread.last_used_at)
                .where(_belongs_to(user))
                .order_by(Thread.last_used_at.desc())
            ).all()
        found = [(row, self._messages(row.id)) for row in rows]
        return [
            Conversation(r.id, r.last_used_at, saved[0].question) for r, saved in found if saved
        ]

    def open(self, user: User, conversation: UUID) -> list[Message]:
        self._check(user, conversation)
        return self._messages(conversation)

    def delete(self, user: User, conversation: UUID) -> None:
        self._check(user, conversation)
        self._remove(conversation)
        record(self._engine, Action.DELETE, user.id)

    def delete_old(self) -> None:
        """Removes conversations that nobody used for 30 days. Until then they can't be opened."""
        with self._engine.begin() as connection:
            connection.execute(delete(Thread).where(Thread.last_used_at < func.now() - KEEP_FOR))
            # Also what a crash left behind. The owner's row is always there first.
            without_owner = connection.scalars(
                text(
                    "SELECT DISTINCT thread_id FROM checkpoints"
                    " WHERE NOT EXISTS (SELECT FROM threads WHERE threads.id::text = thread_id)"
                )
            ).all()
        self._saver.prune(list(without_owner), strategy="delete")

    def _messages(self, conversation: UUID) -> list[Message]:
        return read_messages(self._saver, conversation)

    def _start(self, user: User) -> UUID:
        thread = uuid4()
        with self._engine.begin() as connection:
            connection.execute(
                insert(Thread).values(id=thread, user_id=user.id, role=user.role.value)
            )
        return thread

    def _check(self, user: User, conversation: UUID) -> None:
        with self._engine.connect() as connection:
            if not connection.scalar(
                select(Thread.id).where(Thread.id == conversation, _belongs_to(user))
            ):
                raise NotFound

    def _touch(self, user: User, conversation: UUID) -> bool:
        with self._engine.begin() as connection:
            return bool(
                connection.execute(
                    update(Thread)
                    .where(Thread.id == conversation, _belongs_to(user))
                    .values(last_used_at=func.now())
                ).rowcount
            )

    def _remove(self, conversation: UUID) -> None:
        with self._engine.begin() as connection:
            connection.execute(delete(Thread).where(Thread.id == conversation))
        self._saver.delete_thread(str(conversation))


def read_messages(saver: Saver, conversation: UUID) -> list[Message]:
    """Reads the saved state itself, so listing conversations doesn't load the search models."""
    saved = saver.get_tuple({"configurable": {"thread_id": str(conversation), "checkpoint_ns": ""}})
    return list(saved.checkpoint["channel_values"].get("messages", [])) if saved else []


def _belongs_to(user: User) -> ColumnElement[bool]:
    return and_(
        Thread.user_id == user.id,
        # Someone who lost the pharmacist role must not read old answers from the staff manual.
        Thread.role == user.role.value,
        Thread.last_used_at >= func.now() - KEEP_FOR,
    )


def _result(message: Message) -> str:
    return ", ".join(f"{part.place}: {part.status}" for part in message.parts)
