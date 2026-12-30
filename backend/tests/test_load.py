from collections.abc import Sequence
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from alembic import command
from alembic.script import ScriptDirectory
from conftest import alembic_config
from labels import INDICATIONS, SET_ID, make_label, section
from sqlalchemy import Engine, func, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import (
    EMBEDDING_DIMENSIONS,
    Base,
    Chunk,
    Drug,
    Label,
    LabelVersion,
    LoadError,
    Section,
)
from app.ingest import load, report
from app.ingest.dailymed import DailyMed
from app.ingest.embedding import count_missing, embed_missing
from app.ingest.load import Outcome, load_label
from app.ingest.spl import PARSER_VERSION, parse_label
from app.ingest.steps import download_labels, load_labels

DOSAGE = section("34068-7", "2 DOSAGE", "<paragraph>Take 10 mg daily.</paragraph>")


class FakeEmbedder:
    name = "fake"

    def __init__(self) -> None:
        self.seen: list[str] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.seen.extend(texts)
        return [[float(len(item))] + [0.0] * (EMBEDDING_DIMENSIONS - 1) for item in texts]


def save(engine: Engine, xml: bytes) -> Outcome:
    with Session(engine) as session, session.begin():
        return load_label(session, parse_label(xml))


def count(engine: Engine, table: type[Base]) -> int:
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(table)) or 0


def test_tables_match_the_code_and_can_be_undone(engine: Engine) -> None:
    config = alembic_config(engine.url)
    command.check(config)  # Fails when the models and the migrations differ.

    for _ in ScriptDirectory.from_config(config).walk_revisions():
        command.downgrade(config, "-1")
    try:
        assert inspect(engine).get_table_names() == ["alembic_version"]
    finally:
        command.upgrade(config, "head")


def test_undoing_never_forgets_what_was_spent(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO model_spend (model, dollars) VALUES ('x', 1)"))
    with pytest.raises(RuntimeError, match="can't be undone"):
        command.downgrade(alembic_config(engine.url), "0001")
    assert "model_spend" in inspect(engine).get_table_names()


def test_loading_the_same_label_twice_changes_nothing(engine: Engine) -> None:
    assert save(engine, make_label()) is Outcome.ADDED
    embed_missing(engine, FakeEmbedder())
    with Session(engine) as session:
        before = session.execute(select(LabelVersion.id, LabelVersion.loaded_at)).all()

    assert save(engine, make_label()) is Outcome.UNCHANGED

    with Session(engine) as session:
        assert session.execute(select(LabelVersion.id, LabelVersion.loaded_at)).all() == before
    assert [count(engine, table) for table in (Drug, Label, Section, Chunk)] == [1, 1, 1, 1]
    assert count_missing(engine, "fake") == 0


def test_a_new_version_replaces_the_old_one_in_search_only(engine: Engine) -> None:
    save(engine, make_label(version=1))

    assert save(engine, make_label(DOSAGE, version=2)) is Outcome.UPDATED

    with Session(engine) as session:
        versions = session.execute(
            select(LabelVersion.version_number, LabelVersion.is_current).order_by(
                LabelVersion.version_number
            )
        ).all()
        assert [tuple(row) for row in versions] == [(1, False), (2, True)]
        assert session.scalars(select(Chunk.text)).all() == ["Take 10 mg daily."]
    assert count(engine, Section) == 2


def test_an_older_version_never_takes_over(engine: Engine) -> None:
    save(engine, make_label(DOSAGE, version=2, name="New name"))

    assert save(engine, make_label(version=1, name="Old name")) is Outcome.OLDER

    with Session(engine) as session:
        assert session.scalars(select(Chunk.text)).all() == ["Take 10 mg daily."]
        assert session.scalars(select(Label.title)).all() == ["New name"]


def test_a_better_parser_reads_stored_labels_again(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    save(engine, make_label(INDICATIONS + DOSAGE))
    embed_missing(engine, FakeEmbedder())
    monkeypatch.setattr(load, "PARSER_VERSION", PARSER_VERSION + 1)

    assert save(engine, make_label(INDICATIONS + DOSAGE)) is Outcome.UPDATED
    assert save(engine, make_label(INDICATIONS + DOSAGE)) is Outcome.UNCHANGED
    assert count(engine, Section) == 2
    assert count_missing(engine, "fake") == 0  # The text is the same, so the vectors stay.


def test_a_new_version_needs_vectors_only_for_new_text(engine: Engine) -> None:
    save(engine, make_label(version=1))
    embed_missing(engine, FakeEmbedder())

    save(engine, make_label(INDICATIONS + DOSAGE, version=2))

    assert count_missing(engine, "fake") == 1


def test_labels_share_a_drug(engine: Engine) -> None:
    save(engine, make_label())
    save(engine, make_label(set_id=uuid4(), form="CAPSULE"))

    assert (count(engine, Drug), count(engine, Label)) == (1, 2)


def test_keyword_search_finds_the_drug_name_in_the_heading(engine: Engine) -> None:
    save(engine, make_label(DOSAGE))

    with Session(engine) as session:
        query = func.websearch_to_tsquery("english", "testamol dosage")
        assert session.scalars(select(Chunk.text).where(Chunk.keywords.op("@@")(query))).all()


def test_the_database_refuses_an_unknown_access_level(engine: Engine) -> None:
    save(engine, make_label())

    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text("UPDATE chunks SET access_level = 'everyone'"))


def test_embedding_fills_only_what_is_missing(engine: Engine) -> None:
    save(engine, make_label())
    embedder = FakeEmbedder()
    assert embed_missing(engine, embedder) == 1
    save(engine, make_label(DOSAGE, set_id=uuid4()))

    assert embed_missing(engine, embedder) == 1
    assert "INDICATIONS AND USAGE\n\nTestamol treats" in embedder.seen[0]
    with Session(engine) as session:
        nearest = select(Chunk.text).order_by(
            Chunk.embedding.l2_distance([float(len(embedder.seen[1]))] + [0.0] * 1023)
        )
        assert session.scalars(nearest).first() == "Take 10 mg daily."


def test_every_label_is_loaded_or_listed_as_failed(engine: Engine, tmp_path: Path) -> None:
    good, broken, gone = SET_ID, uuid4(), uuid4()

    def answer(request: httpx.Request) -> httpx.Response:
        if str(gone) in request.url.path:
            return httpx.Response(404)
        picture = section("34066-1", "WARNING", "")
        return httpx.Response(
            200,
            content=make_label()
            if str(good) in request.url.path
            else make_label(INDICATIONS + picture, set_id=broken),
        )

    with DailyMed(pause=0, transport=httpx.MockTransport(answer)) as client:
        ready = download_labels(engine, client, [good, broken, gone], tmp_path)
    results = load_labels(engine, ready, tmp_path)

    assert results == {"added": 1, "failed": 1}
    with Session(engine) as session:
        failed = {error.set_id: error.step for error in session.scalars(select(LoadError))}
    assert failed == {broken: "parse", gone: "download"}
    assert "Failed labels: 2" in report.status(engine)

    # A label that works later leaves the list.
    (tmp_path / f"{broken}.xml").write_bytes(make_label(set_id=broken))
    load_labels(engine, [broken], tmp_path)
    assert count(engine, LoadError) == 1


def test_sample_shows_text_next_to_its_source(engine: Engine) -> None:
    save(engine, make_label(DOSAGE))
    save(engine, make_label(kind="34390-5", set_id=uuid4()))

    text_ = report.sample(engine)

    assert "Take 10 mg daily." in text_
    assert f"setid={SET_ID}" in text_
    assert "over the counter" in text_
