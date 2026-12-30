"""Runs the golden questions step by step, and saves after each one.

Only one large model fits in memory, so each step finishes every question before the next model
loads. A stopped run carries on where it was.
"""

import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, TypeAdapter

from app.agent.graph import Agent
from app.answers.answer import MIN_SCORE, PROMPT_VERSION, Answer, Status, answer
from app.answers.gateway import ChatModel, ModelError
from app.evals.golden import GoldenSet
from app.evals.judge import Judgement
from app.search.hybrid import Passage, Search


class LocalModel(ChatModel, Protocol):
    def load(self) -> None: ...
    def unload(self) -> None: ...


class RunSettings(BaseModel):
    """Everything that can change a score, except the code itself."""

    golden: str
    embedder: str
    reranker: str
    search: dict[str, int | bool]
    prompt_version: int = PROMPT_VERSION
    min_score: float = MIN_SCORE
    # 0 means without the agent: every question went straight to the search.
    router_version: int = 0


class Found(BaseModel):
    passages: list[Passage]
    seconds: float


class Answered(BaseModel):
    answer: Answer
    seconds: float


class Results(BaseModel):
    settings: RunSettings
    commit: str
    found: dict[int, Found] = {}
    answers: dict[str, dict[int, Answered]] = {}
    judgements: dict[str, dict[int, Judgement]] = {}
    # Which model judged whose answers.
    judges: dict[str, str] = {}


class SettingsChanged(Exception):
    pass


RESULTS = TypeAdapter(Results)
Log = Callable[[str], None]
Judge = Callable[[str, str, list[str], ChatModel], Judgement]


class Run:
    def __init__(self, path: Path, golden: GoldenSet, settings: RunSettings, commit: str) -> None:
        self._path = path
        self.golden = golden
        self.results = Results(settings=settings, commit=commit)
        if path.exists():
            saved = RESULTS.validate_json(path.read_bytes())
            if (saved.settings, saved.commit) != (settings, commit):
                raise SettingsChanged(
                    f"{path.parent.name} was started with other settings or code. "
                    "Choose another name for this run."
                )
            self.results = saved

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        # Written to a second file first, so a stop halfway never leaves a broken one.
        part = self._path.with_suffix(".part")
        part.write_bytes(RESULTS.dump_json(self.results))
        part.replace(self._path)

    def missing_searches(self) -> bool:
        return any(q.id not in self.results.found for q in self.golden.question)

    def search(self, search: Search, log: Log = print) -> None:
        for question in self.golden.question:
            if question.id in self.results.found:
                continue
            started = time.monotonic()
            passages = search.find(question.ask)
            seconds = time.monotonic() - started
            self.results.found[question.id] = Found(passages=passages, seconds=seconds)
            self._save()
        log(f"Searched for {len(self.results.found)} questions.")

    def answer(self, model: LocalModel, log: Log = print) -> None:
        done = self.results.answers.setdefault(model.name, {})
        waiting = [q for q in self.golden.question if q.id not in done]
        if not waiting:
            return
        model.load()  # So the first question isn't timed with the loading.
        for number, question in enumerate(waiting, start=1):
            found = self.results.found[question.id]
            started = time.monotonic()
            try:
                result = answer(question.ask, found.passages, model)
            except ModelError as error:
                if not error.about_answer:
                    raise
                result = Answer(Status.REJECTED, reason=str(error))
            seconds = found.seconds + time.monotonic() - started
            done[question.id] = Answered(answer=result, seconds=seconds)
            self._save()
            log(f"{model.name} answered {number} of {len(waiting)}: {result.status}")

    def ask(self, agent: Agent, model: LocalModel, log: Log = print) -> None:
        """The agent does it all: it chooses where to look, searches and answers."""
        done = self.results.answers.setdefault(model.name, {})
        waiting = [q for q in self.golden.question if q.id not in done]
        if waiting:
            model.load()
        for number, question in enumerate(waiting, start=1):
            started = time.monotonic()
            passages: tuple[Passage, ...] = ()
            try:
                reply = agent.ask(question.ask, conversation=f"golden-{question.id}")
            except ModelError as error:
                if not error.about_answer:
                    raise
                result = Answer(Status.REJECTED, reason=str(error))
            else:
                if reply.labels:
                    result, passages = reply.labels.answer, reply.labels.passages
                else:
                    looked = ", ".join(reply.plan.tools)
                    result = Answer(Status.NOT_FOUND, reason=f"It only looked in: {looked}.")
            seconds = time.monotonic() - started
            self.results.found[question.id] = Found(passages=list(passages), seconds=seconds)
            done[question.id] = Answered(answer=result, seconds=seconds)
            self._save()
            log(f"The agent answered {number} of {len(waiting)}: {result.status}")

    def judge(self, writer: str, model: LocalModel, judge: Judge, log: Log = print) -> None:
        """The model judges answers that another model wrote."""
        self.results.judges[writer] = model.name
        done = self.results.judgements.setdefault(writer, {})
        answers = self.results.answers[writer]
        waiting = [
            q
            for q in self.golden.question
            if q.id not in done and answers[q.id].answer.status is Status.ANSWERED
        ]
        for number, question in enumerate(waiting, start=1):
            result = answers[question.id].answer
            passages = self.results.found[question.id].passages
            cited = sorted({n for claim in result.claims for n in claim.passages})
            text = "\n".join(claim.text for claim in result.claims)
            sources = [f"{passages[n - 1].heading}\n{passages[n - 1].text}" for n in cited]
            done[question.id] = judge(question.ask, text, sources, model)
            self._save()
            log(f"{model.name} judged {number} of {len(waiting)} answers by {writer}")
