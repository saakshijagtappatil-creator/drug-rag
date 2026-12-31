"""Database tables: first the labels, then users and what they do.

IDs are built from the label's own ID, so loading the same label twice changes nothing.
Old versions keep their sections. Only the current version has chunks, so search never finds
outdated text.
"""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    ARRAY,
    CheckConstraint,
    Column,
    Computed,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    MetaData,
    Numeric,
    Table,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

EMBEDDING_DIMENSIONS = 1024

KEYWORDS_SQL = (
    "setweight(to_tsvector('english', heading), 'A') || "
    "setweight(to_tsvector('english', text), 'B')"
)


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {
        str: Text,
        list[str]: ARRAY(Text),
        datetime: DateTime(timezone=True),
    }


label_drugs = Table(
    "label_drugs",
    Base.metadata,
    Column("set_id", ForeignKey("labels.set_id", ondelete="CASCADE"), primary_key=True),
    Column("unii", ForeignKey("drugs.unii"), primary_key=True, index=True),
)


class Drug(Base):
    """An active ingredient, without its salt: metformin, not metformin hydrochloride."""

    __tablename__ = "drugs"

    unii: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(index=True)


class Label(Base):
    """One label, across all its versions."""

    __tablename__ = "labels"
    __table_args__ = (
        CheckConstraint("product_type IN ('rx', 'otc', 'internal')", name="product_type"),
    )

    set_id: Mapped[UUID] = mapped_column(primary_key=True)
    title: Mapped[str]
    company: Mapped[str]
    product_type: Mapped[str]
    forms: Mapped[list[str]]
    routes: Mapped[list[str]]
    # The same ingredient, form and route: near-duplicate labels share this value.
    group_key: Mapped[str] = mapped_column(index=True)
    source_url: Mapped[str]

    drugs: Mapped[list[Drug]] = relationship(secondary=label_drugs, order_by=Drug.name)
    versions: Mapped[list["LabelVersion"]] = relationship(
        back_populates="label", passive_deletes=True
    )


class LabelVersion(Base):
    __tablename__ = "label_versions"
    __table_args__ = (
        UniqueConstraint("set_id", "version_number"),
        Index(
            "uq_label_versions_current",
            "set_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    set_id: Mapped[UUID] = mapped_column(ForeignKey("labels.set_id", ondelete="CASCADE"))
    version_number: Mapped[int]
    effective_date: Mapped[date]
    checksum: Mapped[str]
    parser_version: Mapped[int]
    is_current: Mapped[bool]
    loaded_at: Mapped[datetime] = mapped_column(server_default=func.now())

    label: Mapped[Label] = relationship(back_populates="versions")
    sections: Mapped[list["Section"]] = relationship(
        back_populates="version", order_by="Section.position", passive_deletes=True
    )


class Section(Base):
    __tablename__ = "sections"
    __table_args__ = (UniqueConstraint("version_id", "position"),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    version_id: Mapped[UUID] = mapped_column(ForeignKey("label_versions.id", ondelete="CASCADE"))
    parent_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("sections.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int]
    code: Mapped[str]
    title: Mapped[str]
    text: Mapped[str]
    is_boxed_warning: Mapped[bool]

    version: Mapped[LabelVersion] = relationship(back_populates="sections")


class Chunk(Base):
    """A searchable piece of one section."""

    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("section_id", "position"),
        CheckConstraint("access_level IN ('public', 'restricted')", name="access_level"),
        # Staff-only text is a tiny share, so a search for it must not walk the whole vector index.
        Index("ix_chunks_access_level", "access_level"),
        CheckConstraint("(embedding IS NULL) = (embedding_model IS NULL)", name="embedding_model"),
        Index("ix_chunks_keywords", "keywords", postgresql_using="gin"),
        Index(
            "ix_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    section_id: Mapped[UUID] = mapped_column(ForeignKey("sections.id", ondelete="CASCADE"))
    position: Mapped[int]
    # Drug and section titles, so a chunk that says "the maximum dose" still names its drug.
    heading: Mapped[str]
    text: Mapped[str]
    access_level: Mapped[str] = mapped_column(server_default="public")
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    embedding_model: Mapped[str | None]
    keywords: Mapped[str] = mapped_column(TSVECTOR, Computed(KEYWORDS_SQL, persisted=True))


class LoadError(Base):
    """A label that failed. The row goes away when the label loads."""

    __tablename__ = "load_errors"

    set_id: Mapped[UUID] = mapped_column(primary_key=True)
    step: Mapped[str]
    reason: Mapped[str]
    failed_at: Mapped[datetime] = mapped_column(server_default=func.now())


class UserAccount(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('public', 'pharmacist')", name="role"),
        CheckConstraint("(role = 'pharmacist') = (employee_id IS NOT NULL)", name="employee_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]
    role: Mapped[str]
    # Only pharmacists have one.
    employee_id: Mapped[str | None] = mapped_column(unique=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class LoginSession(Base):
    __tablename__ = "sessions"

    token_hash: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime]


class Thread(Base):
    """Who owns a conversation. LangGraph's own tables hold its text, encrypted."""

    __tablename__ = "threads"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # The role the owner had. Someone who loses the role also loses its answers.
    role: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_used_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Activity(Base):
    """Who did what and when. Questions and answers don't belong here."""

    __tablename__ = "activity_log"

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    # Empty when a login failed before we knew who it was.
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str]
    tools: Mapped[list[str]]
    result: Mapped[str]
    milliseconds: Mapped[int | None]


class ModelSpend(Base):
    """One paid model call. The highest possible cost is written before the call is made."""

    __tablename__ = "model_spend"
    __table_args__ = (CheckConstraint("dollars >= 0", name="dollars"),)

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    at: Mapped[datetime] = mapped_column(server_default=func.now())
    model: Mapped[str]
    dollars: Mapped[Decimal] = mapped_column(Numeric(12, 8))
