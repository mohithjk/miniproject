"""Add project summary storage and summary status fields.

Revision ID: 0003_project_summaries
Revises: 0002_invites
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_project_summaries"
down_revision: Union[str, None] = "0002_invites"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("summary_confirmed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "projects",
        sa.Column(
            "summary_status",
            sa.String(length=50),
            server_default="pending_confirmation",
            nullable=False,
        ),
    )
    op.add_column("projects", sa.Column("confirmed_by", sa.String(length=255), nullable=True))
    op.add_column("projects", sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True))

    # Keep previously approved projects marked confirmed so existing trees remain accessible
    op.execute(
        "UPDATE projects SET summary_confirmed = true, summary_status = 'confirmed' WHERE plan_status = 'approved'"
    )

    json_type = postgresql.JSONB().with_variant(sa.JSON(), "sqlite")
    op.create_table(
        "project_summaries",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("project_name", sa.String(length=255), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False, server_default=""),
        sa.Column("problem_solved", sa.Text(), nullable=False, server_default=""),
        sa.Column("features", json_type, nullable=False),
        sa.Column("tech_stack", json_type, nullable=False),
        sa.Column("work_by_role", json_type, nullable=False),
        sa.Column("uncertain_items", json_type, nullable=False),
        sa.Column("confidence", sa.String(length=20), nullable=False, server_default="medium"),
        sa.Column("confidence_reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("readme_raw", sa.Text(), nullable=True),
        sa.Column("readme_last_updated", sa.String(length=255), nullable=True),
        sa.Column("is_truncated", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_empty", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("detected_language", sa.String(length=100), nullable=True, server_default="English"),
        sa.Column("edited_by_user", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("edited_sections", json_type, nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "version", name="uq_project_summaries_project_version"),
    )
    op.create_index("ix_project_summaries_project_id", "project_summaries", ["project_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_project_summaries_project_id", table_name="project_summaries")
    op.drop_table("project_summaries")
    op.drop_column("projects", "confirmed_at")
    op.drop_column("projects", "confirmed_by")
    op.drop_column("projects", "summary_status")
    op.drop_column("projects", "summary_confirmed")
