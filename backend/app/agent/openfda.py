"""Asks the FDA's public service about recalls, side effect reports and brand names.

Only the name of a drug is ever sent: https://open.fda.gov/apis/
"""

import re
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import httpx

BASE_URL = "https://api.fda.gov/drug"
NEWEST_RECALLS = 5
TOP_REACTIONS = 10


class OpenFdaError(Exception):
    """The FDA's service did not answer as expected. The message is safe to show."""


@dataclass(frozen=True)
class Recall:
    number: str
    published: date
    danger: str  # Class I is the most serious
    status: str
    company: str
    product: str
    reason: str


@dataclass(frozen=True)
class Recalls:
    total: int
    classes: dict[str, int]
    newest: tuple[Recall, ...]
    updated: str
    url: str


@dataclass(frozen=True)
class Reports:
    total: int
    reactions: tuple[tuple[str, int], ...]
    updated: str
    url: str


class OpenFda:
    def __init__(
        self,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
        pause: float = 1,
    ) -> None:
        self._pause = pause
        self._client = httpx.Client(
            base_url=BASE_URL,
            timeout=15,
            headers={"User-Agent": "drug-label-chat"},
            # Sent as a header, so the key never shows up in a logged address.
            auth=(api_key, "") if api_key else None,
            transport=transport,
        )

    def recalls(self, names: Sequence[str], ingredients: Sequence[str]) -> Recalls:
        """Recalls of products with one of these names, or with all these ingredients."""
        # Many recalls have no "openfda" part, so the description is searched too.
        search = _search(names, ingredients, "product_description", "openfda.generic_name")
        newest = {"search": search, "sort": "report_date:desc", "limit": str(NEWEST_RECALLS)}
        found, url = self._get("enforcement", newest)
        if found is None:
            return Recalls(0, {}, (), "", url)
        counts, _ = self._get("enforcement", {"search": search, "count": "classification.exact"})
        return Recalls(
            total=found["meta"]["results"]["total"],
            classes={row["term"]: row["count"] for row in (counts or {"results": []})["results"]},
            newest=tuple(_recall(row) for row in found["results"]),
            updated=found["meta"]["last_updated"],
            url=url,
        )

    def reports(self, names: Sequence[str], ingredients: Sequence[str]) -> Reports:
        """Side effect reports that mention products like in `recalls`."""
        search = _search(names, ingredients, "patient.drug.activesubstance.activesubstancename")
        found, url = self._get("event", {"search": search, "limit": "1"})
        if found is None:
            return Reports(0, (), "", url)
        top = {
            "search": search,
            "count": "patient.reaction.reactionmeddrapt.exact",
            "limit": str(TOP_REACTIONS),
        }
        counts, url = self._get("event", top)
        return Reports(
            total=found["meta"]["results"]["total"],
            reactions=tuple(
                (_short(row["term"]).lower(), row["count"])
                for row in (counts or {"results": []})["results"]
            ),
            updated=found["meta"]["last_updated"],
            url=url,
        )

    def ingredients(self, brand: str) -> tuple[str, ...]:
        """What is in a brand: Eliquis is apixaban. Empty when the FDA doesn't know the name."""
        query = {"search": f"brand_name:{_quoted(brand)}", "limit": "100"}
        found, _ = self._get("ndc", query)
        products = Counter(
            tuple(sorted({_short(item.get("name")).lower() for item in row["active_ingredients"]}))
            for row in (found or {"results": []})["results"]
            if row.get("active_ingredients")
            # Homeopathic and other unapproved products borrow common words, such as "estrogen".
            and not str(row.get("marketing_category")).upper().startswith("UNAPPROVED")
        )
        if not products:
            return ()
        [(common, count)] = products.most_common(1)
        # Fosamax also comes with vitamin D. People usually mean the plain one.
        plain = (
            item for item in products if set(item) <= set(common) and products[item] * 2 >= count
        )
        return min(plain, key=len)

    def _get(self, kind: str, query: dict[str, str]) -> tuple[Any, str]:
        """The reply, or None when nothing matches. Tries twice when the service is busy."""
        url = str(httpx.URL(f"{BASE_URL}/{kind}.json", params=query))
        for last_try in (False, True):
            try:
                reply = self._client.get(f"/{kind}.json", params=query)
            except httpx.HTTPError as error:
                if last_try:
                    raise OpenFdaError("The FDA's service could not be reached.") from error
            else:
                if reply.status_code == httpx.codes.NOT_FOUND:
                    return None, url
                if reply.is_success:
                    try:
                        return reply.json(), url
                    except ValueError as error:
                        raise OpenFdaError("The FDA's service sent a broken reply.") from error
                busy = reply.status_code == httpx.codes.TOO_MANY_REQUESTS or reply.is_server_error
                if last_try or not busy:
                    raise OpenFdaError(f"The FDA's service returned error {reply.status_code}.")
            time.sleep(self._pause)
        raise AssertionError("unreachable")


def _quoted(name: str) -> str:
    """A name can't change the search: only letters, digits, spaces and hyphens are kept."""
    return f'"{" ".join(re.findall(r"[\w-]+", name))}"'


def _search(names: Sequence[str], ingredients: Sequence[str], *fields: str) -> str:
    def either(name: str) -> str:
        return "(" + " OR ".join(f"{field}:{_quoted(name)}" for field in fields) + ")"

    # A name that is also the only ingredient doesn't need to be searched twice.
    names = [name for name in names if [name] != list(ingredients)]
    together = "(" + " AND ".join(either(name) for name in ingredients) + ")"
    return "(" + " OR ".join([*(either(name) for name in names), together]) + ")"


def _recall(row: dict[str, Any]) -> Recall:
    return Recall(
        number=_short(row.get("recall_number")),
        published=datetime.strptime(row["report_date"], "%Y%m%d").date(),
        danger=_short(row.get("classification")),
        status=_short(row.get("status")),
        company=_short(row.get("recalling_firm")),
        product=_short(row.get("product_description")),
        reason=_short(row.get("reason_for_recall"), 300),
    )


def _short(value: object, limit: int = 160) -> str:
    # Text from outside can't send control codes to a terminal.
    text = " ".join("".join(c if c.isprintable() else " " for c in str(value or "")).split())
    text = text or "not stated"
    return text if len(text) <= limit else f"{text[: limit - 1].rstrip()}…"
