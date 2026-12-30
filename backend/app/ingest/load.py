"""Saves parsed labels in Postgres. Loading the same file again changes nothing."""

import enum
from uuid import UUID, uuid5

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.orm import Session

from app.db.models import Chunk, Drug, Label, LabelVersion, LoadError, Section, label_drugs
from app.ingest.chunking import ParsedChunk, chunk_label
from app.ingest.spl import PARSER_VERSION, ParsedLabel

# (heading, text) -> (vector, model name)
type Vectors = dict[tuple[str, str], tuple[list[float] | None, str | None]]

INTERNAL = "internal"


class Outcome(enum.StrEnum):
    ADDED = "added"
    UPDATED = "updated"
    UNCHANGED = "unchanged"
    OLDER = "older version"


def load_label(session: Session, label: ParsedLabel) -> Outcome:
    # Two loads of the same label wait for each other instead of clashing.
    session.execute(select(func.pg_advisory_xact_lock(label.set_id.int % 2**63)))
    known = {
        version.version_number: version
        for version in session.scalars(
            select(LabelVersion).where(LabelVersion.set_id == label.set_id)
        )
    }
    same = known.get(label.version_number)
    if same and same.checksum == label.checksum and same.parser_version == PARSER_VERSION:
        clear_error(session, label.set_id)
        return Outcome.UNCHANGED

    is_current = label.version_number >= max(known, default=0)
    vectors = _vectors(session, label.set_id) if is_current else {}
    if is_current:
        _save_label(session, label)
        _retire_versions(session, label.set_id)
    if same:
        session.execute(delete(LabelVersion).where(LabelVersion.id == same.id))
    _save_version(session, label, is_current, vectors)
    clear_error(session, label.set_id)
    if not is_current:
        return Outcome.OLDER
    return Outcome.UPDATED if known else Outcome.ADDED


def _save_label(session: Session, label: ParsedLabel) -> None:
    drugs = {item.moiety_unii: item.moiety_name.lower() for item in label.ingredients}
    # The same order every time, so two loads can't block each other.
    for unii, name in sorted(drugs.items()):
        session.execute(
            upsert(Drug)
            .values(unii=unii, name=name)
            .on_conflict_do_nothing(index_elements=["unii"])
        )
    values = {
        "title": label.title,
        "company": label.company,
        "product_type": label.product_type,
        "forms": list(label.forms),
        "routes": list(label.routes),
        "group_key": label.group_key,
        "source_url": label.source_url,
    }
    session.execute(
        upsert(Label)
        .values(set_id=label.set_id, **values)
        .on_conflict_do_update(index_elements=["set_id"], set_=values)
    )
    session.execute(delete(label_drugs).where(label_drugs.c.set_id == label.set_id))
    if drugs:  # The staff manual isn't about one drug.
        session.execute(
            insert(label_drugs), [{"set_id": label.set_id, "unii": unii} for unii in sorted(drugs)]
        )


def _vectors(session: Session, set_id: UUID) -> Vectors:
    """Vectors of the current text. A chunk that stays the same doesn't need a new one."""
    rows = session.execute(
        select(Chunk.heading, Chunk.text, Chunk.embedding, Chunk.embedding_model)
        .join(Section, Section.id == Chunk.section_id)
        .join(LabelVersion, LabelVersion.id == Section.version_id)
        .where(LabelVersion.set_id == set_id, Chunk.embedding.is_not(None))
    )
    return {(row.heading, row.text): (row.embedding, row.embedding_model) for row in rows}


def _retire_versions(session: Session, set_id: UUID) -> None:
    """Keeps the old text for reference, but takes it out of search."""
    old = select(LabelVersion.id).where(LabelVersion.set_id == set_id)
    session.execute(
        delete(Chunk).where(
            Chunk.section_id.in_(select(Section.id).where(Section.version_id.in_(old)))
        ),
        execution_options={"synchronize_session": False},
    )
    session.execute(
        update(LabelVersion).where(LabelVersion.set_id == set_id).values(is_current=False),
        execution_options={"synchronize_session": False},
    )


def _save_version(session: Session, label: ParsedLabel, is_current: bool, vectors: Vectors) -> None:
    version_id = uuid5(label.set_id, f"version {label.version_number}")

    def section_id(position: int) -> UUID:
        return uuid5(version_id, f"section {position}")

    session.execute(
        insert(LabelVersion).values(
            id=version_id,
            set_id=label.set_id,
            version_number=label.version_number,
            effective_date=label.effective_date,
            checksum=label.checksum,
            parser_version=PARSER_VERSION,
            is_current=is_current,
        )
    )
    session.execute(
        insert(Section),
        [
            {
                "id": section_id(section.position),
                "version_id": version_id,
                "parent_id": None if section.parent is None else section_id(section.parent),
                "position": section.position,
                "code": section.code,
                "title": section.title,
                "text": section.text,
                "is_boxed_warning": section.is_boxed_warning,
            }
            for section in label.sections
        ],
    )
    chunks: list[ParsedChunk] = list(chunk_label(label)) if is_current else []
    if chunks:
        session.execute(
            insert(Chunk),
            [
                {
                    "id": uuid5(section_id(chunk.section), f"chunk {chunk.position}"),
                    "section_id": section_id(chunk.section),
                    "position": chunk.position,
                    "heading": chunk.heading,
                    "text": chunk.text,
                    # Decided here only, so a staff document can't be loaded as public.
                    "access_level": "restricted" if label.product_type == INTERNAL else "public",
                    "embedding": vector,
                    "embedding_model": model,
                }
                for chunk in chunks
                for vector, model in [vectors.get((chunk.heading, chunk.text), (None, None))]
            ],
        )


def record_error(session: Session, set_id: UUID, step: str, reason: str) -> None:
    values = {"step": step, "reason": reason, "failed_at": func.now()}
    session.execute(
        upsert(LoadError)
        .values(set_id=set_id, **values)
        .on_conflict_do_update(index_elements=["set_id"], set_=values)
    )


def clear_error(session: Session, set_id: UUID) -> None:
    session.execute(delete(LoadError).where(LoadError.set_id == set_id))
