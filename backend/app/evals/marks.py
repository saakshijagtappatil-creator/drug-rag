"""The scores a change must reach before it is merged. Only a person changes these.

The project owner approved the first three on 2026-12-28, when the scores were 66 and 67 of 68,
and the tool choice on 2026-12-30, when it was 49 of 50.
"""

from collections.abc import Iterator, Sequence

from app.evals.report import AnswerScores, SearchScores, share
from app.evals.routing import Routed

SEARCH_RECALL = 64 / 68
RIGHT_FACTS = 64 / 68
REFUSED_RIGHTLY = 1.0
RIGHT_TOOLS = 46 / 50


def tools_below_mark(results: Sequence[Routed]) -> Iterator[str]:
    score = share([result.right_tools for result in results])
    if score < RIGHT_TOOLS:
        yield f"Looked in the right places: {score:.1%}, but the pass mark is {RIGHT_TOOLS:.1%}"


def below_mark(search: SearchScores, answers: dict[str, AnswerScores]) -> Iterator[str]:
    """One line for each score that is too low."""
    checks = [("Right section among the passages", search.recall, SEARCH_RECALL)]
    for model, scores in answers.items():
        checks += [
            (f"Right facts, {model}", scores.right_facts, RIGHT_FACTS),
            (f'"I don\'t know" when it should, {model}', scores.refused_rightly, REFUSED_RIGHTLY),
        ]
    for name, score, mark in checks:
        if score < mark:
            yield f"{name}: {score:.1%}, but the pass mark is {mark:.1%}"
