"""The API: login, questions and saved conversations.

Who is asking always comes from the login token. A request can't name a user or a role.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from functools import lru_cache
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.access.activity import Action, record
from app.access.assistant import Assistant, Busy, NotFound
from app.access.build import build_assistant
from app.access.users import (
    MAX_PASSWORD,
    Logins,
    TooManyTries,
    User,
    end_session,
    start_session,
    user_of,
)
from app.agent.message import Message
from app.answers.gateway import ModelError
from app.db.session import get_engine


class Health(BaseModel):
    status: Literal["ok"] = "ok"


class Body(BaseModel):
    # An unknown field, such as a role, is refused instead of ignored.
    model_config = ConfigDict(extra="forbid")


class LoginBody(Body):
    name: str = Field(max_length=100)
    password: SecretStr = Field(max_length=MAX_PASSWORD)
    employee_id: str | None = Field(default=None, max_length=20)


class QuestionBody(Body):
    question: str = Field(min_length=1, max_length=2000, pattern=r"\S")
    conversation: UUID | None = None


class Me(BaseModel):
    name: str
    role: str


class LoggedIn(Me):
    token: str


class Answered(BaseModel):
    conversation: UUID
    message: Message


class SavedConversation(BaseModel):
    id: UUID
    last_used_at: datetime
    first_question: str


@lru_cache
def get_logins() -> Logins:
    return Logins(get_engine())


@lru_cache
def get_assistant() -> Assistant:
    return build_assistant()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    get_assistant()  # Stops here, with the reason, when a setting is missing.
    yield


app = FastAPI(title="drug-rag", lifespan=lifespan)
bearer = HTTPBearer(auto_error=False)
Token = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


def current_user(token: Token) -> User:
    user = user_of(get_engine(), token.credentials) if token else None
    if not user:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Please log in.", {"WWW-Authenticate": "Bearer"}
        )
    return user


CurrentUser = Annotated[User, Depends(current_user)]
CurrentAssistant = Annotated[Assistant, Depends(get_assistant)]


@app.exception_handler(RequestValidationError)
def invalid(_: Request, error: RequestValidationError) -> JSONResponse:
    """The standard reply repeats what was sent, which can be a password."""
    problems = [{"where": item["loc"], "problem": item["type"]} for item in error.errors()]
    return JSONResponse({"detail": problems}, status.HTTP_422_UNPROCESSABLE_CONTENT)


@app.exception_handler(NotFound)
def not_found(_: Request, __: NotFound) -> JSONResponse:
    return JSONResponse({"detail": "Not found."}, status.HTTP_404_NOT_FOUND)


@app.exception_handler(Busy)
def busy(_: Request, error: Busy) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status.HTTP_429_TOO_MANY_REQUESTS)


@app.exception_handler(ModelError)
def model_failed(_: Request, error: ModelError) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status.HTTP_503_SERVICE_UNAVAILABLE)


@app.get("/health")
def health() -> Health:
    """Says that the API process is running. It does not check other services."""
    return Health()


@app.post("/login")
def login(body: LoginBody, logins: Annotated[Logins, Depends(get_logins)]) -> LoggedIn:
    engine = get_engine()
    try:
        user = logins.check(body.name, body.password.get_secret_value(), body.employee_id)
    except TooManyTries:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed logins. Try again in 15 minutes."
        ) from None
    token = start_session(engine, user) if user else None
    record(engine, Action.LOGIN if token else Action.LOGIN_FAILED, user.id if user else None)
    if not user or not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "The login details are wrong.")
    return LoggedIn(name=user.name, role=user.role, token=token)


@app.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(user: CurrentUser, token: Token) -> None:
    if token:
        end_session(get_engine(), token.credentials)
    record(get_engine(), Action.LOGOUT, user.id)


@app.get("/me")
def me(user: CurrentUser) -> Me:
    return Me(name=user.name, role=user.role)


@app.post("/questions")
def ask(body: QuestionBody, user: CurrentUser, assistant: CurrentAssistant) -> Answered:
    conversation, message = assistant.ask(user, body.question.strip(), body.conversation)
    return Answered(conversation=conversation, message=message)


@app.get("/conversations")
def conversations(user: CurrentUser, assistant: CurrentAssistant) -> list[SavedConversation]:
    return [
        SavedConversation(id=c.id, last_used_at=c.last_used_at, first_question=c.first_question)
        for c in assistant.conversations(user)
    ]


@app.get("/conversations/{conversation}")
def open_conversation(
    conversation: UUID, user: CurrentUser, assistant: CurrentAssistant
) -> list[Message]:
    return assistant.open(user, conversation)


@app.delete("/conversations/{conversation}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(conversation: UUID, user: CurrentUser, assistant: CurrentAssistant) -> None:
    assistant.delete(user, conversation)
