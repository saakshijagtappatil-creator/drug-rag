"""The activity log: who did what and when. It never holds a question, an answer or a name typed."""

import enum
import logging
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Engine, insert
from sqlalchemy.exc import SQLAlchemyError

from app.db.models import Activity

log = logging.getLogger(__name__)


class Action(enum.StrEnum):
    LOGIN = "login"
    LOGIN_FAILED = "login failed"
    LOGOUT = "logout"
    QUESTION = "question"
    DELETE = "delete conversation"


def record(
    engine: Engine,
    action: Action,
    user_id: UUID | None,
    *,
    tools: Sequence[str] = (),
    result: str = "",
    milliseconds: int | None = None,
) -> None:
    values = {
        "action": action.value,
        "user_id": user_id,
        "tools": list(tools),
        "result": result,
        "milliseconds": milliseconds,
    }
    try:
        with engine.begin() as connection:
            connection.execute(insert(Activity).values(**values))
    except SQLAlchemyError as error:
        # Only the kind of error: its message can hold values.
        log.error("The activity log could not be written (%s).", type(error).__name__)
        raise
