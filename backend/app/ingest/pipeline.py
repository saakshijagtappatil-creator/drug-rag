"""The load as a Dagster pipeline: labels.csv -> downloaded -> loaded -> embedded.

Open it with `make dagster`. Every step can run again without making duplicates.
"""

from collections.abc import Callable
from pathlib import Path
from uuid import UUID

import dagster as dg
from sqlalchemy import Engine

from app.db.session import get_engine
from app.ingest.dailymed import DailyMed
from app.ingest.embedding import BgeM3, Embedder, embed_missing
from app.ingest.pick_labels import read_picks
from app.ingest.steps import LABELS_FOLDER, download_labels, load_labels


class LabelsConfig(dg.Config):
    limit: int = 0  # Only the first few labels; 0 means all of them.
    refresh: bool = False  # Ask DailyMed for newer versions of labels already downloaded.


class LoadTools(dg.ConfigurableResource):  # type: ignore[type-arg]
    """What the steps work with. Tests swap in a test database and a fake model."""

    folder: str = str(LABELS_FOLDER)

    def engine(self) -> Engine:
        return get_engine()

    def client(self) -> DailyMed:
        return DailyMed()

    def embedder(self) -> Embedder:
        return BgeM3()


def _log(context: dg.AssetExecutionContext) -> Callable[[str], None]:
    return lambda message: context.log.info(message)


@dg.asset(group_name="labels")
def downloaded_labels(
    context: dg.AssetExecutionContext, config: LabelsConfig, tools: LoadTools
) -> dg.Output[list[str]]:
    """Label files from DailyMed, kept on this computer."""
    set_ids = [pick.set_id for pick in read_picks()]
    if config.limit:
        set_ids = set_ids[: config.limit]
    with tools.client() as client:
        ready = download_labels(
            tools.engine(), client, set_ids, Path(tools.folder), config.refresh, _log(context)
        )
    failed = len(set_ids) - len(ready)
    return dg.Output(
        [str(set_id) for set_id in ready], metadata={"labels": len(ready), "failed": failed}
    )


@dg.asset(group_name="labels")
def loaded_labels(
    context: dg.AssetExecutionContext, tools: LoadTools, downloaded_labels: list[str]
) -> dg.MaterializeResult[None]:
    """Labels split into sections and chunks, in Postgres."""
    results = load_labels(
        tools.engine(), map(UUID, downloaded_labels), Path(tools.folder), _log(context)
    )
    return dg.MaterializeResult(metadata=dict(results))


@dg.asset(group_name="labels", deps=[loaded_labels])
def embedded_chunks(
    context: dg.AssetExecutionContext, tools: LoadTools
) -> dg.MaterializeResult[None]:
    """A vector for every chunk that doesn't have one yet."""
    done = embed_missing(tools.engine(), tools.embedder(), _log(context))
    return dg.MaterializeResult(metadata={"embedded": done})


defs = dg.Definitions(
    assets=[downloaded_labels, loaded_labels, embedded_chunks],
    jobs=[dg.define_asset_job("load_labels", selection="*")],
    resources={"tools": LoadTools()},
)
