.PHONY: help setup up down api web check check-backend check-frontend secrets

help: ## Show the commands
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*##/ -/'

setup: ## Install dependencies and turn on the secret check for commits
	git config core.hooksPath .githooks
	cd backend && uv sync
	cd frontend && npm ci

up: ## Start Postgres, Qdrant and Phoenix
	docker compose up -d

down: ## Stop the services and keep their data
	docker compose down

api: ## Run the backend on http://127.0.0.1:8000
	cd backend && uv run uvicorn app.main:app --reload

web: ## Run the front end on http://localhost:3000
	cd frontend && npm run dev

check: check-backend check-frontend ## Run every lint and test

check-backend:
	cd backend && uv run ruff check . ../.claude/hooks && uv run ruff format --check . ../.claude/hooks && uv run mypy && uv run pytest

check-frontend:
	cd frontend && npm run lint && npm run typecheck && npm test && npm run build

secrets: ## Scan the whole Git history for keys
	gitleaks git --redact --no-banner
