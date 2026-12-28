import pytest
from labels import INDICATIONS, SET_ID, TESTAMOL, ingredient, make_label, section

from app.ingest.spl import LabelError, parse_label


def text_of(markup: str) -> str:
    return parse_label(make_label(section("34068-7", "Dosage", markup))).sections[0].text


def test_reads_what_identifies_a_label() -> None:
    label = parse_label(make_label(version=7))

    assert label.set_id == SET_ID
    assert label.version_number == 7
    assert label.effective_date.isoformat() == "2026-01-31"
    assert (label.title, label.company, label.product_type) == ("Testamol", "Test Pharma", "rx")
    assert label.ingredients[0].moiety_name == "TESTAMOL"
    assert label.group_key == "SALT000001 | TABLET | ORAL"
    assert label.source_url.endswith(f"setid={SET_ID}")


def test_sections_keep_their_order_and_parents() -> None:
    child = section("42229-5", "5.1 Bleeding", "<paragraph>Child text.</paragraph>")
    label = parse_label(make_label(INDICATIONS + section("43685-7", "5 WARNINGS", "", child)))

    assert [(s.title, s.parent, s.text) for s in label.sections] == [
        ("1 INDICATIONS AND USAGE", None, "Testamol treats test pain."),
        ("5 WARNINGS", None, ""),
        ("5.1 Bleeding", 1, "Child text."),
    ]


def test_a_nameless_part_joins_its_parent() -> None:
    child = section("42229-5", "", "<paragraph>Risk Summary</paragraph>")
    label = parse_label(make_label(section("42228-7", "8.1 Pregnancy", "", child)))

    assert [(s.title, s.text) for s in label.sections] == [("8.1 Pregnancy", "Risk Summary")]


def test_an_unknown_section_code_is_kept() -> None:
    label = parse_label(make_label(section("99999-9", "New section", "Some text")))

    assert (label.sections[0].code, label.sections[0].text) == ("99999-9", "Some text")


def test_units_symbols_and_powers_stay_exact() -> None:
    markup = "<paragraph>Give ≤5 mcg/kg<br/>if platelets &lt; 50 x 10<sup>9</sup>/L</paragraph>"

    assert text_of(markup) == "Give ≤5 mcg/kg\nif platelets < 50 x 10^9/L"


def test_degree_signs_are_not_read_as_powers() -> None:
    markup = """<paragraph>Below 102.5<sup>0</sup>F. Store at 20<sup>0</sup> to 25<sup>0</sup>C
      or 68<sup>o</sup>-77<sup>o</sup>F, not 10<sup>0</sup> to 5.</paragraph>"""

    assert text_of(markup) == "Below 102.5°F. Store at 20° to 25°C or 68°-77°F, not 10^0 to 5."


def test_a_bold_first_row_is_the_header() -> None:
    bold = '<td><content styleCode="bold">{}</content></td>'.format
    row = "<tr><td>Adults</td><td>10 mg</td></tr>"
    table = "<table><tbody><tr>{}{}</tr>{}</tbody></table>".format

    marked = text_of(table(bold("Age"), bold("Dose"), row)).split("\n")
    plain = text_of(table("<td>Children</td>", "<td>5 mg</td>", row)).split("\n")

    assert marked == ["| Age | Dose |", "| --- | --- |", "| Adults | 10 mg |"]
    assert plain == ["| Children | 5 mg |", "| Adults | 10 mg |"]


def test_line_breaks_in_the_file_do_not_split_a_sentence() -> None:
    assert text_of("<paragraph>Take\n   <content>one</content>\n  tablet.</paragraph>") == (
        "Take one tablet."
    )


def test_lists_keep_their_markers_and_levels() -> None:
    markup = """<list listType="ordered"><item>First</item>
      <item>Second<list><item>Detail</item></list></item></list>"""

    assert text_of(markup) == "1. First\n2. Second\n  - Detail"


def test_every_dose_in_a_table_keeps_its_headers() -> None:
    markup = """<table><caption>Table 1</caption>
      <thead><tr><th rowspan="2">Age</th><th colspan="2">Dose</th></tr>
             <tr><th>Day 1</th><th>Day 2</th></tr></thead>
      <tbody><tr><td rowspan="2">Adult</td><td>10 mg</td><td>20 mg</td></tr>
             <tr><td>15 mg</td><td>25 mg</td></tr></tbody></table>"""

    assert text_of(markup).split("\n") == [
        "Table 1",
        "| Age | Dose | Dose |",
        "| Age | Day 1 | Day 2 |",
        "| --- | --- | --- |",
        "| Adult | 10 mg | 20 mg |",
        "| Adult | 15 mg | 25 mg |",
    ]


def test_two_doses_in_one_cell_stay_apart() -> None:
    markup = """<table><tbody><tr><td><paragraph>250 mg</paragraph><paragraph>(half tablet)
      </paragraph><paragraph>500 mg</paragraph></td><td>10.5<br/>7.8</td>
      <td>Placebo<br/>(N=20)</td></tr></tbody></table>"""

    assert text_of(markup) == "| 250 mg (half tablet); 500 mg | 10.5; 7.8 | Placebo (N=20) |"


def test_equal_doses_stay_in_their_columns() -> None:
    markup = """<table><thead><tr><th>Day 1</th><th>Day 2</th></tr></thead>
      <tbody><tr><td colspan="2">Adults</td></tr>
             <tr><td>10 mg</td><td>10 mg</td></tr></tbody></table>"""

    assert text_of(markup).split("\n")[2:] == ["| Adults |", "| 10 mg | 10 mg |"]


def test_text_inside_a_frame_stays_text() -> None:
    markup = """<table><tbody><tr><td><paragraph>Read this.</paragraph>
      <paragraph>Ask your doctor.</paragraph></td></tr></tbody></table>"""

    assert text_of(markup) == "Read this.\n\nAsk your doctor."


def test_a_section_without_a_title_gets_its_official_name() -> None:
    xml = make_label(section("51727-6", "", "Starch")).replace(
        b'code="51727-6"', b'code="51727-6" displayName="OTC - INACTIVE INGREDIENT SECTION"'
    )

    assert parse_label(xml).sections[0].title == "Inactive ingredient"


def test_deleted_text_is_left_out() -> None:
    assert text_of('<paragraph>Now<content revised="delete"> old</content></paragraph>') == "Now"


def test_boxed_warning_is_marked() -> None:
    label = parse_label(make_label(section("34066-1", "WARNING", "Can cause bleeding")))

    assert label.sections[0].is_boxed_warning


def test_a_boxed_warning_that_cannot_be_read_fails_the_label() -> None:
    picture = '<paragraph><renderMultiMedia referencedObject="box"/></paragraph>'

    with pytest.raises(LabelError, match="boxed warning"):
        parse_label(make_label(INDICATIONS + section("34066-1", "WARNING", picture)))


def test_plain_salts_keep_their_own_name() -> None:
    chalk = ingredient("CHALK00001", "CALCIUM CARBONATE", ("ION0000001", "CALCIUM CATION"))

    assert parse_label(make_label(ingredients=chalk)).ingredients[0].moiety_name == (
        "CALCIUM CARBONATE"
    )


@pytest.mark.parametrize(
    ("xml", "message"),
    [
        (b"not xml", "not safe, valid XML"),
        (b'<!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]><d>&x;</d>', "not safe"),
        (make_label().replace(b'<setId root="', b'<setId root="x'), "ID is not valid"),
        (make_label().replace(b'versionNumber value="', b'versionNumber value="x'), "version is"),
        (b"<html/>", "not a drug label"),
        (make_label(kind="50578-4"), "Unsupported document type"),
        (make_label(ingredients=""), "no active ingredient"),
        (make_label(section("34067-9", "", "")), "no text"),
        (make_label(section("51945-4", "PACKAGE", "NDC 123")), "no text"),
    ],
)
def test_bad_files_are_refused(xml: bytes, message: str) -> None:
    with pytest.raises(LabelError, match=message):
        parse_label(xml)


def test_group_key_ignores_order_but_not_the_salt() -> None:
    other = ingredient("SALT000002", "OTHER")
    first = parse_label(make_label(ingredients=TESTAMOL + other))
    second = parse_label(make_label(ingredients=other + TESTAMOL))

    assert first.group_key == second.group_key
    assert first.group_key != parse_label(make_label()).group_key
