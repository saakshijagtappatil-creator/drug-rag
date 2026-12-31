import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from labels import SET_ID, make_label, section
from sqlalchemy import Engine
from sqlalchemy.orm import Session
from test_search import OTHER_ID, make_passage

from app.answers.gateway import ChatModel, ModelError
from app.evals import __main__ as command
from app.evals.golden import (
    GoldenSet,
    LabelDrugs,
    Question,
    Source,
    label_drugs,
    missing_quotes,
    place_of_source,
    read_golden,
)
from app.evals.judge import Judgement, Verdict, judge
from app.evals.marks import below_mark
from app.evals.report import answer_scores, search_scores, write_report
from app.evals.run import Run, RunSettings, SettingsChanged
from app.ingest.load import load_label
from app.ingest.spl import parse_label
from app.search.hybrid import Passage

DRUGS: LabelDrugs = {SET_ID: ("testamol",)}
SOURCE = Source(label="Testamol", set_id=SET_ID, section="2 DOSAGE", quote="Take 10 mg daily.")
GOLDEN = GoldenSet(
    verified=True,
    question=[
        Question(id=1, type="fact", ask="dose?", answer="10 mg", facts=["10 mg"], source=[SOURCE]),
        Question(id=2, type="fact", ask="again?", answer="10 mg", facts=["10 mg"], source=[SOURCE]),
        Question(id=3, type="not in labels", ask="price?"),
        Question(id=4, type="not in labels", ask="patent?"),
    ],
)
SETTINGS = RunSettings(golden=GOLDEN.fingerprint, embedder="e", reranker="r", search={"keep": 6})


def test_the_golden_set_is_complete_and_consistent() -> None:
    golden = read_golden()
    assert 50 <= len(golden.question) <= 100
    assert sum(not question.answerable for question in golden.question) >= 10
    for question in golden.question:
        # The expected answer must pass its own check.
        assert question.missing_facts(question.answer) == [], question.id


def test_a_reworded_question_shares_the_answer_of_the_original() -> None:
    golden = {question.id: question for question in read_golden().question}
    reworded = [question for question in golden.values() if question.same_as is not None]
    assert reworded
    for question in reworded:
        original = golden[question.same_as or 0]
        assert (question.answer, question.source) == (original.answer, original.source)
        assert question.ask != original.ask


def test_a_reworded_question_needs_a_real_original(tmp_path: Path) -> None:
    file = tmp_path / "golden.toml"
    file.write_text(
        'verified = true\n[[question]]\nid = 1\ntype = "reworded"\nask = "?"\nsame_as = 9\n'
    )
    with pytest.raises(ValueError, match="original question"):
        read_golden(file)


@pytest.mark.parametrize(
    ("fact", "text", "found"),
    [
        ("5 mg", "Take 5 mg daily", True),
        ("5 mg", "Take 15 mg daily", False),
        ("5 mg", "Take 2.5 mg daily", False),
        ("5 mg", "Take 5 mg/kg daily", False),
        ("4000 mg", "up to 4,000 mg.", True),
        ("2 grams|2 g", "Take 2 g now", True),
        ("2 grams|2 g", "Take 2 glasses", False),
        ("Tardive dyskinesia", "can cause tardive\ndyskinesia", True),
    ],
)
def test_facts_are_found_as_whole_values(fact: str, text: str, found: bool) -> None:
    question = Question(id=1, type="fact", ask="?", facts=[fact])
    assert (question.missing_facts(text) == []) is found


def test_the_source_counts_only_for_the_same_drug_and_words() -> None:
    question = GOLDEN.question[0]
    right = make_passage("First.\nTake 10 mg\ndaily.")
    wrong_words = make_passage("Take 20 mg daily.")
    wrong_drug = make_passage("Take 10 mg daily.", drug="otherdrug")
    assert place_of_source(question, [wrong_words, wrong_drug, right], DRUGS) == 3
    assert place_of_source(question, [wrong_words, wrong_drug], DRUGS) is None


def test_a_quote_that_left_the_database_is_reported(engine: Engine) -> None:
    text = "<paragraph>Take 10 mg daily.</paragraph>"
    with Session(engine) as session, session.begin():
        load_label(session, parse_label(make_label(section("34068-7", "2 DOSAGE", text))))
    assert missing_quotes(engine, GOLDEN) == []
    assert label_drugs(engine, {SET_ID, OTHER_ID}) == DRUGS

    changed = make_label(section("34068-7", "2 DOSAGE", "<paragraph>New.</paragraph>"), version=2)
    with Session(engine) as session, session.begin():
        load_label(session, parse_label(changed))
    assert missing_quotes(engine, GOLDEN) == [
        "Question 1: Testamol, 2 DOSAGE",
        "Question 2: Testamol, 2 DOSAGE",
    ]


class FakeSearch:
    def __init__(self) -> None:
        self.asked: list[str] = []

    def find(self, question: str) -> list[Passage]:
        self.asked.append(question)
        # The right passage for the first question only.
        text = "Take 10 mg daily." if question == "dose?" else "Take 20 mg weekly."
        return [make_passage("Nothing here."), make_passage(text)]


class FakeModel:
    def __init__(self, name: str, replies: Sequence[dict[str, Any] | ModelError]) -> None:
        self.name = name
        self.replies = list(replies)
        self.loads = 0

    def load(self) -> None:
        self.loads += 1

    def unload(self) -> None: ...

    def ask(self, system: str, user: str, schema: dict[str, Any]) -> str:
        reply = self.replies.pop(0)
        if isinstance(reply, ModelError):
            raise reply
        return json.dumps(reply)


def says(text: str, passage: int = 2) -> dict[str, Any]:
    return {"answerable": True, "claims": [{"text": text, "passages": [passage]}]}


NO_ANSWER = {"answerable": False, "claims": []}


def fake_judge(question: str, answer: str, cited: list[str], model: ChatModel) -> Judgement:
    good = "10 mg" in answer
    return Judgement(
        score=float(good), verdicts=[Verdict(statement=answer, supported=good, reason="Because.")]
    )


def start(folder: Path, settings: RunSettings = SETTINGS) -> Run:
    return Run(folder / "test" / "results.json", GOLDEN, settings, "abc")


def test_a_full_run_is_scored_and_every_failure_is_listed(tmp_path: Path) -> None:
    run = start(tmp_path)
    run.search(FakeSearch())  # type: ignore[arg-type]
    writer = FakeModel(
        "writer", [says("Take 10 mg."), says("Take 20 mg."), NO_ANSWER, says("It is cheap.")]
    )
    run.answer(writer)
    run.judge("writer", FakeModel("judge", []), fake_judge)

    search = search_scores(GOLDEN, run.results, DRUGS)
    assert (search.recall, search.first, search.missed) == (0.5, 0.0, (2,))
    scores = answer_scores(GOLDEN, run.results, "writer", DRUGS)
    assert (scores.right_facts, scores.right_citation) == (0.5, 0.5)
    assert (scores.refused_rightly, scores.refused_wrongly) == (0.5, 0.0)
    assert scores.faithful == pytest.approx(1 / 3)

    assert list(below_mark(search, {"writer": scores})) == [
        "Right section among the passages: 50.0%, but the pass mark is 94.1%",
        "Right facts, writer: 50.0%, but the pass mark is 94.1%",
        '"I don\'t know" when it should, writer: 50.0%, but the pass mark is 100.0%',
    ]

    report = write_report("test", GOLDEN, run.results, DRUGS)
    assert "again? Expected: 10 mg It said: Take 20 mg. (not found: 10 mg)" in report
    assert "| fact (2) | 50% | 50% |" in report
    assert "patent? It said: It is cheap." in report
    assert "NOT supported: Take 20 mg." in report


def test_a_stopped_run_carries_on(tmp_path: Path) -> None:
    stopped = ModelError("Ollama is not running.")
    first = start(tmp_path)
    first.search(FakeSearch())  # type: ignore[arg-type]
    with pytest.raises(ModelError):
        first.answer(FakeModel("writer", [says("Take 10 mg."), stopped]))

    second = start(tmp_path)
    search = FakeSearch()
    second.search(search)  # type: ignore[arg-type]
    assert search.asked == []
    second.answer(FakeModel("writer", [NO_ANSWER, NO_ANSWER, NO_ANSWER]))
    assert len(second.results.answers["writer"]) == 4


def test_one_answer_that_is_too_long_does_not_stop_the_run(tmp_path: Path) -> None:
    run = start(tmp_path)
    run.search(FakeSearch())  # type: ignore[arg-type]
    too_long = ModelError("Too long.", about_answer=True)
    run.answer(FakeModel("writer", [too_long, NO_ANSWER, NO_ANSWER, NO_ANSWER]))
    assert run.results.answers["writer"][1].answer.reason == "Too long."


def test_other_settings_need_another_name(tmp_path: Path) -> None:
    start(tmp_path).search(FakeSearch())  # type: ignore[arg-type]
    with pytest.raises(SettingsChanged):
        start(tmp_path, SETTINGS.model_copy(update={"min_score": 0.5}))


def test_nothing_is_scored_before_a_person_has_checked_the_questions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unchecked = GOLDEN.model_copy(update={"verified": False})
    monkeypatch.setattr(command, "read_golden", lambda: unchecked)
    with pytest.raises(SystemExit, match="need a person's check"):
        command.evaluate("test", [], match_drug=False)


def test_the_judge_uses_ragas_and_keeps_its_reasons() -> None:
    pytest.importorskip("ragas", reason="Only installed for scoring: uv sync --group evals")
    model = FakeModel(
        "judge",
        [
            {"statements": ["The dose is 10 mg.", "It is blue."]},
            {
                "statements": [
                    {"statement": "The dose is 10 mg.", "reason": "It says so.", "verdict": 1},
                    {"statement": "It is blue.", "reason": "Not mentioned.", "verdict": 0},
                ]
            },
        ],
    )
    result = judge("dose?", "The dose is 10 mg. It is blue.", ["Take 10 mg."], model)
    assert result.score == 0.5
    assert [verdict.supported for verdict in result.verdicts] == [True, False]
    assert result.verdicts[1].reason == "Not mentioned."

    failed = FakeModel("judge", [ModelError("Too long.", about_answer=True)])
    assert judge("dose?", "10 mg.", ["Take 10 mg."], failed).score is None

    # Ollama itself has a problem, so the run must stop and not record empty verdicts.
    with pytest.raises(ModelError):
        judge("dose?", "10 mg.", ["Take 10 mg."], FakeModel("judge", [ModelError("Off.")]))
