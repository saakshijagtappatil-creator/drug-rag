"""Scores how well a piece of label text answers a question, on this computer."""

from collections.abc import Sequence
from typing import Any, Protocol

MODEL_NAME = "BAAI/bge-reranker-v2-m3"
# A fixed version, so scores from different days can be compared.
MODEL_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"
BATCH_SIZE = 8


class Reranker(Protocol):
    @property
    def name(self) -> str: ...

    def score(self, question: str, texts: Sequence[str]) -> list[float]:
        """One score from 0 to 1 for each text, in the same order."""
        ...


class BgeReranker:
    """Uses the Apple GPU when there is one. The first run downloads about 2.3 GB."""

    name = f"{MODEL_NAME}@{MODEL_REVISION[:7]}"

    def __init__(self) -> None:
        import torch
        from sentence_transformers import CrossEncoder

        if torch.backends.mps.is_available():
            device = "mps"
        else:
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self._model: Any = CrossEncoder(
            MODEL_NAME,
            revision=MODEL_REVISION,
            device=device,
            # Long enough for almost every chunk, so a dose at the end is still read.
            max_length=2048,
            activation_fn=torch.nn.Sigmoid(),
            trust_remote_code=False,
        )
        if device != "cpu":
            self._model.model.half()

    def score(self, question: str, texts: Sequence[str]) -> list[float]:
        scores: list[float] = self._model.predict(
            [(question, text) for text in texts], batch_size=BATCH_SIZE, show_progress_bar=False
        ).tolist()
        return scores
