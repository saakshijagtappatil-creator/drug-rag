# drug-rag

Chat app that answers drug questions from public FDA label data, with citations. Hybrid search, LangGraph agent, role-based access and evals.

> This is a portfolio project. It does not give medical advice.

**Status:** phase 0 of 7. The backend, front end and local services start. Search and chat come next. See the [plan](docs/plan.md) and [decisions](docs/decisions/).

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
| Search dashboard (Qdrant) | http://127.0.0.1:6333/dashboard |

`make down` stops the services and keeps their data. `make check` runs every test. `make help` lists the rest.

## Secrets

- Keys live in `.env`, which Git ignores. Only `.env.example` is committed, without values.
- `make setup` turns on a check that stops a commit containing a key. CI scans the full history too.
- If a key ever gets out, revoke it first. Deleting it from Git is not enough.
