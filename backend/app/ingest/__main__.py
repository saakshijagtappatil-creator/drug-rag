"""Commands for loading labels. Run them through make: `make help` lists them."""

import argparse
import time
from pathlib import Path

from app.db.session import get_engine
from app.ingest import pick_labels, report
from app.ingest.dailymed import DailyMed
from app.ingest.embedding import BgeM3, count_missing, embed_missing
from app.ingest.steps import LABELS_FOLDER, download_labels, load_labels

SAMPLE_FILE = LABELS_FOLDER.parent / "sample.md"


def load(drugs: int, refresh: bool) -> None:
    """Loads the labels of the first few drugs, or of all of them when drugs is 0."""
    engine = get_engine()
    picks = pick_labels.read_picks()
    names = list(dict.fromkeys(pick.drug for pick in picks))
    wanted = set(names[:drugs] if drugs else names)
    set_ids = [pick.set_id for pick in picks if pick.drug in wanted]
    with DailyMed() as client:
        ready = download_labels(engine, client, set_ids, refresh=refresh)
    load_labels(engine, ready)

    waiting = count_missing(engine, BgeM3.name)
    if waiting:
        print("Starting BGE-M3. The first time, it downloads about 2.3 GB.")
        embedder = BgeM3()
        started = time.monotonic()
        done = embed_missing(engine, embedder)
        minutes = (time.monotonic() - started) / 60
        print(f"Embedded {done} chunks in {minutes:.1f} min.")
        if drugs and len(names) > drugs:
            estimate = minutes * len(names) / len(wanted)
            print(f"At this speed, all {len(names)} drugs take about {estimate:.0f} min.")
    print(report.status(engine))


def pick(folder: Path = LABELS_FOLDER) -> None:
    with DailyMed() as client:
        picks, missing = pick_labels.pick_all(client, folder)
    pick_labels.write_picks(picks)
    print(f"Wrote {len(picks)} labels to {pick_labels.LABELS_FILE.name}.")
    if missing:
        print(f"Nothing fits for: {', '.join(missing)}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.ingest")
    commands = parser.add_subparsers(dest="command", required=True)
    loading = commands.add_parser("load")
    loading.add_argument("--drugs", type=int, default=0)
    loading.add_argument("--refresh", action="store_true")
    commands.add_parser("status")
    commands.add_parser("sample")
    commands.add_parser("pick")
    options = parser.parse_args()

    if options.command == "load":
        load(options.drugs, options.refresh)
    elif options.command == "status":
        print(report.status(get_engine()))
    elif options.command == "pick":
        pick()
    else:
        SAMPLE_FILE.parent.mkdir(parents=True, exist_ok=True)
        SAMPLE_FILE.write_text(report.sample(get_engine()))
        print(f"Wrote {SAMPLE_FILE}")


if __name__ == "__main__":
    main()
