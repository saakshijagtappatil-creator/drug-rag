# 1. Project layout and tooling

Date: 2026-12-27

## Options

- One repo, or separate repos for the backend and front end
- uv, Poetry or pip for Python packages
- Run the apps in Docker, or directly on the Mac

## Choice

One repo with `backend/` and `frontend/`. uv for Python and npm for the front end, both with lock files. Docker runs only Postgres, Qdrant and Phoenix. The apps and Ollama run directly on the Mac.

## Why

One pull request can change the API and the page that uses it. uv also installs the right Python version. Running the apps directly gives fast reloads, and Ollama needs direct access to the Apple GPU.

## Consequences

- Qdrant was later replaced by pgvector. See [decision 3](0003-one-database.md).
- A new computer needs uv, Node and Docker.
- The release in phase 7 still has to decide how to package the apps.
