from labels import INDICATIONS, make_label, section

from app.ingest.chunking import MAX_CHARS, chunk_label, split_text
from app.ingest.spl import parse_label


def test_a_chunk_names_its_drug_and_section() -> None:
    child = section("42229-5", "2.1 Adults", "<paragraph>10 mg daily.</paragraph>")
    label = parse_label(make_label(section("34068-7", "2 DOSAGE", "", child), name="Brandex"))

    (chunk,) = chunk_label(label)

    assert chunk.heading == "Brandex (Testamol hydrochloride) > 2 DOSAGE > 2.1 Adults"
    assert chunk.text == "10 mg daily."


def test_chunks_never_cross_sections() -> None:
    label = parse_label(make_label(INDICATIONS + section("34070-3", "4 CONTRA", "None.")))

    assert [chunk.text for chunk in chunk_label(label)] == ["Testamol treats test pain.", "None."]


def test_package_pictures_are_not_searched() -> None:
    label = parse_label(make_label(INDICATIONS + section("51945-4", "PACKAGE", "NDC 123")))

    assert len(label.sections) == 2
    assert len(list(chunk_label(label))) == 1


def test_long_text_splits_without_losing_words() -> None:
    text = "\n\n".join(f"Paragraph {n}. " + "word " * 60 for n in range(30))
    pieces = split_text(text)

    assert " ".join(pieces).split() == text.split()
    assert all(len(piece) <= MAX_CHARS + 200 for piece in pieces)


def test_one_endless_paragraph_still_splits() -> None:
    text = " ".join(f"Sentence number {n} is here." for n in range(500))
    pieces = split_text(text)

    assert " ".join(pieces).split() == text.split()
    assert all(len(piece) <= MAX_CHARS + 200 for piece in pieces)


def test_every_piece_of_a_long_table_has_the_headers() -> None:
    header = "Table 1\n| Weight | Dose |\n| --- | --- |"
    table = header + "".join(f"\n| {n} kg | {n * 2} mg |" for n in range(400))
    pieces = split_text(table)

    assert len(pieces) > 1
    assert all(piece.startswith(header) for piece in pieces)
    assert sum(piece.count(" kg ") for piece in pieces) == 400


def test_a_short_leftover_joins_the_piece_before_it() -> None:
    pieces = split_text("a" * MAX_CHARS + "\n\nshort end")

    assert len(pieces) == 1
