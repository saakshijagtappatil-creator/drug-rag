"""Turns the names people use into the ingredients and labels we know."""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Engine, text

from app.agent.openfda import OpenFda, OpenFdaError
from app.search.hybrid import named_labels, plain_name


@dataclass(frozen=True)
class Drug:
    asked: str
    ingredients: tuple[str, ...]
    # Empty when no loaded label has this drug.
    labels: tuple[UUID, ...] = ()
    # Other names of the same product. FDA records often say "alendronate", not "alendronic acid".
    names: tuple[str, ...] = ()
    # The ingredient came from the FDA, because our labels don't have this name.
    looked_up: bool = False

    @property
    def meaning(self) -> str:
        """For questions with a name that our labels don't use."""
        return f"{self.asked} is {' and '.join(self.ingredients)}" if self.looked_up else ""


# Never the staff manual: drug names are shown to everyone.
LABELS = text("""
SELECT labels.set_id, labels.title, array_agg(drugs.name ORDER BY drugs.name) AS drugs
FROM labels JOIN label_drugs USING (set_id) JOIN drugs USING (unii)
WHERE labels.product_type <> 'internal'
GROUP BY labels.set_id, labels.title
""")

type Row = tuple[UUID, str, tuple[str, ...]]


class DrugNames:
    def __init__(self, engine: Engine, fda: OpenFda) -> None:
        self._engine = engine
        self._fda = fda

    def find(self, name: str, said: str) -> Drug | None:
        """`said` is what the person wrote. A name they never used is not sent to the FDA."""
        with self._engine.connect() as connection:
            rows = [(row.set_id, row.title, tuple(row.drugs)) for row in connection.execute(LABELS)]
        if known := _in_labels(name, rows):
            return _drug(name, known, rows)
        asked = plain_name(name)
        if not _names(said, name) or len(asked.split()) > 4:
            return None
        try:
            contains = self._fda.ingredients(name)
        except OpenFdaError:
            contains = ()
        if not contains:
            return Drug(name, (name.lower(),))
        ours = [_in_labels(item, rows) for item in contains]
        if any(asked in plain_name(drug) for found in ours for drug in found):
            # "Insulin" is not one drug, but many. Picking one would be a guess.
            return Drug(name, (name.lower(),))
        if all(ours):
            return _drug(name, {drug for found in ours for drug in found}, rows, looked_up=True)
        return Drug(name, contains, looked_up=True)


def _in_labels(name: str, rows: Sequence[Row]) -> set[str]:
    """The ingredients in our labels that this name stands for."""
    found = {drug for _, _, drugs in rows for drug in drugs if _names(name, drug)}
    if found:
        return found
    # A brand name or a salt. The label says what is in it.
    titled = [drugs for _, title, drugs in rows if any(_names(name, t) for t in _titles(title))]
    return set(min(titled, key=lambda drugs: len(drugs))) if titled else set()


def _drug(name: str, ingredients: set[str], rows: Sequence[Row], looked_up: bool = False) -> Drug:
    # Labels of exactly this drug. Mixtures only when there is nothing else.
    labels = [row for row in rows if set(row[2]) == ingredients]
    names = sorted({title.lower() for _, titles, _ in labels for title in _titles(titles)})
    labels = labels or [row for row in rows if set(row[2]) > ingredients]
    return Drug(
        name,
        tuple(sorted(ingredients)),
        tuple(sorted(set_id for set_id, _, _ in labels)),
        tuple(names),
        looked_up,
    )


def _titles(title: str) -> list[str]:
    return title.split(" / ")


def _names(text: str, name: str) -> bool:
    return bool(named_labels(text, [(UUID(int=0), name)]))
