from pathlib import Path

from sqlalchemy import Engine, text
from test_search import TopicEmbedder, loaded  # noqa: F401

from app.db import Base
from app.evals.golden import GoldenSet, Question
from app.evals.sample import (
    NoReranker,
    SavedVectors,
    load_sample,
    make_sample,
    read_sample,
    write_sample,
)
from app.search.hybrid import Search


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
