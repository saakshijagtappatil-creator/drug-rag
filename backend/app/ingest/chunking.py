"""Splits sections into pieces for search. A piece never crosses a section."""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from app.ingest.spl import PACKAGE, ParsedLabel, ParsedSection

# About 500 tokens of label text.
MAX_CHARS = 2000
# A last piece shorter than this joins the piece before it.
MIN_CHARS = 200

# Kept with the label, but not searched: pictures of the box, and a list of what changed.
NOT_SEARCHED = {PACKAGE, "43683-2"}


@dataclass(frozen=True)
class ParsedChunk:
    section: int
    position: int
    heading: str
    text: str


def chunk_label(label: ParsedLabel) -> Iterator[ParsedChunk]:
    for section in label.sections:
        path = _path(label, section)
        if not section.text or any(part.code in NOT_SEARCHED for part in path):
            continue
        drugs = " and ".join(item.name.capitalize() for item in label.ingredients)
        name = (
            label.title
            if drugs.casefold() in label.title.casefold()
            else (f"{label.title} ({drugs})")
        )
        heading = " > ".join([name, *(part.title for part in path)])
        for position, text in enumerate(split_text(section.text)):
            yield ParsedChunk(section.position, position, heading, text)


def _path(label: ParsedLabel, section: ParsedSection) -> list[ParsedSection]:
    path = [section]
    while path[0].parent is not None:
        path.insert(0, label.sections[path[0].parent])
    return path


def split_text(text: str) -> list[str]:
    pieces: list[str] = []
    current = ""
    for block in text.split("\n\n"):
        for part in _split_block(block):
            if current and len(current) + len(part) + 2 > MAX_CHARS:
                pieces.append(current)
                current = part
            else:
                current = f"{current}\n\n{part}" if current else part
    if pieces and len(current) < MIN_CHARS:
        pieces[-1] = f"{pieces[-1]}\n\n{current}"
    elif current:
        pieces.append(current)
    return pieces


def _split_block(block: str) -> list[str]:
    if len(block) <= MAX_CHARS:
        return [block]
    lines = block.split("\n")
    # Every piece of a long table starts with the table's title and headers.
    rule = next((index for index, line in enumerate(lines) if line.startswith("| ---")), None)
    header = lines[: rule + 1] if rule is not None else []
    if len("\n".join(header)) > MAX_CHARS // 2:
        header = []
    units = [unit for line in lines[len(header) :] for unit in _split_line(line)]

    pieces: list[str] = []
    current = list(header)
    for unit in units:
        if len(current) > len(header) and len("\n".join([*current, unit])) > MAX_CHARS:
            pieces.append("\n".join(current))
            current = list(header)
        current.append(unit)
    pieces.append("\n".join(current))
    return pieces


def _split_line(line: str) -> list[str]:
    if len(line) <= MAX_CHARS or line.startswith("|"):
        return [line]  # A table row stays whole, so a dose keeps its row name.
    units: list[str] = []
    for sentence in re.split(r"(?<=[.;:])\s+", line):
        if units and len(units[-1]) + len(sentence) < MAX_CHARS // 2:
            units[-1] = f"{units[-1]} {sentence}"
        else:
            units.append(sentence)
    return units
