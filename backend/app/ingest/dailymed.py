"""Talks to the public DailyMed web service: https://dailymed.nlm.nih.gov/dailymed/app-support-web-services.cfm"""

import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Self
from uuid import UUID

import httpx

BASE_URL = "https://dailymed.nlm.nih.gov/dailymed/services/v2"
PAGE_SIZE = 100
MAX_LABEL_BYTES = 30_000_000


class DailyMedError(Exception):
    """DailyMed did not answer as expected. The message is safe to store and show."""


@dataclass(frozen=True)
class SearchResult:
    set_id: UUID
    title: str
    published: date


class DailyMed:
    """Sends one request at a time, with a pause between them, and retries when it's busy."""

    def __init__(
        self,
        pause: float = 0.2,
        retries: int = 4,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._pause = pause
        self._retries = retries
        self._client = httpx.Client(
            base_url=BASE_URL,
            timeout=60,
            follow_redirects=True,
            headers={"User-Agent": "drug-label-loader"},
            transport=transport,
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self._client.close()

    def search(self, **filters: str) -> Iterator[SearchResult]:
        page, pages = 1, 1
        while page <= pages:
            params = {**filters, "pagesize": str(PAGE_SIZE), "page": str(page)}
            answer: Any = self._get("/spls.json", params).json()
            pages = int(answer["metadata"]["total_pages"])
            for row in answer["data"]:
                try:
                    set_id = UUID(row["setid"])
                except ValueError:
                    continue  # A few entries have a broken ID and can't be downloaded.
                published = datetime.strptime(row["published_date"], "%b %d, %Y").date()
                yield SearchResult(set_id, row["title"], published)
            page += 1

    def label(self, set_id: UUID) -> bytes:
        content = self._get(f"/spls/{set_id}.xml").content
        if len(content) > MAX_LABEL_BYTES:
            raise DailyMedError("The label file is too large.")
        return content

    def _get(self, path: str, params: dict[str, str] | None = None) -> httpx.Response:
        reason = ""
        for attempt in range(self._retries + 1):
            time.sleep(self._pause * (2**attempt if attempt else 1))
            try:
                response = self._client.get(path, params=params)
            except httpx.TransportError as error:
                reason = type(error).__name__
                continue
            if response.status_code == 200:
                return response
            reason = f"status {response.status_code}"
            if response.status_code != 429 and response.status_code < 500:
                break
        raise DailyMedError(f"DailyMed did not return {path} ({reason}).")


def save_label(client: DailyMed, set_id: UUID, folder: Path) -> Path:
    """Writes the file in one step, so a stopped download never leaves half a label."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{set_id}.xml"
    part = path.with_suffix(".part")
    part.write_bytes(client.label(set_id))
    part.replace(path)
    return path
