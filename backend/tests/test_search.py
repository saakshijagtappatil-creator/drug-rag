from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import date
from uuid import UUID, uuid4

import pytest
from labels import SET_ID, ingredient, make_label, section
from sqlalchemy import Engine, text, update
from sqlalchemy.orm import Session

from app.db import EMBEDDING_DIMENSIONS, Chunk
from app.ingest.embedding import embed_missing
from app.ingest.load import load_label
from app.ingest.spl import parse_label
from app.search.hybrid import Passage, Search, SearchSettings, drop_copies, named_labels

OTHER_ID = UUID("33333333-3333-4333-8333-333333333333")
OTHERDRUG = ingredient("SALT000002", "OTHERDRUG SODIUM", ("BASE000002", "OTHERDRUG"))


class TopicEmbedder:
    """Gives texts on the same topic the same direction, whatever words they use."""

    name = "topics"
    topics = (("pregnan", "expecting a baby"), ("dose", "mg", "how much"), ("pain", "ache"))

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = []
        for item in texts:
            vector = [0.0] * EMBEDDING_DIMENSIONS
            vector[-1] = 0.01
            for place, words in enumerate(self.topics):
                vector[place] = float(any(word in item.lower() for word in words))
            vectors.append(vector)
        return vectors


class LengthReranker:
    """Prefers short texts, so a test can tell its order from the search's own order."""

    name = "length"

    def score(self, question: str, texts: Sequence[str]) -> list[float]:
        return [1 / len(item) for item in texts]


@pytest.fixture
def loaded(engine: Engine) -> Iterator[Engine]:
    sections = (
        section("34067-9", "1 USES", "<paragraph>Testamol treats test pain.</paragraph>")
        + section("34068-7", "2 DOSAGE", "<paragraph>Take 10 mg once daily.</paragraph>")
        + section("34070-3", "4 DO NOT USE", "<paragraph>Do not use in pregnancy.</paragraph>")
    )
    other = section("34068-7", "2 DOSAGE", "<paragraph>Take 99 mg twice daily.</paragraph>")
    with Session(engine) as session, session.begin():
        load_label(session, parse_label(make_label(sections)))
        load_label(
            session,
            parse_label(make_label(other, set_id=OTHER_ID, ingredients=OTHERDRUG, name="Brandex")),
        )
    embed_missing(engine, TopicEmbedder())
    yield engine


def search(engine: Engine, **settings: int | bool) -> Search:
    return Search(engine, TopicEmbedder(), LengthReranker(), SearchSettings(**settings))  # type: ignore[arg-type]


def test_finds_a_passage_by_meaning_without_shared_words(loaded: Engine) -> None:
    [first, *_] = search(loaded).candidates("expecting a baby")
    assert "pregnancy" in first.text


def test_finds_a_passage_by_words_when_the_meaning_search_is_off(loaded: Engine) -> None:
    found = search(loaded, by_meaning=0).candidates("Is Brandex taken twice?")
    assert [passage.set_id for passage in found] == [OTHER_ID]


def test_a_passage_has_all_that_a_citation_needs(loaded: Engine) -> None:
    [passage] = search(loaded, by_meaning=0).candidates("pregnancy")
    assert passage.drugs == ("testamol",)
    assert (passage.set_id, passage.version, passage.effective_date) == (
        SET_ID,
        1,
        date(2026, 1, 31),
    )
    assert (passage.section_code, passage.section) == ("34070-3", "4 DO NOT USE")
    assert str(SET_ID) in passage.source_url


def test_a_passage_in_both_lists_comes_first(loaded: Engine) -> None:
    found = search(loaded).candidates("testamol dose")
    assert found[0].text == "Take 10 mg once daily."


def test_the_reranker_decides_the_order_and_only_the_best_are_kept(loaded: Engine) -> None:
    found = search(loaded, keep=2).find("testamol dose for pain in pregnancy")
    assert len(found) == 2
    assert found[0].score > found[1].score
    lengths = [len(f"{passage.heading}\n\n{passage.text}") for passage in found]
    assert lengths == sorted(lengths)


@pytest.mark.parametrize("question", ["restricted pain", "ache"])
def test_restricted_text_is_only_found_with_access(loaded: Engine, question: str) -> None:
    with Session(loaded) as session, session.begin():
        session.execute(
            update(Chunk).where(Chunk.text.contains("test pain")).values(access_level="restricted")
        )

    def texts(access: set[str]) -> str:
        return " ".join(p.text for p in search(loaded).candidates(question, access))

    assert "test pain" not in texts({"public"})
    assert "test pain" in texts({"public", "restricted"})
    assert texts(set()) == ""


def test_vectors_of_another_model_are_not_compared(loaded: Engine) -> None:
    with Session(loaded) as session, session.begin():
        session.execute(update(Chunk).values(embedding_model="old"))
    assert search(loaded, by_words=0).candidates("expecting a baby") == []


def test_a_named_drug_can_limit_the_search(loaded: Engine) -> None:
    question = "How much brandex is a dose?"
    everything = search(loaded).candidates(question)
    limited = search(loaded, match_drug=True).candidates(question)
    assert {p.set_id for p in everything} == {SET_ID, OTHER_ID}
    assert {p.set_id for p in limited} == {OTHER_ID}
    # A question that names no drug still searches every label.
    assert search(loaded, match_drug=True).candidates("how much is a dose")


@pytest.mark.parametrize("question", ["", "???", "the of and", "'; DROP TABLE chunks; --"])
def test_odd_questions_do_no_harm(loaded: Engine, question: str) -> None:
    search(loaded).find(question)
    with loaded.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM chunks")).scalar() == 4


def test_named_labels_need_whole_words() -> None:
    names = [(SET_ID, "Pepcid"), (OTHER_ID, "metformin anhydrous")]
    assert named_labels("Is PEPCID safe?", names) == [SET_ID]
    assert named_labels("Metformin dose?", names) == [OTHER_ID]
    assert named_labels("Is pepcidex safe?", names) == []


def make_passage(text: str, drug: str = "testamol", code: str = "34068-7") -> Passage:
    return Passage(
        chunk_id=uuid4(),
        set_id=SET_ID,
        drugs=(drug,),
        label="Testamol",
        company="Test Pharma",
        version=1,
        effective_date=date(2026, 1, 31),
        section_code=code,
        heading="Testamol > 2 DOSAGE",
        text=text,
        source_url="https://example.com",
        score=0.9,
    )


def test_near_copies_are_dropped_but_different_doses_are_not() -> None:
    words = "Take one tablet of this medicine every day with a full glass of plain water and food"
    first = make_passage(f"{words} 10 mg")
    copy = make_passage(f"{words}. 10 mg")
    other_dose = make_passage(f"{words} 20 mg")
    other_drug = make_passage(f"{words} 10 mg", drug="otherdrug")
    other_section = replace(first, chunk_id=uuid4(), section_code="34070-3")
    assert drop_copies([first, copy, other_dose, other_drug, other_section]) == [
        first,
        other_dose,
        other_drug,
        other_section,
    ]
