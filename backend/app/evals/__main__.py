"""Scores the app on the golden questions: `make eval`."""

import argparse
import dataclasses
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from app.answers.gateway import ModelError, Ollama
from app.config import get_settings
from app.db.session import get_engine
from app.evals.golden import label_drugs, missing_quotes, read_golden
from app.evals.judge import judge
from app.evals.marks import below_mark
from app.evals.report import all_answer_scores, search_scores, write_report
from app.evals.run import Run, RunSettings, SettingsChanged
from app.ingest.embedding import BgeM3
from app.search.hybrid import Search, SearchSettings
from app.search.rerank import BgeReranker

ROOT = Path(__file__).resolve().parents[3]
# With two models, each one also judges the answers of the other.
MODELS = ["gemma4:12b"]


def current_commit() -> str:
    def git(*words: str) -> str:
        return subprocess.run(  # noqa: S603
            ["git", *words],  # noqa: S607
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    changed = git("status", "--porcelain", "--untracked-files=no", "--", "backend")
    return git("rev-parse", "--short=10", "HEAD") + (" with changes" if changed else "")


def evaluate(name: str, models: Sequence[str], match_drug: bool) -> tuple[Path, list[str]]:
    """Returns the report, and a line for each score below its pass mark."""
    golden = read_golden()
    if not golden.verified:
        sys.exit("The golden questions still need a person's check. See golden.toml.")
    engine = get_engine()
    if problems := missing_quotes(engine, golden):
        sys.exit("These sources are not in the database:\n" + "\n".join(problems))

    search_settings = SearchSettings(match_drug=match_drug)
    run = Run(
        ROOT / "data" / "evals" / name / "results.json",
        golden,
        RunSettings(
            golden=golden.fingerprint,
            embedder=BgeM3.name,
            reranker=BgeReranker.name,
            search=dataclasses.asdict(search_settings),
        ),
        current_commit(),
    )
    if run.missing_searches():
        print("Loading the search models...")
        search = Search(engine, BgeM3(), BgeReranker(), search_settings)
        run.search(search)
        del search
        free_memory()

    url = get_settings().ollama_url
    writers = [Ollama(model, url) for model in models]
    # A judge writes a reason for every claim, so it needs more room.
    judges = [Ollama(model, url, max_tokens=4096) for model in models]
    for number, model in enumerate(writers):
        run.answer(model)
        if number:
            # The model that is loaded now judges the one before it, which saves loading it twice.
            run.judge(writers[number - 1].name, judges[number], judge)
        if len(writers) > 1:
            model.unload()
    if len(writers) > 1:
        run.judge(writers[-1].name, judges[0], judge)
        judges[0].unload()

    drugs = label_drugs(engine, {s.set_id for q in golden.question for s in q.source})
    report = ROOT / "docs" / "evals" / f"{name}.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(write_report(name, golden, run.results, drugs))
    scores = all_answer_scores(golden, run.results, drugs)
    return report, list(below_mark(search_scores(golden, run.results, drugs), scores))


def free_memory() -> None:
    """The search models and a large answer model don't fit together comfortably."""
    import gc

    import torch

    gc.collect()
    if torch.backends.mps.is_available():
        torch.mps.empty_cache()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.evals")
    parser.add_argument("name", help="a name for this run, such as baseline")
    parser.add_argument("--models", nargs="*", default=MODELS)
    parser.add_argument("--search-only", action="store_true")
    parser.add_argument("--match-drug", action="store_true")
    options = parser.parse_args()
    if not options.name.replace("-", "").isalnum():
        parser.error("Use only letters, numbers and dashes in the name.")
    try:
        report, problems = evaluate(
            options.name, [] if options.search_only else options.models, options.match_drug
        )
    except (ModelError, SettingsChanged) as error:
        sys.exit(str(error))
    print(f"Wrote {report}")
    if problems:
        sys.exit("Below the pass mark:\n" + "\n".join(problems))
    print("Every score reached its pass mark.")


if __name__ == "__main__":
    main()
