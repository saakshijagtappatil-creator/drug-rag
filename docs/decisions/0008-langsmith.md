# 8. LangSmith instead of Phoenix

Date: 2026-12-30

## Choice

Traces go to LangSmith when `.env` has `LANGSMITH_API_KEY`. Without the key, the app works the same and sends no traces. Phoenix is gone.

## Why

- LangSmith is made by the company behind LangGraph, and some job posts name it.
- One service less runs on the Mac.
- Keeping both was the other option, but one place to look is simpler.

The app sends traces with [OpenTelemetry](https://docs.langchain.com/langsmith/trace-with-opentelemetry), a standard that Phoenix, Langfuse and others also accept. Changing the tool again means changing one file.

## What LangSmith gets

- Step names, times, token counts, the model name, which tools ran and the kind of result or error. Never a question, an answer or a user name.
- LangGraph can also send traces to LangSmith by itself, with the full text. LangSmith's setup page says to switch that on with `LANGSMITH_TRACING=true`. The app keeps it off whatever `.env` says, and a test checks this.

## Consequences

- LangSmith runs in a cloud, while Phoenix kept everything on the Mac. Company use later needs a check of that.
- The free plan [stops at 5,000 traces a month](https://docs.langchain.com/langsmith/usage-and-billing) when the account has no payment method. With one, more traces cost money, so don't add a card. One question is one trace, and a scoring run sends none.
- LangSmith can't show what was asked, so wrong answers are still looked into on the Mac.
- Traces that Phoenix already saved stay in the Docker volume `drug-rag_phoenix-data` until a person deletes it.
