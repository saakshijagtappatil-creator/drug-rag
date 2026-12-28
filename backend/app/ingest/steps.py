"""The steps of a load. Dagster and the command line both use these.

A label that fails is written to load_errors and the others carry on.
"""

from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.ingest.dailymed import DailyMed, DailyMedError, save_label
from app.ingest.load import load_label, record_error
from app.ingest.spl import LabelError, parse_label

LABELS_FOLDER = Path(__file__).resolve().parents[3] / "data" / "labels"

Log = Callable[[str], None]


def download_labels(
    engine: Engine,
    client: DailyMed,
    set_ids: Iterable[UUID],
    folder: Path = LABELS_FOLDER,
    refresh: bool = False,
    log: Log = print,
) -> list[UUID]:
    """Downloads labels that aren't on this computer yet, or all of them with refresh.

    Returns the labels that are ready to load.
    """

    def download(set_id: UUID) -> tuple[UUID, str | None]:
        if refresh or not (folder / f"{set_id}.xml").exists():
            try:
                save_label(client, set_id, folder)
            except DailyMedError as error:
                return set_id, str(error)
        return set_id, None

    ready: list[UUID] = []
    with ThreadPoolExecutor(max_workers=4) as pool, Session(engine) as session:
        for set_id, problem in pool.map(download, set_ids):
            if problem:
                record_error(session, set_id, "download", problem)
                log(f"{set_id}: {problem}")
            else:
                ready.append(set_id)
        session.commit()
    log(f"{len(ready)} labels are on this computer.")
    return ready


def load_labels(
    engine: Engine, set_ids: Iterable[UUID], folder: Path = LABELS_FOLDER, log: Log = print
) -> Counter[str]:
    """Each label is saved on its own, completely or not at all."""
    results: Counter[str] = Counter()
    for set_id in set_ids:
        with Session(engine) as session:
            try:
                label = parse_label((folder / f"{set_id}.xml").read_bytes())
                if label.set_id != set_id:
                    raise LabelError("The file holds a different label.")
                results[load_label(session, label).value] += 1
            except LabelError as error:
                session.rollback()
                record_error(session, set_id, "parse", str(error))
                results["failed"] += 1
                log(f"{set_id}: {error}")
            session.commit()
    log(", ".join(f"{count} {name}" for name, count in sorted(results.items())) or "No labels")
    return results
