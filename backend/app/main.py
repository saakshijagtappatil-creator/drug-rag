"""The API. Phase 0 has a health check only."""

from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel


class Health(BaseModel):
    status: Literal["ok"] = "ok"


app = FastAPI(title="drug-rag")


@app.get("/health")
def health() -> Health:
    """Says that the API process is running. It does not check other services."""
    return Health()
