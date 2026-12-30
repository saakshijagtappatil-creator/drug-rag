# drug-rag

Chat app that answers drug questions from public FDA label data, with citations. Hybrid search, LangGraph agent, role-based access and evals.

> This is a portfolio project. It does not give medical advice.

**Status:** phase 3 of 7, the agent. You can ask questions and follow-up questions in the terminal, about drug labels, recalls and reported side effects. The latest [scores](docs/evals/agent-2.md): the agent looked in the right place for 49 of 50 test questions, and had the right facts for all 68 that the labels can answer. The chat page comes later. See the [plan](docs/plan.md) and [decisions](docs/decisions/).

## Run it on a Mac

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) and [Homebrew](https://brew.sh).

```bash
brew install uv node@22 gitleaks
brew link --overwrite node@22   # only if another Node version is active
make setup
cp .env.example .env
```

Open `.env` and set `POSTGRES_PASSWORD` to a long password of your own. The other keys can wait. Then start the services, and run the backend and front end in two terminals:

```bash
make up
make api
make web
```

| What | Where |
| --- | --- |
| App | http://localhost:3000 |
| API docs | http://127.0.0.1:8000/docs |
| Traces (Phoenix) | http://127.0.0.1:6006 |
| Load pipeline (Dagster), after `make dagster` | http://127.0.0.1:3001 |

## Load the drug labels

```bash
make migrate      # create the tables
make load-trial   # 10 drugs, then an estimate for the rest
make load         # every label in backend/app/ingest/data/labels.csv
make sample       # 10 labels in data/sample.md, to compare with DailyMed
```

The first load also downloads PyTorch and the BGE-M3 model, about 3 GB together. You can stop a load at any time and run it again: it carries on, and never makes duplicates. `make load-status` counts what is loaded and lists labels that failed.

[drugs.txt](backend/app/ingest/data/drugs.txt) lists the drugs, and [labels.csv](backend/app/ingest/data/labels.csv) the labels chosen for them. How it works:

```mermaid
flowchart LR
  A[labels.csv] --> B[Download from DailyMed] --> C[Split into sections] --> D[Cut into chunks] --> E[Add vectors with BGE-M3] --> F[(Postgres and pgvector)]
```

## Ask a question

Install [Ollama](https://ollama.com/download), then download the model that writes the answers (about 8 GB):

```bash
ollama pull gemma4:12b
make ask
```

The first run also downloads the reranker, about 2.3 GB. Every answer cites the label sections it came from. When the labels don't support an answer, it says "I don't know".

Follow-up questions work: ask "What is the usual dose of Zoloft?" and then "and for children?". Type `new` to start over. The agent decides where to look:

```mermaid
flowchart LR
  Q[Question] --> U[Local model completes the question,<br/>names the drugs and picks the tools]
  U --> N[Find each drug:<br/>Eliquis is apixaban]
  N --> L[Labels and interactions]
  N --> R[FDA recalls]
  N --> S[FDA side effect reports]
  L --> A[Reply with sources]
  R --> A
  S --> A
```

Recalls and reports come live from [openFDA](https://open.fda.gov/apis/), and only drug names are sent there. Plain code writes those answers, so a model can't change a number. Label answers work like this:

```mermaid
flowchart LR
  Q[Question] --> M[30 closest by meaning]
  Q --> W[30 best by words]
  M --> R[Merge and rerank]
  W --> R
  R -- best 6 --> L[Local model writes cited claims]
  L --> C{Citations and numbers check out?}
  C -- yes --> A[Answer]
  C -- no --> D[I don't know]
```

## Score the answers

`make eval` asks the [golden questions](backend/app/evals/golden.toml) and writes a report to `docs/evals/`. `make eval NAME=trial` names the run. To compare two models, and let each one judge the other's answers, use `make eval OPTIONS="--models gemma4:12b qwen3.5:9b"`. `make eval-search` scores only the search, which is much quicker. You can stop either one and run it again: it carries on.

`make eval-agent` scores the agent. It checks the tool choice on [50 questions](backend/app/evals/routing.toml), then asks the golden questions through the agent, to see that nothing got worse.

`make down` stops the services and keeps their data. `make check` runs every test. `make help` lists the rest.

## Secrets

- Keys live in `.env`, which Git ignores. Only `.env.example` is committed, without values.
- `make setup` turns on a check that stops a commit containing a key. CI scans the full history too.
- If a key ever gets out, revoke it first. Deleting it from Git is not enough.
