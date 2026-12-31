.PHONY: help setup up down api web migrate migrate-undo users load-manual load-trial load load-status sample \
	pick-labels dagster ask eval eval-search eval-agent search-sample check check-backend check-frontend secrets

help: ## Show the commands
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*##/ -/'

setup: ## Install dependencies and turn on the secret check for commits
	git config core.hooksPath .githooks
	cd backend && uv sync
	cd frontend && npm ci

up: ## Start Postgres and Phoenix
	docker compose up -d --remove-orphans

down: ## Stop the services and keep their data
	docker compose down

api: ## Run the backend on http://127.0.0.1:8000. Needs Ollama
	cd backend && uv run --group embed uvicorn app.main:app --reload

web: ## Run the front end on http://localhost:3000
	cd frontend && npm run dev

migrate: ## Create or update the database tables
	cd backend && uv run alembic upgrade head

migrate-undo: ## Undo the last change to the tables. This deletes the data in them
	cd backend && uv run alembic downgrade -1

users: ## Create the two demo users, or give them new passwords. You type the passwords
	cd backend && uv run python -m app.access

load-manual: ## Load the staff manual, which only the pharmacist may read
	cd backend && uv run --group embed python -m app.ingest.manual

load-trial: ## Load the first 10 drugs and estimate the time for all of them
	cd backend && uv run --group embed python -m app.ingest load --drugs 10

load: ## Load every label in backend/app/ingest/data/labels.csv
	cd backend && uv run --group embed python -m app.ingest load

load-status: ## Count what is in the database and list failed labels
	cd backend && uv run python -m app.ingest status

sample: ## Write 10 labels to data/sample.md, to compare with DailyMed
	cd backend && uv run python -m app.ingest sample

pick-labels: ## Choose the labels again after a change to drugs.txt
	cd backend && uv run python -m app.ingest pick

dagster: ## Open the load pipeline on http://127.0.0.1:3001
	cd backend && DAGSTER_HOME="$$PWD/dagster_home" uv run --group embed dagster dev -m app.ingest.pipeline -p 3001

ask: ## Log in and ask questions in the terminal. Needs Ollama and the model
	cd backend && uv run --group embed python -m app.answers

NAME ?= baseline

eval: ## Score the answers to the golden questions. NAME=... names the run
	cd backend && uv run --group embed --group evals python -m app.evals $(NAME) $(OPTIONS)

eval-search: ## Score only the search, which takes a few minutes
	cd backend && uv run --group embed --group evals python -m app.evals $(NAME) --search-only $(OPTIONS)

eval-agent: ## Score the agent: tool choice, then the golden questions. Needs Ollama
	cd backend && uv run --group embed python -m app.evals.agent $(or $(filter-out baseline,$(NAME)),agent) $(OPTIONS)

search-sample: ## Save the small search sample that CI tests. Needs the loaded labels
	cd backend && uv run --group embed python -m app.evals.sample

check: check-backend check-frontend ## Run every lint and test

check-backend:
	cd backend && uv run ruff check . ../.claude/hooks && uv run ruff format --check . ../.claude/hooks && uv run mypy && uv run pytest

check-frontend:
	cd frontend && npm run lint && npm run typecheck && npm test && npm run build

secrets: ## Scan the whole Git history for keys
	gitleaks git --redact --no-banner
