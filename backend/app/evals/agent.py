"""Scores the whole agent: `make eval-agent`.

First the choice of tools, then the golden questions, to see that the agent answers them as well
as the plain search did.
"""

import argparse
import dataclasses
import sys
from pathlib import Path

from app.access.build import build_agent
from app.agent.understand import ROUTER_VERSION
from app.answers.gateway import ModelError, Ollama
from app.config import get_settings
from app.db.session import get_engine
from app.evals.__main__ import ROOT, current_commit
from app.evals.golden import label_drugs, missing_quotes, read_golden
from app.evals.kinds import kinds_report, read_kinds, sort_all
from app.evals.marks import below_mark, tools_below_mark
from app.evals.report import all_answer_scores, search_scores, write_report
from app.evals.routing import read_routing, route_all, routing_report
from app.evals.run import Run, RunSettings, SettingsChanged
from app.ingest.embedding import BgeM3
from app.search.hybrid import SearchSettings
from app.search.rerank import BgeReranker


def evaluate(name: str, routing_only: bool) -> tuple[Path, list[str]]:
    """Returns the report, and a line for each score below its pass mark."""
    routing, golden = read_routing(), read_golden()
    if not (routing.verified and golden.verified):
        sys.exit("The test questions still need a person's check. See routing.toml.")
    settings = get_settings()
    model = Ollama(settings.answer_model, settings.ollama_url)
    print(f"Checking the tool choice on {len(routing.question)} questions...")
    routed = route_all(routing, model)
    report = routing_report(name, routing, model.name, routed)
    print("Checking emergencies and personal advice...")
    kinds = sort_all(read_kinds(), model)
    problems = list(tools_below_mark(routed))
    if not routing_only:
        engine = get_engine()
        if missing := missing_quotes(engine, golden):
            sys.exit("These sources are not in the database:\n" + "\n".join(missing))
        run = Run(
            ROOT / "data" / "evals" / name / "agent.json",
            golden,
            RunSettings(
                golden=golden.fingerprint,
                embedder=BgeM3.name,
                reranker=BgeReranker.name,
                search=dataclasses.asdict(SearchSettings()),
                router_version=ROUTER_VERSION,
            ),
            current_commit(),
        )
        print("Loading the search models...")
        run.ask(build_agent(model), model)
        drugs = label_drugs(engine, {s.set_id for q in golden.question for s in q.source})
        report += "\n" + write_report(name, golden, run.results, drugs)
        scores = all_answer_scores(golden, run.results, drugs)
        problems += below_mark(search_scores(golden, run.results, drugs), scores)
        given = [answered.answer for answered in run.results.answers[model.name].values()]
        report += "\n" + kinds_report(kinds, given)
    else:
        report += "\n" + kinds_report(kinds)
    path = ROOT / "docs" / "evals" / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report)
    return path, problems


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.evals.agent")
    parser.add_argument("name", help="a name for this run, such as agent")
    parser.add_argument("--routing-only", action="store_true")
    options = parser.parse_args()
    if not options.name.replace("-", "").isalnum():
        parser.error("Use only letters, numbers and dashes in the name.")
    try:
        path, problems = evaluate(options.name, options.routing_only)
    except (ModelError, SettingsChanged) as error:
        sys.exit(str(error))
    print(f"Wrote {path}")
    if problems:
        sys.exit("Below the pass mark:\n" + "\n".join(problems))
    print("Every score reached its pass mark.")


if __name__ == "__main__":
    main()
