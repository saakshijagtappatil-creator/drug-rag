"""Finds the label text that best fits a question.

Postgres searches twice, by meaning (vectors) and by words, and merges both lists. A reranker
then reads the question next to each candidate and keeps the best few.
"""

import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date
from uuid import UUID

from pgvector import Vector
from sqlalchemy import Engine, text

from app.access.roles import PUBLIC
from app.ingest.embedding import Embedder
from app.search.rerank import Reranker


@dataclass(frozen=True)
class SearchSettings:
    """Starting points. Change one at a time and compare the scores."""

    by_meaning: int = 30
    by_words: int = 30
    keep: int = 6
    # How fast a lower place in a list loses weight. 60 is the usual value.
    rank_constant: int = 60
    # Search only the labels of a drug that the question names.
    match_drug: bool = False


@dataclass(frozen=True)
class Passage:
    """A piece of one label section, with everything a citation needs."""

    chunk_id: UUID
    set_id: UUID
    drugs: tuple[str, ...]
    label: str
    company: str
    version: int
    effective_date: date
    section_code: str
    heading: str
    text: str
    source_url: str
    score: float = 0.0

    @property
    def section(self) -> str:
        """The section's titles, without the drug in front."""
        return self.heading.partition(" > ")[2]


# The question's words are joined with "or": few chunks hold every word of a question.
# The access filter sits inside both searches, so restricted text is never even a candidate.
CANDIDATES = text("""
WITH question AS (
    SELECT replace(plainto_tsquery('english', :question)::text, '&', '|')::tsquery AS words
),
allowed AS (
    SELECT label_versions.id FROM label_versions
    WHERE CAST(:labels AS uuid[]) IS NULL OR label_versions.set_id = ANY(:labels)
),
by_meaning AS (
    SELECT id, row_number() OVER (ORDER BY distance, id) AS place FROM (
        SELECT chunks.id, chunks.embedding <=> CAST(:vector AS vector) AS distance
        FROM chunks
        WHERE chunks.access_level = ANY(:access)
          AND chunks.embedding_model = :model
          AND (CAST(:labels AS uuid[]) IS NULL OR chunks.section_id IN (
              SELECT sections.id FROM sections JOIN allowed ON allowed.id = sections.version_id))
        ORDER BY chunks.embedding <=> CAST(:vector AS vector)
        LIMIT :by_meaning
    ) AS nearest
),
by_words AS (
    SELECT id, row_number() OVER (ORDER BY fit DESC, id) AS place FROM (
        SELECT chunks.id, ts_rank(chunks.keywords, question.words) AS fit
        FROM chunks, question
        WHERE chunks.keywords @@ question.words
          AND chunks.access_level = ANY(:access)
          AND (CAST(:labels AS uuid[]) IS NULL OR chunks.section_id IN (
              SELECT sections.id FROM sections JOIN allowed ON allowed.id = sections.version_id))
        ORDER BY fit DESC, chunks.id
        LIMIT :by_words
    ) AS matching
),
merged AS (
    SELECT id, sum(1.0 / (:rank_constant + place)) AS score
    FROM (SELECT * FROM by_meaning UNION ALL SELECT * FROM by_words) AS both_lists
    GROUP BY id
)
SELECT chunks.id AS chunk_id, labels.set_id, labels.title AS label, labels.company,
       label_versions.version_number AS version, label_versions.effective_date,
       sections.code AS section_code, chunks.heading, chunks.text, labels.source_url,
       CAST(merged.score AS float) AS score,
       ARRAY(
           SELECT drugs.name FROM drugs JOIN label_drugs USING (unii)
           WHERE label_drugs.set_id = labels.set_id ORDER BY drugs.name
       ) AS drugs
FROM merged
JOIN chunks ON chunks.id = merged.id
JOIN sections ON sections.id = chunks.section_id
JOIN label_versions ON label_versions.id = sections.version_id
JOIN labels ON labels.set_id = label_versions.set_id
ORDER BY merged.score DESC, chunks.id
""")

NAMES = text("""
SELECT labels.set_id, labels.title AS name FROM labels
WHERE labels.product_type <> 'internal'
UNION
SELECT label_drugs.set_id, drugs.name FROM drugs JOIN label_drugs USING (unii)
""")


class Search:
    def __init__(
        self,
        engine: Engine,
        embedder: Embedder,
        reranker: Reranker,
        settings: SearchSettings | None = None,
    ) -> None:
        self._engine = engine
        self._embedder = embedder
        self._reranker = reranker
        self.settings = settings or SearchSettings()

    def find(
        self,
        question: str,
        access: Collection[str] = PUBLIC,
        labels: Collection[UUID] | None = None,
    ) -> list[Passage]:
        """The best passages, best first. Empty when nothing matches at all.

        With `labels`, only those labels are searched.
        """
        found = drop_copies(self.candidates(question, access, labels))
        if not found:
            return []
        scores = self._reranker.score(question, [f"{p.heading}\n\n{p.text}" for p in found])
        scored = [replace(p, score=score) for p, score in zip(found, scores, strict=True)]
        return sorted(scored, key=lambda p: -p.score)[: self.settings.keep]

    def candidates(
        self,
        question: str,
        access: Collection[str] = PUBLIC,
        labels: Collection[UUID] | None = None,
    ) -> list[Passage]:
        """Both searches, merged by place. The reranker has not seen these yet."""
        settings = self.settings
        [vector] = self._embedder.embed([question])
        with self._engine.begin() as connection:
            # With a filter, pgvector keeps looking until it has enough matches.
            connection.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
            connection.execute(text("SET LOCAL hnsw.ef_search = 100"))
            if labels is None and settings.match_drug:
                rows = connection.execute(NAMES).all()
                labels = named_labels(question, ((row.set_id, row.name) for row in rows)) or None
            rows = connection.execute(
                CANDIDATES,
                {
                    "question": question,
                    "vector": Vector(vector).to_text(),
                    "model": self._embedder.name,
                    "access": sorted(access),
                    "labels": None if labels is None else sorted(labels),
                    "by_meaning": settings.by_meaning,
                    "by_words": settings.by_words,
                    "rank_constant": settings.rank_constant,
                },
            ).all()
        return [Passage(**{**row._mapping, "drugs": tuple(row.drugs)}) for row in rows]


def named_labels(question: str, names: Iterable[tuple[UUID, str]]) -> list[UUID]:
    """Labels whose brand name or ingredient appears in the question as whole words."""
    asked = f" {_words(question)} "
    found = set()
    for set_id, name in names:
        plain = plain_name(name)
        if plain and f" {plain} " in asked:
            found.add(set_id)
    return sorted(found)


def plain_name(name: str) -> str:
    """ "Metformin anhydrous" and "alendronic acid" are rarely what people type."""
    return re.sub(r" (anhydrous|acid)$", "", _words(name))


def _words(value: str) -> str:
    return " ".join(re.findall(r"\w+", value.casefold()))


def drop_copies(passages: Sequence[Passage]) -> list[Passage]:
    """Keeps the first of several near-identical passages.

    Labels of the same drug often share whole paragraphs. Passages with different numbers are
    never copies: one digit can be the whole difference between two doses.
    """
    kept: list[tuple[Passage, set[str], list[str]]] = []
    for passage in passages:
        words = set(_words(passage.text).split())
        numbers = sorted(re.findall(r"\d+(?:[.,]\d+)*", passage.text))
        if not any(
            passage.drugs == other.drugs
            and passage.section_code == other.section_code
            and numbers == other_numbers
            and len(words & other_words) >= 0.9 * len(words | other_words)
            for other, other_words, other_numbers in kept
        ):
            kept.append((passage, words, numbers))
    return [passage for passage, _, _ in kept]
