"""The replies in data/openfda are real ones, cut down to the fields the app reads."""

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

import httpx
import pytest

from app.agent import replies
from app.agent.drugs import Drug
from app.agent.openfda import OpenFda, OpenFdaError

REPLIES = Path(__file__).parent / "data" / "openfda"
METFORMIN = Drug("metformin", ("metformin",))


def saved(name: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=(REPLIES / f"{name}.json").read_bytes())


def real(request: httpx.Request) -> httpx.Response:
    kind, query = request.url.path.split("/")[-1], request.url.params
    if "zzz" in query["search"]:
        return saved("no_matches", 404)
    if kind == "enforcement.json":
        return saved("recall_classes" if "count" in query else "recalls")
    if kind == "event.json":
        return saved("reactions" if "count" in query else "reports")
    brand = query["search"].split('"')[1].lower()
    file = REPLIES / f"ndc_{brand}.json"
    return saved(file.stem) if file.exists() else saved("no_matches", 404)


def service(handler: Callable[[httpx.Request], httpx.Response] = real, key: str = "") -> OpenFda:
    return OpenFda(key or None, httpx.MockTransport(handler), pause=0)


def test_reads_recalls() -> None:
    found = service().recalls(["metformin"], ["metformin"])
    assert found.total == 91
    assert found.classes == {"Class I": 1, "Class II": 84, "Class III": 6}
    assert len(found.newest) == 5
    first = found.newest[0]
    assert (first.number, first.published, first.danger) == (
        "D-0657-2026",
        date(2026, 7, 8),
        "Class II",
    )
    assert "incorrect detergent" in first.reason


def test_reads_reports() -> None:
    found = service().reports(["ozempic"], ["semaglutide"])
    assert found.total == 111228
    assert found.reactions[0] == ("nausea", 15620)
    assert len(found.reactions) == 10


@pytest.mark.parametrize(
    ("brand", "ingredients"),
    [
        ("Eliquis", ("apixaban",)),
        # Also sold with vitamin D.
        ("Fosamax", ("alendronate sodium",)),
        # Always a mixture. One rare product has a single ingredient.
        ("Nyquil", ("acetaminophen", "dextromethorphan hydrobromide", "doxylamine succinate")),
        ("Nosuchbrand", ()),
    ],
)
def test_a_brand_gives_its_ingredients(brand: str, ingredients: tuple[str, ...]) -> None:
    assert service().ingredients(brand) == ingredients


def test_unapproved_products_do_not_explain_a_name() -> None:
    row = {
        "marketing_category": "UNAPPROVED HOMEOPATHIC",
        "active_ingredients": [{"name": "SUS SCROFA OVARY"}],
    }
    fda = service(lambda _: httpx.Response(200, json={"results": [row]}))
    assert fda.ingredients("estrogen") == ()


def test_nothing_found_is_not_an_error() -> None:
    assert service().recalls(["zzz"], ["zzz"]).total == 0
    assert service().reports(["zzz"], ["zzz"]).total == 0


def test_a_busy_service_is_asked_once_more() -> None:
    answers = [httpx.Response(503), saved("reports"), saved("reactions")]
    assert service(lambda _: answers.pop(0)).reports(["x"], ["x"]).total == 111228


@pytest.mark.parametrize("status", [400, 429, 500])
def test_a_failure_is_reported_without_the_key(status: int) -> None:
    fda = service(lambda _: httpx.Response(status), key="secret-key")
    with pytest.raises(OpenFdaError, match=str(status)) as error:
        fda.recalls(["x"], ["x"])
    assert "secret-key" not in str(error.value)


def test_no_connection_is_reported() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with pytest.raises(OpenFdaError, match="reached"):
        service(broken).ingredients("x")


def test_the_key_is_never_in_a_link() -> None:
    asked: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return real(request)

    found = service(record, key="secret-key").recalls(["metformin"], ["metformin"])
    assert "Authorization" in asked[0].headers
    assert "secret-key" not in found.url + str(asked[0].url)


def test_a_name_cannot_change_the_search() -> None:
    asked: list[str] = []

    def record(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params["search"])
        return saved("no_matches", 404)

    service(record).ingredients('x" OR brand_name:"*')
    assert asked == ['brand_name:"x OR brand_name"']


def test_a_recall_answer_shows_the_facts_and_their_limits() -> None:
    text = replies.recalls_text(METFORMIN, service().recalls(["metformin"], ["metformin"]))
    assert "match metformin: 91" in text
    assert "84 Class II: could cause temporary harm" in text
    assert "2026-07-08, Class II, Boehringer Ingelheim" in text
    assert "Ask a pharmacist" in text


def test_a_report_answer_does_not_claim_a_cause() -> None:
    text = replies.reports_text(METFORMIN, service().reports(["x"], ["x"]))
    assert "nausea: 15,620" in text
    assert "doesn't prove that the drug caused" in text
    assert "how common" in text


def test_nothing_found_does_not_claim_there_is_nothing() -> None:
    nothing = service()
    recalls = replies.recalls_text(METFORMIN, nothing.recalls(["zzz"], ["zzz"]))
    reports = replies.reports_text(METFORMIN, nothing.reports(["zzz"], ["zzz"]))
    assert "I found no recall" in recalls
    assert "doesn't prove there is none" in recalls
    assert "doesn't mean it has no side effects" in reports


def test_control_codes_from_outside_never_reach_the_terminal() -> None:
    recalls = json.loads((REPLIES / "recalls.json").read_text())
    recalls["results"][0]["recalling_firm"] = "\x1b[31mAcme\x07"
    replies_in_turn = [httpx.Response(200, json=recalls), saved("recall_classes")]
    found = service(lambda _: replies_in_turn.pop(0)).recalls(["x"], ["x"])
    assert found.newest[0].company == "[31mAcme"
