"""Shows what is in the database, and a sample to compare with DailyMed by hand."""

from uuid import UUID

from sqlalchemy import ColumnElement, Engine, Text, cast, func, select, true
from sqlalchemy.orm import Session

from app.db.models import Chunk, Drug, Label, LabelVersion, LoadError, Section

BOXED, OTC, OLDER = "boxed warning", "over the counter", "older layout"
OLDER_PRECAUTIONS = "42232-9"  # Only labels written before the 2006 layout have it.

# The boxed warning, uses, dosage and who should not take it: short enough to check by hand.
SHOWN = {"34066-1", "34067-9", "34068-7", "34070-3"}


def status(engine: Engine) -> str:
    with Session(engine) as session:

        def count(what: type) -> int:
            return session.scalar(select(func.count()).select_from(what)) or 0

        waiting = session.scalar(
            select(func.count()).select_from(Chunk).where(Chunk.embedding.is_(None))
        )
        groups = session.scalar(select(func.count(func.distinct(Label.group_key))))
        lines = [
            f"Drugs: {count(Drug)}",
            f"Labels: {count(Label)} in {groups} groups",
            f"Sections: {count(Section)}",
            f"Chunks: {count(Chunk)}, {waiting} waiting for a vector",
            f"Failed labels: {count(LoadError)}",
        ]
        errors = session.scalars(select(LoadError).order_by(LoadError.set_id))
        lines += [f"  {error.set_id} ({error.step}): {error.reason}" for error in errors]
    return "\n".join(lines)


def sample(engine: Engine, size: int = 10) -> str:
    """Markdown with the parsed text of a few labels, each next to its DailyMed link."""
    has_boxed = LabelVersion.sections.any(Section.is_boxed_warning)
    has_older = LabelVersion.sections.any(Section.code == OLDER_PRECAUTIONS)
    wanted: list[tuple[str, int, ColumnElement[bool]]] = [
        (BOXED, 3, has_boxed),
        (OTC, 2, Label.product_type == "otc"),
        (OLDER, 2, has_older),
        ("any", size, true()),
    ]
    with Session(engine) as session:
        chosen: dict[UUID, tuple[LabelVersion, str]] = {}
        for kind, number, condition in wanted:
            query = (
                select(LabelVersion)
                .join(Label)
                .where(LabelVersion.is_current, condition, LabelVersion.id.not_in(chosen))
                # Looks random, but gives the same labels every time.
                .order_by(func.md5(cast(LabelVersion.id, Text)))
                .limit(min(number, size - len(chosen)))
            )
            chosen.update({version.id: (version, kind) for version in session.scalars(query)})
        parts = [
            "# Check these labels against DailyMed",
            "Open each link, pick a few sections and compare the words, doses and tables.",
            *(_label(version, kind) for version, kind in chosen.values()),
        ]
        return "\n\n".join(parts) + "\n"


def _label(version: LabelVersion, kind: str) -> str:
    label = version.label
    lines = [
        f"## {label.title}",
        f"- Company: {label.company}\n"
        f"- Active ingredient: {', '.join(drug.name for drug in label.drugs)}\n"
        f"- Form and route: {', '.join(label.forms)}; {', '.join(label.routes)}\n"
        f"- Version {version.version_number}, {version.effective_date}\n"
        f"- Why it is here: {kind}\n"
        f"- Source: {label.source_url}",
    ]
    depth: dict[UUID, int] = {}  # Of the sections shown, which are the main ones and their parts
    for section in version.sections:
        if section.code not in SHOWN and section.parent_id not in depth:
            continue
        depth[section.id] = depth[section.parent_id] + 1 if section.parent_id in depth else 3
        heading = f"{'#' * min(depth[section.id], 6)} {section.title}"
        text = section.text if len(section.text) <= 1500 else f"{section.text[:1500]} [...]"
        lines.append(f"{heading} ({section.code})\n\n{text}".rstrip())
    lines.append(f"The database has {len(version.sections)} sections of this label in all.")
    return "\n\n".join(lines)
