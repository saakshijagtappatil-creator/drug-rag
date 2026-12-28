from pathlib import Path

import dagster as dg
import httpx
import pytest
from labels import SET_ID, make_label
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session
from test_load import FakeEmbedder

from app.db import Chunk
from app.ingest import pipeline
from app.ingest.dailymed import DailyMed
from app.ingest.embedding import Embedder
from app.ingest.pick_labels import Pick


def test_the_pipeline_runs_from_download_to_vectors(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pick = Pick("testamol", SET_ID, "Testamol", "Test Pharma", "rx", "TABLET", "ORAL", "test")
    monkeypatch.setattr(pipeline, "read_picks", lambda: [pick])

    class TestTools(pipeline.LoadTools):
        def engine(self) -> Engine:
            return engine

        def client(self) -> DailyMed:
            answer = httpx.MockTransport(lambda _: httpx.Response(200, content=make_label()))
            return DailyMed(pause=0, transport=answer)

        def embedder(self) -> Embedder:
            return FakeEmbedder()

    for _ in range(2):  # The second run must not add anything.
        result = dg.materialize(
            [pipeline.downloaded_labels, pipeline.loaded_labels, pipeline.embedded_chunks],
            resources={"tools": TestTools(folder=str(tmp_path))},
        )
        assert result.success

    with Session(engine) as session:
        embedded = select(func.count(Chunk.embedding), func.count())
        assert tuple(session.execute(embedded).one()) == (1, 1)
