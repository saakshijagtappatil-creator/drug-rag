"""The scores a change must reach before it is merged. Only a person changes these.

The project owner approved these on 2026-12-28. The first scores were 66 and 67 of 68.
"""

from collections.abc import Iterator

from app.evals.report import AnswerScores, SearchScores

SEARCH_RECALL = 64 / 68
RIGHT_FACTS = 64 / 68
REFUSED_RIGHTLY = 1.0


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
