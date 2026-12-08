"""Add Google OAuth user fields and project_mentors watch table.

Revision ID: 0005_mentor_google_dashboard
Revises: 0004_incremental_understanding
Create Date: 2026-12-08
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005_mentor_google_dashboard"
down_revision: Union[str, None] = "0004_incremental_understanding"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column("github_id", existing_type=sa.BigInteger(), nullable=True)
        batch_op.add_column(sa.Column("google_id", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("email", sa.String(length=255), nullable=True))
        batch_op.add_column(
            sa.Column(
                "auth_provider",
                sa.String(length=32),
                nullable=False,
                server_default="github",
            )
        )
        batch_op.add_column(
            sa.Column(
                "account_role",
                sa.String(length=32),
                nullable=False,
                server_default="student",
            )
        )
        batch_op.create_index("ix_users_google_id", ["google_id"], unique=True)
        batch_op.create_index("ix_users_email", ["email"], unique=False)

    op.create_table(
        "project_mentors",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("share_token", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "user_id", name="uq_project_mentors_project_user"),
    )


def downgrade() -> None:
    op.drop_table("project_mentors")
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_index("ix_users_email")
        batch_op.drop_index("ix_users_google_id")
        batch_op.drop_column("account_role")
        batch_op.drop_column("auth_provider")
        batch_op.drop_column("email")
        batch_op.drop_column("google_id")
        batch_op.alter_column("github_id", existing_type=sa.BigInteger(), nullable=False)
