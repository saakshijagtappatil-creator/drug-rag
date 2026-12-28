"""Drug labels: labels, versions, sections and searchable chunks.

The downgrade removes these tables and everything in them.

Revision ID: 0001
Revises: nothing
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "drugs",
        sa.Column("unii", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("unii", name=op.f("pk_drugs")),
    )
    op.create_index(op.f("ix_drugs_name"), "drugs", ["name"], unique=False)
    op.create_table(
        "labels",
        sa.Column("set_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("company", sa.Text(), nullable=False),
        sa.Column("product_type", sa.Text(), nullable=False),
        sa.Column("forms", sa.ARRAY(sa.Text()), nullable=False),
        sa.Column("routes", sa.ARRAY(sa.Text()), nullable=False),
        sa.Column("group_key", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.CheckConstraint("product_type IN ('rx', 'otc')", name=op.f("ck_labels_product_type")),
        sa.PrimaryKeyConstraint("set_id", name=op.f("pk_labels")),
    )
    op.create_index(op.f("ix_labels_group_key"), "labels", ["group_key"], unique=False)
    op.create_table(
        "load_errors",
        sa.Column("set_id", sa.Uuid(), nullable=False),
        sa.Column("step", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "failed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("set_id", name=op.f("pk_load_errors")),
    )
    op.create_table(
        "label_drugs",
        sa.Column("set_id", sa.Uuid(), nullable=False),
        sa.Column("unii", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["set_id"],
            ["labels.set_id"],
            name=op.f("fk_label_drugs_set_id_labels"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["unii"], ["drugs.unii"], name=op.f("fk_label_drugs_unii_drugs")),
        sa.PrimaryKeyConstraint("set_id", "unii", name=op.f("pk_label_drugs")),
    )
    op.create_index(op.f("ix_label_drugs_unii"), "label_drugs", ["unii"], unique=False)
    op.create_table(
        "label_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("set_id", sa.Uuid(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("checksum", sa.Text(), nullable=False),
        sa.Column("parser_version", sa.Integer(), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column(
            "loaded_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["set_id"],
            ["labels.set_id"],
            name=op.f("fk_label_versions_set_id_labels"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_label_versions")),
        sa.UniqueConstraint("set_id", "version_number", name=op.f("uq_label_versions_set_id")),
    )
    op.create_index(
        "uq_label_versions_current",
        "label_versions",
        ["set_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_table(
        "sections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("is_boxed_warning", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["sections.id"],
            name=op.f("fk_sections_parent_id_sections"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["label_versions.id"],
            name=op.f("fk_sections_version_id_label_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sections")),
        sa.UniqueConstraint("version_id", "position", name=op.f("uq_sections_version_id")),
    )
    op.create_index(op.f("ix_sections_parent_id"), "sections", ["parent_id"], unique=False)
    op.create_table(
        "chunks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("section_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("heading", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("access_level", sa.Text(), server_default="public", nullable=False),
        sa.Column("embedding", Vector(1024), nullable=True),
        sa.Column("embedding_model", sa.Text(), nullable=True),
        sa.Column(
            "keywords",
            postgresql.TSVECTOR(),
            sa.Computed(
                "setweight(to_tsvector('english', heading), 'A') || "
                "setweight(to_tsvector('english', text), 'B')",
                persisted=True,
            ),
            nullable=False,
        ),
        sa.CheckConstraint(
            "access_level IN ('public', 'restricted')", name=op.f("ck_chunks_access_level")
        ),
        sa.CheckConstraint(
            "(embedding IS NULL) = (embedding_model IS NULL)",
            name=op.f("ck_chunks_embedding_model"),
        ),
        sa.ForeignKeyConstraint(
            ["section_id"],
            ["sections.id"],
            name=op.f("fk_chunks_section_id_sections"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chunks")),
        sa.UniqueConstraint("section_id", "position", name=op.f("uq_chunks_section_id")),
    )
    op.create_index(
        "ix_chunks_embedding",
        "chunks",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        "ix_chunks_keywords", "chunks", ["keywords"], unique=False, postgresql_using="gin"
    )


def downgrade() -> None:
    op.drop_index("ix_chunks_keywords", table_name="chunks")
    op.drop_index("ix_chunks_embedding", table_name="chunks")
    op.drop_table("chunks")
    op.drop_index(op.f("ix_sections_parent_id"), table_name="sections")
    op.drop_table("sections")
    op.drop_index("uq_label_versions_current", table_name="label_versions")
    op.drop_table("label_versions")
    op.drop_index(op.f("ix_label_drugs_unii"), table_name="label_drugs")
    op.drop_table("label_drugs")
    op.drop_table("load_errors")
    op.drop_index(op.f("ix_labels_group_key"), table_name="labels")
    op.drop_table("labels")
    op.drop_index(op.f("ix_drugs_name"), table_name="drugs")
    op.drop_table("drugs")
    op.execute("DROP EXTENSION vector")
