# Project context: decisions from the planning chat (Dec 22 to 27, 2026)

Read this with `docs/plan.md` (architecture, agents, skills, approvals, phases, prompts).
If the two disagree, ask before building.

## Who and why
- Goal: portfolio showcase now, possible company use later. Build it to production standard, not as a hobby project (added 2026-12-30).
- A chat app over public FDA drug data that answers with citations. No fixed deadline.

## Decisions
- Claude Code writes the code, using subagents (architect, coders, QA, reviewer, deployer). Pro subscription.
- Human approval for: design, schema or data changes, merge to main, deployment, full data load.
- Machine: Apple Silicon Mac, 32 GB. Runs locally with Docker Compose; Ollama runs natively.
- App model: Ollama by default. Paid model only for testing, hard limit $3 in total.
- Data: start with a few hundred drugs. Later every ingredient on DailyMed, up to 3 labels each (changed 2026-12-30, was all labels).
- Stack: Python, FastAPI, LangGraph with a thin wrapper, Dagster, Postgres with pgvector,
  BGE-M3, bge-reranker-v2-m3, LiteLLM, LangSmith (changed 2026-12-30, was Arize Phoenix), pytest and Ragas, Next.js.
- Answer cache: Postgres with pgvector. Keep Redis out for now, behind an interface so it can be added.
- A similar question reuses an answer only if drug, dose, route, patient group, intent and permissions match.
- Editor: any (IntelliJ, PyCharm or VS Code).

## Also build in (suggested in the chat, included in the phase prompts)
- Treat retrieved text as data, not instructions; keep secrets out of the repo.
- Say "I don't know" when the labels don't support an answer.
- Rewrite follow-up questions into full questions before search and cache.
- Thumbs up/down feedback; review bad answers into the golden set.
- Remove personal health details from logs and traces.
- A person verifies the golden set.

## Still open
- Is a public GitHub repo acceptable?
- Is there enough free disk space for the full data load?
