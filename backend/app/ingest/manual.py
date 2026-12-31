"""Loads the staff manual: `make load-manual`.

The text is kept in the repo, because the source is one public page that can change. It is loaded
like a label, with its own type, and that type makes every piece of it staff-only.
"""

import hashlib
import re
from datetime import date
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.ingest.embedding import BgeM3, count_missing, embed_missing
from app.ingest.load import INTERNAL, Outcome, load_label
from app.ingest.spl import ParsedLabel, ParsedSection

MANUAL_FILE = Path(__file__).parent / "data" / "staff_manual.md"
SOURCE = "https://www.ihs.gov/ihm/pc/part-3/p3c7/"
TITLE = "US government pharmacy manual (IHS)"
PUBLISHED = date(2023, 8, 10)
HEADING = re.compile(r"^(##|###) (\S+) (.+)$", re.MULTILINE)


class StaffManual(ParsedLabel):
    @property
    def source_url(self) -> str:
        return SOURCE

    @property
    def group_key(self) -> str:
        return "staff manual"


def read_manual(text: str) -> StaffManual:
    # Text, level, number, title, text, level, number, title, text...
    [_, *parts] = HEADING.split(text)
    sections: list[ParsedSection] = []
    chapter: int | None = None
    for level, number, title, body in zip(*(parts[start::4] for start in range(4)), strict=True):
        position = len(sections)
        if level == "##":
            chapter = position
        sections.append(
            ParsedSection(
                position=position,
                parent=None if level == "##" else chapter,
                code=number,
                title=f"{number} {title}",
                text=body.strip(),
                is_boxed_warning=False,
            )
        )
    return StaffManual(
        set_id=uuid5(NAMESPACE_URL, SOURCE),
        version_number=int(PUBLISHED.strftime("%Y%m%d")),
        effective_date=PUBLISHED,
        title=TITLE,
        company="Indian Health Service",
        product_type=INTERNAL,
        ingredients=(),
        forms=(),
        routes=(),
        sections=tuple(sections),
        checksum=hashlib.sha256(text.encode()).hexdigest(),
        approvals=frozenset(),
    )


def load_manual(engine: Engine) -> Outcome:
    with Session(engine) as session, session.begin():
        return load_label(session, read_manual(MANUAL_FILE.read_text()))


def main() -> None:
    from app.db.session import get_engine

    engine = get_engine()
    print(f"{TITLE}: {load_manual(engine)}.")
    if count_missing(engine, BgeM3.name):
        embed_missing(engine, BgeM3())


if __name__ == "__main__":
    main()
