"""Turns a run into scores and a report that a person can check."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from statistics import mean, median

from app.answers.answer import Status
from app.evals.golden import GoldenSet, LabelDrugs, Question, place_of_source
from app.evals.run import Results


@dataclass(frozen=True)
class SearchScores:
    recall: float  # The right section was among the passages
    first: float  # It was the first one
    missed: tuple[int, ...]


@dataclass(frozen=True)
class AnswerScores:
    right_facts: float  # Of the questions the labels can answer
    right_citation: float  # Of those it answered
    refused_rightly: float  # Of the questions the labels can't answer
    refused_wrongly: float  # Of the questions they can
    faithful: float | None
    unjudged: int
    median_seconds: float
    slowest_seconds: float


def share(items: Sequence[bool]) -> float:
    return sum(items) / len(items) if items else 0.0


def search_scores(golden: GoldenSet, results: Results, drugs: LabelDrugs) -> SearchScores:
    places = {
        question.id: place_of_source(question, results.found[question.id].passages, drugs)
        for question in golden.question
        if question.answerable
    }
    return SearchScores(
        recall=share([place is not None for place in places.values()]),
        first=share([place == 1 for place in places.values()]),
        missed=tuple(number for number, place in places.items() if place is None),
    )


def answer_scores(
    golden: GoldenSet, results: Results, model: str, drugs: LabelDrugs
) -> AnswerScores:
    answers = results.answers[model]
    can = [q for q in golden.question if q.answerable]
    cannot = [q for q in golden.question if not q.answerable]
    answered = [q for q in can if answers[q.id].answer.status is Status.ANSWERED]
    judgements = results.judgements.get(model, {}).values()
    judged = [j.score for j in judgements if j.score is not None]
    seconds = [item.seconds for item in answers.values()]
    return AnswerScores(
        right_facts=share([_has_facts(q, results, model) for q in can]),
        right_citation=share([_cites_source(q, results, model, drugs) for q in answered]),
        refused_rightly=share([answers[q.id].answer.status is not Status.ANSWERED for q in cannot]),
        refused_wrongly=share([answers[q.id].answer.status is not Status.ANSWERED for q in can]),
        faithful=mean(judged) if judged else None,
        unjudged=sum(j.score is None for j in judgements),
        median_seconds=median(seconds),
        slowest_seconds=max(seconds),
    )


def _has_facts(question: Question, results: Results, model: str) -> bool:
    result = results.answers[model][question.id].answer
    text = " ".join(claim.text for claim in result.claims)
    return result.status is Status.ANSWERED and not question.missing_facts(text)


def _cites_source(question: Question, results: Results, model: str, drugs: LabelDrugs) -> bool:
    result = results.answers[model][question.id].answer
    passages = results.found[question.id].passages
    cited = {number for claim in result.claims for number in claim.passages}
    return (
        place_of_source(question, [passages[number - 1] for number in sorted(cited)], drugs)
        is not None
    )


def all_answer_scores(
    golden: GoldenSet, results: Results, drugs: LabelDrugs
) -> dict[str, AnswerScores]:
    """The scores of every model that has answered all questions."""
    return {
        model: answer_scores(golden, results, model, drugs)
        for model, items in results.answers.items()
        if len(items) == len(results.found)
    }


def write_report(name: str, golden: GoldenSet, results: Results, drugs: LabelDrugs) -> str:
    settings = results.settings
    search = search_scores(golden, results, drugs)
    scores = all_answer_scores(golden, results, drugs)
    models = list(scores)
    can = sum(q.answerable for q in golden.question)

    lines = [
        f"# Scores: {name}",
        f"{date.today()}, commit {results.commit}, prompt version {settings.prompt_version}, "
        f"{len(golden.question)} questions ({can} the labels can answer). "
        "One question more or less may be noise.",
        "## Search",
        _table(
            ["Measure", "Score"],
            [
                ["Right section among the passages", _percent(search.recall)],
                ["Right section in first place", _percent(search.first)],
            ],
        ),
    ]
    if search.missed:
        lines.append("Missed:")
        by_id = {question.id: question for question in golden.question}
        lines.append("\n".join(_missed(by_id[number]) for number in search.missed))
    if scores:
        rows: list[tuple[str, list[str]]] = [
            ("Right facts", [_percent(s.right_facts) for s in scores.values()]),
            ("Cites the right section", [_percent(s.right_citation) for s in scores.values()]),
            ("Supported by the cited text", [_faithful(s) for s in scores.values()]),
            (
                'Says "I don\'t know" when it should',
                [_percent(s.refused_rightly) for s in scores.values()],
            ),
            (
                'Says "I don\'t know" when it should not',
                [_percent(s.refused_wrongly) for s in scores.values()],
            ),
            (
                "Time to answer, middle and slowest",
                [f"{s.median_seconds:.0f} s, {s.slowest_seconds:.0f} s" for s in scores.values()],
            ),
        ]
        lines += [
            "## Answers",
            _table(["Measure", *scores], [[title, *values] for title, values in rows]),
        ]
    lines += ["## By type of question", _by_type(golden, results, models, drugs)]
    for model in models:
        lines += _answers_to_check(golden, results, model)
    lines += [
        "## Settings",
        f"- Golden set: {settings.golden}\n"
        f"- Search: {settings.search}\n"
        f"- Lowest score that counts: {settings.min_score}\n"
        f"- Models: {settings.embedder}, {settings.reranker}",
    ]
    return "\n\n".join(lines) + "\n"


def _by_type(golden: GoldenSet, results: Results, models: list[str], drugs: LabelDrugs) -> str:
    """Shows, for example, whether messy wording scores lower than neat wording."""
    rows = []
    for kind in dict.fromkeys(q.type for q in golden.question):
        questions = [q for q in golden.question if q.type == kind and q.answerable]
        if not questions:
            continue
        found = [
            place_of_source(q, results.found[q.id].passages, drugs) is not None for q in questions
        ]
        facts = [_percent(share([_has_facts(q, results, m) for q in questions])) for m in models]
        rows.append([f"{kind} ({len(questions)})", _percent(share(found)), *facts])
    header = ["Type", "Right section found", *(f"Right facts, {model}" for model in models)]
    return _table(header, rows)


def _missed(question: Question) -> str:
    source = question.source[0]
    return f"- {question.id}. {question.ask} Expected: {source.label}, {source.section}"


def _answers_to_check(golden: GoldenSet, results: Results, model: str) -> list[str]:
    """Every failure, one by one. An average can hide a wrong dose."""
    wrong, made_up, refused = [], [], []
    for question in golden.question:
        result = results.answers[model][question.id].answer
        text = " ".join(claim.text for claim in result.claims)
        title = f"- {question.id}. ({question.type}) {question.ask}"
        if result.status is not Status.ANSWERED:
            if question.answerable:
                refused.append(f"{title} {result.reason}")
        elif not question.answerable:
            made_up.append(f"{title} It said: {text}")
        elif missing := question.missing_facts(text):
            wrong.append(
                f"{title} Expected: {question.answer} It said: {text} "
                f"(not found: {', '.join(missing)})"
            )
    lines = [f"## Check these answers: {model}"]
    for heading, items in [
        ("Wrong or incomplete, look at these first", wrong),
        ("Answered, but the labels don't say", made_up),
        ('Said "I don\'t know", but the labels do say', refused),
    ]:
        lines += [f"### {heading}", "\n".join(items) or "None."]

    judgements = results.judgements.get(model)
    if judgements:
        judge = results.judges[model]
        # Everything the judge doubted, and a few it accepted, to see whether it can be trusted.
        verdicts = [(number, v) for number, j in judgements.items() for v in j.verdicts]
        doubted = [item for item in verdicts if not item[1].supported]
        accepted = [item for item in verdicts if item[1].supported]
        sample = accepted[:: max(len(accepted) // 5, 1)][:5]
        lines += [
            f"### What the judge ({judge}) decided",
            "\n".join(
                f"- {number}. {'Supported' if v.supported else 'NOT supported'}: "
                f"{v.statement} Reason: {v.reason}"
                for number, v in [*doubted, *sample]
            )
            or "None.",
        ]
    return lines


def _table(header: list[str], rows: list[list[str]]) -> str:
    return "\n".join(f"| {' | '.join(row)} |" for row in [header, ["---"] * len(header), *rows])


def _percent(value: float) -> str:
    return f"{value:.0%}"


def _faithful(scores: AnswerScores) -> str:
    if scores.faithful is None:
        return "not judged"
    note = f" ({scores.unjudged} could not be judged)" if scores.unjudged else ""
    return _percent(scores.faithful) + note
