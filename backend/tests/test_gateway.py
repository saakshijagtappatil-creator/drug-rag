import json
import threading
from collections.abc import Iterator
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest
from sqlalchemy import Engine, func, insert, select

from app.answers import gateway
from app.answers.gateway import (
    CONTEXT_TOKENS,
    PAID_LIMIT,
    ModelError,
    Ollama,
    PaidModel,
    open_model,
)
from app.config import Settings
from app.db.models import ModelSpend

PAID = "openrouter/test/writer"
REPLY = {
    "model": "some-model",
    "created_at": "2026-01-01T00:00:00Z",
    "message": {"role": "assistant", "content": '{"a": 1}'},
    "done": True,
    "done_reason": "stop",
    "prompt_eval_count": 10,
    "eval_count": 5,
}


class FakeOllama:
    def __init__(self) -> None:
        self.status = 200
        self.fails_once = False
        self.reply: dict[str, Any] = {}
        self.sent: list[dict[str, Any]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["content-length"]))
                if self.path != "/api/show":  # LiteLLM asks what the model can do.
                    fake.sent.append(json.loads(body))
                if fake.fails_once and self.path != "/api/show":
                    fake.fails_once, status = False, 500
                else:
                    status = fake.status
                answer = json.dumps({**REPLY, **fake.reply}).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, *_: object) -> None: ...

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"


@pytest.fixture
def fake() -> Iterator[FakeOllama]:
    ollama = FakeOllama()
    threading.Thread(target=ollama.server.serve_forever, daemon=True).start()
    yield ollama
    ollama.server.shutdown()
    ollama.server.server_close()


def test_ollama_gets_a_fixed_temperature_enough_room_and_the_shape(fake: FakeOllama) -> None:
    schema = {"type": "object", "properties": {"a": {"type": "integer"}}}
    assert Ollama("some-model", fake.url).ask("system", "user", schema) == '{"a": 1}'
    [sent] = fake.sent
    assert sent["model"] == "some-model"
    assert sent["options"] == {
        "temperature": 0,
        "seed": 0,
        "num_ctx": CONTEXT_TOKENS,
        "num_predict": 2048,
    }
    assert sent["format"] == schema
    assert (sent["think"], sent["stream"]) == (False, False)
    assert [(m["role"], m["content"]) for m in sent["messages"]] == [
        ("system", "system"),
        ("user", "user"),
    ]


@pytest.mark.parametrize(
    ("status", "body", "message", "about_answer"),
    [
        (404, {}, "ollama pull some-model", False),
        (500, {}, "error 500", False),
        (200, {"done_reason": "length"}, "ran out of room", True),
        (200, {"prompt_eval_count": CONTEXT_TOKENS}, "too long", True),
    ],
)
def test_ollama_problems_are_explained(
    fake: FakeOllama, status: int, body: dict[str, Any], message: str, about_answer: bool
) -> None:
    fake.status, fake.reply = status, body
    with pytest.raises(ModelError, match=message) as caught:
        Ollama("some-model", fake.url, pause=0).ask("", "", {})
    # Only a failure of Ollama itself is worth a second try.
    assert len(fake.sent) == (2 if status == 500 else 1)
    assert caught.value.about_answer is about_answer


def test_a_short_failure_of_ollama_is_tried_again(fake: FakeOllama) -> None:
    fake.fails_once = True
    assert Ollama("some-model", fake.url, pause=0).ask("system", "user", {}) == '{"a": 1}'
    assert len(fake.sent) == 2


def test_says_when_ollama_is_not_running() -> None:
    model = Ollama("some-model", "http://127.0.0.1:1")
    with pytest.raises(ModelError, match="not running"):
        model.ask("", "", {})
    with pytest.raises(ModelError, match="not running"):
        model.load()


def test_loading_uses_the_same_size_as_asking(fake: FakeOllama) -> None:
    model = Ollama("some-model", fake.url)
    model.load()
    model.unload()
    assert fake.sent[0]["options"] == {"num_ctx": CONTEXT_TOKENS}
    assert fake.sent[1]["keep_alive"] == 0


# Paid models. Nothing here calls a real one.


class FakeLiteLlm:
    def __init__(self, cost: float | None = None, fails: bool = False) -> None:
        price = {"input_cost_per_token": 1e-6, "output_cost_per_token": 1e-5}
        self.model_cost = {PAID: price}
        self.cost, self.fails, self.calls = cost, fails, 0
        self.options: dict[str, Any] = {}

    def completion(self, **options: Any) -> Any:
        from litellm.types.utils import ModelResponse

        self.calls += 1
        self.options = options
        if self.fails:
            raise RuntimeError("the question itself")
        usage = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}
        if self.cost is not None:
            usage["cost"] = self.cost  # type: ignore[assignment]
        return ModelResponse(
            choices=[{"message": {"role": "assistant", "content": "{}"}, "finish_reason": "stop"}],
            usage=usage,
        )


def use(monkeypatch: pytest.MonkeyPatch, fake: FakeLiteLlm) -> FakeLiteLlm:
    monkeypatch.setattr(gateway, "_litellm", lambda: fake)
    return fake


def spent(engine: Engine) -> Decimal:
    with engine.connect() as connection:
        return connection.scalar(select(func.sum(ModelSpend.dollars))) or Decimal(0)


def test_a_paid_call_is_written_down(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = use(monkeypatch, FakeLiteLlm())
    assert PaidModel(PAID, "key", engine).ask("s", "u", {}) == "{}"
    assert spent(engine) == Decimal("0.0002")
    assert fake.options["max_retries"] == 0
    use(monkeypatch, FakeLiteLlm(cost=0.5))
    PaidModel(PAID, "key", engine).ask("s", "u", {})
    assert spent(engine) == Decimal("0.5002")


def test_the_limit_stops_a_call_before_it_is_made(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = use(monkeypatch, FakeLiteLlm())
    with engine.begin() as connection:
        connection.execute(
            insert(ModelSpend).values(model="x", dollars=PAID_LIMIT - Decimal(".02"))
        )
    with pytest.raises(ModelError, match=r"\$3 limit"):
        PaidModel(PAID, "key", engine).ask("s", "u", {})
    assert fake.calls == 0
    assert spent(engine) == Decimal("2.98")


def test_a_failed_call_counts_in_full(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    use(monkeypatch, FakeLiteLlm(fails=True))
    with pytest.raises(ModelError) as caught:
        PaidModel(PAID, "key", engine).ask("s", "u", {})
    assert "the question itself" not in str(caught.value)
    assert spent(engine) > Decimal("0.02")


def test_a_model_without_a_price_is_refused(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = use(monkeypatch, FakeLiteLlm())
    with pytest.raises(ModelError, match="price"):
        PaidModel("openrouter/test/unknown", "key", engine).ask("s", "u", {})
    assert fake.calls == 0


def test_paid_models_are_off_by_default(engine: Engine) -> None:
    def settings(**values: Any) -> Settings:
        return Settings(_env_file=None, openrouter_api_key="key", **values)

    assert isinstance(open_model(settings(), engine), Ollama)
    with pytest.raises(ModelError, match="switched off"):
        open_model(settings(answer_model=PAID), engine)
    assert isinstance(open_model(settings(answer_model=PAID, paid_models=True), engine), PaidModel)
