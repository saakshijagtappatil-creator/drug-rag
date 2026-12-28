from pathlib import Path
from uuid import UUID

import httpx
import pytest
from labels import SET_ID, TESTAMOL, ingredient, make_label, section

from app.ingest.dailymed import DailyMed, DailyMedError, save_label
from app.ingest.pick_labels import (
    Picker,
    broad_form,
    contains_exactly,
    read_drugs,
    read_picks,
    says_what_it_is_for,
    write_picks,
)
from app.ingest.spl import parse_label


def client(*answers: httpx.Response) -> DailyMed:
    waiting = iter(answers)
    return DailyMed(pause=0, transport=httpx.MockTransport(lambda _: next(waiting)))


def test_retries_when_the_service_is_busy(tmp_path: Path) -> None:
    dailymed = client(httpx.Response(503), httpx.Response(429), httpx.Response(200, content=b"x"))

    assert save_label(dailymed, SET_ID, tmp_path).read_bytes() == b"x"


def test_a_missing_label_fails_at_once_and_leaves_no_file(tmp_path: Path) -> None:
    with pytest.raises(DailyMedError, match="status 404"):
        save_label(client(httpx.Response(404)), SET_ID, tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_a_label_must_say_what_the_drug_is_for() -> None:
    part = section("42229-5", "1.1 Adults", "For test pain")

    assert says_what_it_is_for(parse_label(make_label()))
    assert says_what_it_is_for(parse_label(make_label(section("34067-9", "1 USES", "", part))))
    assert not says_what_it_is_for(parse_label(make_label(section("34089-3", "ABOUT", "Text"))))


def test_only_the_asked_ingredients_match() -> None:
    both = TESTAMOL + ingredient("SALT000002", "OTHERINE SODIUM")
    single, combination = (
        parse_label(make_label()),
        parse_label(make_label(ingredients=both)),
    )

    assert contains_exactly(single, "testamol")
    assert not contains_exactly(combination, "testamol")
    assert contains_exactly(combination, "otherine + testamol")


@pytest.mark.parametrize(
    ("form", "expected"),
    [
        ("TABLET, FILM COATED", "TABLET"),
        ("TABLET, FILM COATED, EXTENDED RELEASE", "EXTENDED RELEASE TABLET"),
        ("INJECTION, SOLUTION", "INJECTION"),
    ],
)
def test_similar_forms_count_as_one(form: str, expected: str) -> None:
    assert broad_form(form) == expected


def test_picks_the_main_form_another_form_and_an_otc_label(tmp_path: Path) -> None:
    ids = [UUID(int=number) for number in range(1, 7)]
    labels = {
        ids[0]: ("rx", "TESTAMOL TABLET [BRYANT RANCH PREPACK]", make_label(set_id=ids[0])),
        ids[1]: ("rx", "TESTAMOL TABLET [MAKER]", make_label(set_id=ids[1])),
        ids[2]: ("rx", "TESTAMOL SYRUP [MAKER]", make_label(set_id=ids[2], form="SYRUP")),
        ids[3]: ("rx", "TESTAMOL AND OTHERINE TABLET [MAKER]", b""),
        ids[4]: (
            "otc",
            "TESTAMOL PELLET [H]",
            make_label(set_id=ids[4], kind="34390-5", approval="C73614", form="PELLET"),
        ),
        ids[5]: ("otc", "TESTAMOL TABLET [SHOP]", make_label(set_id=ids[5], kind="34390-5")),
    }

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/spls.json"):
            wanted = "rx" if request.url.params["doctype"] == "34391-3" else "otc"
            rows = [
                {"setid": str(set_id), "title": title, "published_date": "Jan 31, 2026"}
                for set_id, (kind, title, _) in labels.items()
                if kind == wanted and "marketing_category_code" not in request.url.params
            ]
            return httpx.Response(200, json={"metadata": {"total_pages": 1}, "data": rows})
        return httpx.Response(200, content=labels[UUID(request.url.path[-40:-4])][2])

    with DailyMed(pause=0, transport=httpx.MockTransport(answer)) as dailymed:
        picks = Picker(dailymed, tmp_path).pick("testamol")

    assert [pick.set_id for pick in picks] == [ids[1], ids[2], ids[5]]
    write_picks(picks, tmp_path / "labels.csv")
    assert read_picks(tmp_path / "labels.csv") == picks


def test_the_chosen_labels_match_the_drug_list() -> None:
    drugs, picks = read_drugs(), read_picks()

    assert len(set(drugs)) == len(drugs)
    assert {pick.drug for pick in picks} == set(drugs)
    assert len({pick.set_id for pick in picks}) == len(picks)
