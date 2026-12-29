"""Saves a small piece of the search data, so CI can test the search without the models.

`make search-sample` writes it on the Mac, from the real database and the real vectors.
"""

import base64
import gzip
import struct
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.db.models import EMBEDDING_DIMENSIONS, Chunk, Drug, Label, LabelVersion, Section
from app.evals.golden import GoldenSet, label_drugs, place_of_source
from app.ingest.embedding import Embedder
from app.search.hybrid import Search

SAMPLE_FILE = Path(__file__).parents[2] / "tests" / "data" / "search_sample.json.gz"
# For each question: its best candidates, which are the hardest to tell from the right one.
PER_QUESTION = 5
# Half precision, as text. The rounding is far smaller than the gaps between chunks.
VECTOR = struct.Struct(f"<{EMBEDDING_DIMENSIONS}e")


class SampleChunk(BaseModel):
    # Kept, because the search uses it to settle a tie.
    chunk_id: UUID
    set_id: UUID
    label: str
    drugs: list[str]
    section_code: str
    heading: str
    text: str
    vector: str


class Sample(BaseModel):
    model: str
    questions: dict[str, str]
    chunks: list[SampleChunk]


def pack(vector: Sequence[float]) -> str:
    return base64.b64encode(VECTOR.pack(*vector)).decode()


def unpack(value: str) -> list[float]:
    return list(VECTOR.unpack(base64.b64decode(value)))


class SavedVectors:
    """Stands in for the embedding model. It only knows the golden questions."""

    def __init__(self, sample: Sample) -> None:
        self.name = sample.model
        self._vectors = sample.questions

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [unpack(self._vectors[item]) for item in texts]


class NoReranker:
    """The sample tests the two searches in Postgres. They don't use the reranker."""

    name = "none"

    def score(self, question: str, texts: Sequence[str]) -> list[float]:
        raise NotImplementedError


def make_sample(engine: Engine, golden: GoldenSet, embedder: Embedder) -> Sample:
    search = Search(engine, embedder, NoReranker())
    drugs = label_drugs(engine, {s.set_id for q in golden.question for s in q.source})
    picked = {}
    for question in golden.question:
        found = search.candidates(question.ask)
        place = place_of_source(question, found, drugs)
        right = [] if place is None else [found[place - 1]]
        picked.update({passage.chunk_id: passage for passage in [*found[:PER_QUESTION], *right]})
    asked = [question.ask for question in golden.question]
    with Session(engine) as session:
        rows = session.execute(select(Chunk.id, Chunk.embedding).where(Chunk.id.in_(picked)))
        saved = {row.id: pack(row.embedding) for row in rows}
    return Sample(
        model=embedder.name,
        questions=dict(zip(asked, map(pack, embedder.embed(asked)), strict=True)),
        chunks=[
            SampleChunk.model_validate({**vars(p), "vector": saved[p.chunk_id]})
            for p in picked.values()
        ],
    )


def write_sample(sample: Sample, path: Path = SAMPLE_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # No time in the file, so the same data always gives the same file.
    path.write_bytes(gzip.compress(sample.model_dump_json().encode(), mtime=0))


def read_sample(path: Path = SAMPLE_FILE) -> Sample:
    return Sample.model_validate_json(gzip.decompress(path.read_bytes()))


def load_sample(engine: Engine, sample: Sample) -> None:
    """Fills an empty test database. Each chunk gets a section of its own."""
    with Session(engine) as session, session.begin():
        drugs = {name: Drug(unii=name, name=name) for c in sample.chunks for name in c.drugs}
        versions: dict[UUID, LabelVersion] = {}
        for position, chunk in enumerate(sample.chunks):
            if chunk.set_id not in versions:
                label = Label(
                    set_id=chunk.set_id,
                    title=chunk.label,
                    company="",
                    product_type="rx",
                    forms=[],
                    routes=[],
                    group_key="",
                    source_url="",
                    drugs=[drugs[name] for name in chunk.drugs],
                )
                versions[chunk.set_id] = LabelVersion(
                    id=uuid4(),
                    label=label,
                    version_number=1,
                    effective_date=date(2026, 1, 1),
                    checksum="",
                    parser_version=1,
                    is_current=True,
                )
                session.add(versions[chunk.set_id])
            section = Section(
                id=uuid4(),
                version=versions[chunk.set_id],
                position=position,
                code=chunk.section_code,
                title="",
                text="",
                is_boxed_warning=False,
            )
            session.add(section)
            session.flush()
            session.add(
                Chunk(
                    id=chunk.chunk_id,
                    section_id=section.id,
                    position=0,
                    heading=chunk.heading,
                    text=chunk.text,
                    embedding=unpack(chunk.vector),
                    embedding_model=sample.model,
                )
            )


def main() -> None:
    from app.db.session import get_engine
    from app.evals.golden import read_golden
    from app.ingest.embedding import BgeM3

    sample = make_sample(get_engine(), read_golden(), BgeM3())
    write_sample(sample)
    size = SAMPLE_FILE.stat().st_size / 1_000_000
    print(f"Wrote {len(sample.chunks)} chunks to {SAMPLE_FILE} ({size:.1f} MB)")


if __name__ == "__main__":
    main()
