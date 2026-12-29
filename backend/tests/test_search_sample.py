from pathlib import Path

from sqlalchemy import Engine, text
from test_search import TopicEmbedder, loaded  # noqa: F401

from app.db import Base
from app.evals.golden import GoldenSet, Question, label_drugs, place_of_source, read_golden
from app.evals.marks import SEARCH_RECALL
from app.evals.report import share
from app.evals.sample import (
    NoReranker,
    SavedVectors,
    load_sample,
    make_sample,
    read_sample,
    write_sample,
)
from app.search.hybrid import Search, drop_copies


def test_a_saved_sample_gives_the_same_search_results(
    loaded: Engine,  # noqa: F811
    tmp_path: Path,
) -> None:
    ask = "How much testamol for pain?"
    golden = GoldenSet(verified=True, question=[Question(id=1, type="fact", ask=ask)])
    before = Search(loaded, TopicEmbedder(), NoReranker()).candidates(ask)
    write_sample(make_sample(loaded, golden, TopicEmbedder()), tmp_path / "sample.json.gz")

    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    with loaded.begin() as connection:
        connection.execute(text(f"TRUNCATE {tables} CASCADE"))
    sample = read_sample(tmp_path / "sample.json.gz")
    load_sample(loaded, sample)

    after = Search(loaded, SavedVectors(sample), NoReranker()).candidates(ask)
    assert [(p.set_id, p.drugs, p.text) for p in after] == [
        (p.set_id, p.drugs, p.text) for p in before
    ]


def test_the_search_still_finds_the_right_sections(engine: Engine) -> None:
    """The golden questions, on real chunks and vectors that `make search-sample` saved."""
    sample = read_sample()
    load_sample(engine, sample)
    search = Search(engine, SavedVectors(sample), NoReranker())
    questions = [question for question in read_golden().question if question.answerable]
    drugs = label_drugs(engine, {s.set_id for q in questions for s in q.source})
    # The first 10 are a harder test than all candidates, because this sample is small.
    found = {
        q.ask: place_of_source(q, drop_copies(search.candidates(q.ask))[:10], drugs) is not None
        for q in questions
    }
    missed = [ask for ask, right in found.items() if not right]
    assert share(list(found.values())) >= SEARCH_RECALL, missed
