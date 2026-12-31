"""Sends traces to Phoenix: which steps ran, how long they took and how many tokens they used.

Only the facts in ALLOWED can be sent. Questions, answers and error messages never can.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

KIND = "openinference.span.kind"
MODEL = "llm.model_name"
PROMPT_TOKENS = "llm.token_count.prompt"
ANSWER_TOKENS = "llm.token_count.completion"
TOOLS = "drugrag.tools"
RESULT = "drugrag.result"
ALLOWED = frozenset({KIND, MODEL, PROMPT_TOKENS, ANSWER_TOKENS, TOOLS, RESULT})

type Fact = str | int | list[str]


class Span:
    def __init__(self, span: trace.Span) -> None:
        self._span = span

    def add(self, facts: dict[str, Fact]) -> None:
        if refused := facts.keys() - ALLOWED:
            raise ValueError(f"Traces may not hold: {', '.join(sorted(refused))}")
        self._span.set_attributes(facts)


@contextmanager
def step(name: str, kind: str = "CHAIN") -> Iterator[Span]:
    # An error message can quote the question, so only the kind of error is sent.
    with trace.get_tracer("drug-rag").start_as_current_span(
        name, record_exception=False, set_status_on_exception=False
    ) as span:
        wrapped = Span(span)
        wrapped.add({KIND: kind})
        try:
            yield wrapped
        except Exception as error:
            span.set_status(trace.StatusCode.ERROR, type(error).__name__)
            raise


@lru_cache
def send_traces(phoenix_url: str) -> None:
    """Without this call, nothing is sent anywhere."""
    provider = TracerProvider(
        resource=Resource({"service.name": "drug-rag", "openinference.project.name": "drug-rag"})
    )
    exporter = OTLPSpanExporter(endpoint=f"{phoenix_url}/v1/traces", timeout=2)
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    # The app works without Phoenix, so a missing one is not worth a page of errors.
    logging.getLogger("opentelemetry").setLevel(logging.CRITICAL)
