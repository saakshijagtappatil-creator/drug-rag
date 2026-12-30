import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from langsmith import utils
from opentelemetry import trace as otel
from opentelemetry.sdk.trace import TracerProvider
from pydantic import SecretStr

from app import trace

type Request = tuple[str, dict[str, str], bytes]


@pytest.fixture
def received() -> Iterator[tuple[str, list[Request]]]:
    """A server on this computer that stands in for LangSmith."""
    requests: list[Request] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            headers = {name.lower(): value for name, value in self.headers.items()}
            requests.append((self.path, headers, body))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", requests
    server.shutdown()
    server.server_close()


def test_langsmith_gets_the_steps_without_text(
    received: tuple[str, list[Request]], monkeypatch: pytest.MonkeyPatch
) -> None:
    url, requests = received
    providers: list[TracerProvider] = []
    monkeypatch.setattr(otel, "set_tracer_provider", providers.append)
    trace.send_traces.__wrapped__(url, SecretStr("test-key"))
    monkeypatch.setattr(otel, "get_tracer", providers[0].get_tracer)
    with pytest.raises(ValueError), trace.step("search labels", "RETRIEVER"):
        raise ValueError("my private question")
    providers[0].shutdown()
    [(path, headers, body)] = requests
    assert path == "/otel/v1/traces"
    assert (headers["x-api-key"], headers["langsmith-project"]) == ("test-key", "drug-rag")
    assert b"search labels" in body
    assert b"private" not in body


@pytest.mark.parametrize("key", [None, SecretStr("")])
def test_without_a_key_nothing_is_sent(
    monkeypatch: pytest.MonkeyPatch, key: SecretStr | None
) -> None:
    providers: list[TracerProvider] = []
    monkeypatch.setattr(otel, "set_tracer_provider", providers.append)
    trace.send_traces.__wrapped__("http://127.0.0.1:9", key)
    assert not providers


def test_langgraph_does_not_send_text_to_langsmith(monkeypatch: pytest.MonkeyPatch) -> None:
    # What LangSmith's setup page tells people to add to .env.
    for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"):
        monkeypatch.setenv(name, "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-key")
    forget = getattr(utils.get_env_var, "cache_clear")  # noqa: B009
    forget()
    try:
        assert not utils.tracing_is_enabled()
        monkeypatch.delenv("LANGSMITH_TRACING_V2")
        forget()
        assert utils.tracing_is_enabled()  # so the check above can fail
    finally:
        forget()
