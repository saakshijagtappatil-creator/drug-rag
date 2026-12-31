"""Every model call goes through here, and from here through LiteLLM.

A model in Ollama is free. A paid model needs PAID_MODELS=true, a key and room under the limit.
Nothing switches to a paid model by itself.
"""

import os
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

import httpx
from sqlalchemy import Engine, func, insert, select, update

from app import trace
from app.config import Settings
from app.db.models import ModelSpend

# For the whole project, forever. Raising it needs the person's approval, not a setting.
PAID_LIMIT = Decimal("3")
PAID_PREFIX = "openrouter/"

# Room for the instructions, six long passages and the answer. Ollama cuts a longer prompt
# without saying so, which could remove a warning.
CONTEXT_TOKENS = 16_384


class ModelError(Exception):
    """The model could not answer. The message is safe to show.

    about_answer is true when only this answer failed, and false when the model can't be used.
    """

    def __init__(self, message: str, *, about_answer: bool = False) -> None:
        super().__init__(message)
        self.about_answer = about_answer


class ChatModel(Protocol):
    @property
    def name(self) -> str: ...

    def ask(self, system: str, user: str, schema: dict[str, Any]) -> str:
        """The reply, as JSON that should fit the schema."""
        ...


def _litellm() -> Any:
    """LiteLLM takes seconds to import, so only when a model is used."""
    # Otherwise it downloads its price list at every start.
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    import litellm

    litellm.suppress_debug_info = True
    litellm.turn_off_message_logging = True
    return litellm


@dataclass(frozen=True)
class _Reply:
    text: str
    ran_out: bool
    prompt_tokens: int
    raw: Any


def _complete(model: str, system: str, user: str, schema: dict[str, Any], **options: Any) -> _Reply:
    with trace.step("model", "LLM") as span:
        span.add({trace.MODEL: model})
        reply = _litellm().completion(
            model=model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "reply", "schema": schema},
            },
            temperature=0,
            seed=0,
            # The first question also loads the model, which can take a minute or more.
            timeout=httpx.Timeout(600, connect=5),
            # A second try could be paid for twice.
            max_retries=0,
            **options,
        )
        span.add(
            {
                trace.PROMPT_TOKENS: reply.usage.prompt_tokens,
                trace.ANSWER_TOKENS: reply.usage.completion_tokens,
            }
        )
    [choice] = reply.choices
    return _Reply(
        choice.message.content or "",
        choice.finish_reason == "length",
        reply.usage.prompt_tokens,
        reply,
    )


class Ollama:
    """A model that runs in Ollama on this computer."""

    def __init__(self, name: str, url: str, *, max_tokens: int = 2048, pause: float = 2) -> None:
        self.name = name
        self._url = url
        self._max_tokens = max_tokens
        self._pause = pause

    def ask(self, system: str, user: str, schema: dict[str, Any]) -> str:
        try:
            reply = self._chat(system, user, schema)
        except Exception as error:
            if not _is_server_error(error):
                raise self._explain(error) from None
            # Ollama sometimes fails for a moment and then works again. This costs nothing.
            time.sleep(self._pause)
            try:
                reply = self._chat(system, user, schema)
            except Exception as again:
                raise self._explain(again) from None
        if reply.ran_out:
            raise ModelError(f"{self.name} ran out of room before it finished.", about_answer=True)
        if reply.prompt_tokens + self._max_tokens > CONTEXT_TOKENS:
            raise ModelError(
                f"The question and passages are too long for {self.name}.", about_answer=True
            )
        return reply.text

    def _chat(self, system: str, user: str, schema: dict[str, Any]) -> _Reply:
        return _complete(
            f"ollama_chat/{self.name}",
            system,
            user,
            schema,
            api_base=self._url,
            think=False,
            num_ctx=CONTEXT_TOKENS,
            num_predict=self._max_tokens,
        )

    def load(self) -> None:
        # The same size as in ask, or Ollama loads the model a second time.
        self._manage({"options": {"num_ctx": CONTEXT_TOKENS}})

    def unload(self) -> None:
        """Frees the memory, so another model fits."""
        self._manage({"keep_alive": 0})

    def _manage(self, body: dict[str, Any]) -> None:
        """Loading and unloading are Ollama's own. No text is sent."""
        try:
            httpx.post(
                f"{self._url}/api/generate",
                json={"model": self.name, "stream": False, **body},
                timeout=httpx.Timeout(600, connect=5),
            ).raise_for_status()
        except httpx.HTTPError as error:
            raise self._explain(error) from None

    def _explain(self, error: Exception) -> ModelError:
        causes = _causes(error)
        if any(isinstance(cause, httpx.ConnectError) for cause in causes):
            return ModelError("Ollama is not running. Open the Ollama app and try again.")
        for cause in causes:
            if isinstance(cause, httpx.HTTPStatusError):
                status = cause.response.status_code
                if status == httpx.codes.NOT_FOUND:
                    return ModelError(
                        f"{self.name} is not downloaded. Run: ollama pull {self.name}"
                    )
                return ModelError(f"Ollama returned error {status} for {self.name}.")
        return ModelError(f"{self.name} did not reply ({type(error).__name__}).")


def _is_server_error(error: Exception) -> bool:
    return any(
        isinstance(cause, httpx.HTTPStatusError) and cause.response.is_server_error
        for cause in _causes(error)
    )


def _causes(error: BaseException) -> list[BaseException]:
    causes: list[BaseException] = []
    step: BaseException | None = error
    while step and step not in causes:
        causes.append(step)
        step = step.__cause__ or step.__context__
    return causes


class PaidModel:
    """A model behind OpenRouter. The question leaves this computer."""

    def __init__(self, name: str, key: str, engine: Engine, *, max_tokens: int = 2048) -> None:
        self.name = name
        self._key = key
        self._engine = engine
        self._max_tokens = max_tokens

    def ask(self, system: str, user: str, schema: dict[str, Any]) -> str:
        price_in, price_out = self._prices()
        # A token is at least one byte, so this can only be too high.
        longest = len(f"{system}{user}{schema}".encode()) + 500
        entry = self._reserve(longest * price_in + self._max_tokens * price_out)
        try:
            reply = _complete(
                self.name, system, user, schema, api_key=self._key, max_tokens=self._max_tokens
            )
        except Exception as error:
            # It may have cost something, so the highest possible cost stays on the books.
            raise ModelError(f"{self.name} did not reply ({type(error).__name__}).") from None
        usage = reply.raw.usage
        cost = usage.prompt_tokens * price_in + usage.completion_tokens * price_out
        told = getattr(usage, "cost", None)
        with self._engine.begin() as connection:
            connection.execute(
                update(ModelSpend)
                .where(ModelSpend.id == entry)
                .values(dollars=max(cost, Decimal(str(told or 0))))
            )
        if reply.ran_out:
            raise ModelError(f"{self.name} ran out of room before it finished.", about_answer=True)
        return reply.text

    def _prices(self) -> tuple[Decimal, Decimal]:
        prices = _litellm().model_cost.get(self.name, {})
        found = [prices.get(f"{side}_cost_per_token") for side in ("input", "output")]
        if not all(found):
            raise ModelError(f"The price of {self.name} is not known, so it isn't used.")
        return Decimal(str(found[0])), Decimal(str(found[1]))

    def _reserve(self, dollars: Decimal) -> int:
        with self._engine.begin() as connection:
            # One at a time, or two calls could both take the last cents.
            connection.execute(select(func.pg_advisory_xact_lock(func.hashtext("model_spend"))))
            spent = connection.scalar(select(func.sum(ModelSpend.dollars))) or Decimal(0)
            if spent + dollars > PAID_LIMIT:
                raise ModelError(
                    f"This call could pass the ${PAID_LIMIT} limit for paid models. "
                    f"${spent:.2f} is used."
                )
            entry: int | None = connection.scalar(
                insert(ModelSpend).values(model=self.name, dollars=dollars).returning(ModelSpend.id)
            )
        assert entry is not None  # noqa: S101
        return entry


def open_model(settings: Settings, engine: Engine) -> Ollama | PaidModel:
    name = settings.answer_model
    if not name.startswith(PAID_PREFIX):
        return Ollama(name, settings.ollama_url)
    if not settings.paid_models or not settings.openrouter_api_key:
        raise ModelError(f"{name} is a paid model, and paid models are switched off.")
    return PaidModel(name, settings.openrouter_api_key.get_secret_value(), engine)
