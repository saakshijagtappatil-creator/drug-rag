"""Users, logins, conversations, the activity log, paid model costs and the staff manual.

The downgrade removes the new tables, everything in them, and the staff manual. The FDA labels stay.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

LANGGRAPH_TABLES = (
    "checkpoint_writes",
    "checkpoint_blobs",
    "checkpoints",
    "checkpoint_migrations",
)


def upgrade() -> None:
    op.drop_constraint(op.f("ck_labels_product_type"), "labels")
    op.create_check_constraint(
        op.f("ck_labels_product_type"), "labels", "product_type IN ('rx', 'otc', 'internal')"
    )
    op.create_index(op.f("ix_chunks_access_level"), "chunks", ["access_level"])
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("employee_id", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("role IN ('public', 'pharmacist')", name=op.f("ck_users_role")),
        sa.CheckConstraint(
            "(role = 'pharmacist') = (employee_id IS NOT NULL)", name=op.f("ck_users_employee_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("name", name=op.f("uq_users_name")),
        sa.UniqueConstraint("employee_id", name=op.f("uq_users_employee_id")),
    )
    op.create_table(
        "sessions",
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_sessions_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("token_hash", name=op.f("pk_sessions")),
    )
    op.create_index(op.f("ix_sessions_user_id"), "sessions", ["user_id"])
    op.create_table(
        "threads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_used_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_threads_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_threads")),
    )
    op.create_index(op.f("ix_threads_user_id"), "threads", ["user_id"])
    op.create_table(
        "activity_log",
        sa.Column("id", sa.Integer(), sa.Identity(always=True), nullable=False),
        sa.Column(
            "at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("tools", sa.ARRAY(sa.Text()), nullable=False),
        sa.Column("result", sa.Text(), nullable=False),
        sa.Column("milliseconds", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_activity_log_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_activity_log")),
    )
    op.create_index(op.f("ix_activity_log_at"), "activity_log", ["at"])
    op.create_table(
        "model_spend",
        sa.Column("id", sa.Integer(), sa.Identity(always=True), nullable=False),
        sa.Column(
            "at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("dollars", sa.Numeric(12, 8), nullable=False),
        sa.CheckConstraint("dollars >= 0", name=op.f("ck_model_spend_dollars")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_spend")),
    )
    # LangGraph's own tables, made by LangGraph. A later version that changes them needs a
    # migration here that calls setup() again.
    with op.get_context().autocommit_block():
        connection = op.get_bind().connection.driver_connection
        assert connection is not None  # noqa: S101
        before = connection.row_factory
        connection.row_factory = dict_row
        PostgresSaver(connection).setup()
        connection.row_factory = before


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM model_spend)")):
        # The $3 limit is for the whole project. Forgetting what was spent would start it again.
        raise RuntimeError("Paid model calls are recorded, so this change can't be undone.")
    for table in LANGGRAPH_TABLES:
        op.drop_table(table)
    op.drop_table("model_spend")
    op.drop_table("activity_log")
    op.drop_table("threads")
    op.drop_table("sessions")
    op.drop_table("users")
    op.drop_index(op.f("ix_chunks_access_level"), table_name="chunks")
    op.execute("DELETE FROM labels WHERE product_type = 'internal'")
    op.drop_constraint(op.f("ck_labels_product_type"), "labels")
    op.create_check_constraint(
        op.f("ck_labels_product_type"), "labels", "product_type IN ('rx', 'otc')"
    )
