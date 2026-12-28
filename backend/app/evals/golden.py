"""The golden set: questions with known answers, checked by a person."""

import hashlib
import re
import tomllib
from collections.abc import Collection, Iterable
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.db.models import Chunk, Label, LabelVersion, Section
from app.search.hybrid import Passage

GOLDEN_FILE = Path(__file__).with_name("golden.toml")


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    set_id: UUID
    section: str
    quote: str = Field(min_length=1)


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    type: str
    ask: str
    # Empty when the labels can't answer the question.
    answer: str = ""
    facts: list[str] = []
    source: list[Source] = []
    # Another wording of this question. It takes the answer, facts and sources from it.
    same_as: int | None = None

    @property
    def answerable(self) -> bool:
        return bool(self.answer)

    def missing_facts(self, text: str) -> list[str]:
        """Facts that the text does not contain, in any of their spellings."""
        plain = _plain(text)
        return [
            fact
            for fact in self.facts
            # "5 mg" must not match inside "15 mg" or "2.5 mg", nor "2 g" inside "2 grams".
            if not any(
                re.search(rf"(?<![\w.]){re.escape(_plain(spelling))}(?!\w|/kg)", plain)
                for spelling in fact.split("|")
            )
        ]


class GoldenSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verified: bool
    question: list[Question]

    @property
    def fingerprint(self) -> str:
        """Changes when any question changes, so old scores are never compared by mistake."""
        content = "\n".join(question.model_dump_json() for question in self.question)
        return hashlib.sha256(content.encode()).hexdigest()[:12]


def read_golden(path: Path = GOLDEN_FILE) -> GoldenSet:
    golden = GoldenSet.model_validate(tomllib.loads(path.read_text()))
    ids = [question.id for question in golden.question]
    if len(set(ids)) != len(ids):
        raise ValueError("Two golden questions have the same id.")
    originals = {q.id: q for q in golden.question if q.same_as is None}
    for question in golden.question:
        if question.same_as is not None:
            original = originals.get(question.same_as)
            if original is None or question.answer or question.facts or question.source:
                raise ValueError(f"Question {question.id} must only point to an original question.")
            question.answer = original.answer
            question.facts = original.facts
            question.source = original.source
        if question.answerable != bool(question.source and question.facts):
            raise ValueError(f"Question {question.id} needs an answer, facts and a source.")
    return golden


def _plain(text: str) -> str:
    return re.sub(r"(?<=\d),(?=\d{3})", "", " ".join(text.split()).casefold())


def contains(text: str, quote: str) -> bool:
    return " ".join(quote.split()) in " ".join(text.split())


type LabelDrugs = dict[UUID, tuple[str, ...]]


def label_drugs(engine: Engine, set_ids: Collection[UUID]) -> LabelDrugs:
    with Session(engine) as session:
        labels = session.scalars(select(Label).where(Label.set_id.in_(set_ids)))
        return {label.set_id: tuple(sorted(d.name for d in label.drugs)) for label in labels}


def place_of_source(
    question: Question, passages: Iterable[Passage], drugs: LabelDrugs
) -> int | None:
    """The place of the first passage that holds the answer, or None.

    Another label of the same drug counts too, if it has the same words.
    """
    for place, passage in enumerate(passages, start=1):
        for source in question.source:
            same_drug = tuple(sorted(passage.drugs)) == drugs.get(source.set_id)
            if same_drug and contains(passage.text, source.quote):
                return place
    return None


def missing_quotes(engine: Engine, golden: GoldenSet) -> list[str]:
    """Sources that search can't find in this database, for example after a label changed."""
    problems = []
    with Session(engine) as session:
        for question in golden.question:
            for source in question.source:
                texts = session.scalars(
                    select(Chunk.text)
                    .join(Section, Section.id == Chunk.section_id)
                    .join(LabelVersion, LabelVersion.id == Section.version_id)
                    .where(LabelVersion.set_id == source.set_id)
                )
                if not any(contains(text, source.quote) for text in texts):
                    problems.append(f"Question {question.id}: {source.label}, {source.section}")
    return problems
