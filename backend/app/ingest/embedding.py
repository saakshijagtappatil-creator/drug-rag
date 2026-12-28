"""Turns chunks into vectors with BGE-M3, which runs on this computer."""

import time
from collections.abc import Callable, Sequence
from typing import Any, Protocol

from sqlalchemy import Engine, func, or_, select, update
from sqlalchemy.orm import Session

from app.db.models import EMBEDDING_DIMENSIONS, Chunk

MODEL_NAME = "BAAI/bge-m3"
# A fixed version, so vectors made on different days can be compared.
MODEL_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
BATCH_SIZE = 16
# How many chunks to save at a time. Stopping loses at most this much work.
SAVE_EVERY = 256


class Embedder(Protocol):
    @property
    def name(self) -> str: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class BgeM3:
    """Needs `make setup-embed` once. Uses the Apple GPU when there is one."""

    name = f"{MODEL_NAME}@{MODEL_REVISION[:7]}"

    def __init__(self) -> None:
        import torch
        from sentence_transformers import SentenceTransformer

        if torch.backends.mps.is_available():
            device = "mps"
        else:
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self._model: Any = SentenceTransformer(
            MODEL_NAME, revision=MODEL_REVISION, device=device, trust_remote_code=False
        )
        self._model.max_seq_length = 2048
        if device != "cpu":
            self._model.half()

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = self._model.encode(
            list(texts), batch_size=BATCH_SIZE, normalize_embeddings=True, show_progress_bar=False
        ).tolist()
        return vectors


def _to_do(model: str) -> Any:
    return or_(Chunk.embedding.is_(None), Chunk.embedding_model != model)


def count_missing(engine: Engine, model: str) -> int:
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(Chunk).where(_to_do(model))) or 0


def embed_missing(engine: Engine, embedder: Embedder, log: Callable[[str], None] = print) -> int:
    """Fills in every missing vector. Safe to stop and start again."""
    total, done, started = count_missing(engine, embedder.name), 0, time.monotonic()
    while True:
        with Session(engine) as session:
            rows = session.execute(
                select(Chunk.id, Chunk.heading, Chunk.text)
                .where(_to_do(embedder.name))
                # Similar lengths together waste less work. Longest first, so the time left
                # is guessed too high and not too low.
                .order_by(func.length(Chunk.text).desc(), Chunk.id)
                .limit(SAVE_EVERY)
            ).all()
            if not rows:
                return done
            vectors = embedder.embed([f"{row.heading}\n\n{row.text}" for row in rows])
            if len(vectors) != len(rows) or any(len(v) != EMBEDDING_DIMENSIONS for v in vectors):
                raise ValueError(f"{embedder.name} returned vectors of the wrong size.")
            session.execute(
                update(Chunk),
                [
                    {"id": row.id, "embedding": vector, "embedding_model": embedder.name}
                    for row, vector in zip(rows, vectors, strict=True)
                ],
            )
            session.commit()
        done += len(rows)
        rate = done / max(time.monotonic() - started, 0.001)
        left = max(total - done, 0) / rate / 60
        log(f"Embedded {done} of {total} chunks, {rate:.1f} a second, about {left:.0f} min left")
