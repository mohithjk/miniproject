"""Add pending_pivot_prompt on projects and node_type on nodes.

Revision ID: 0006_circular_pivot_workflow
Revises: 0005_mentor_google_dashboard
Create Date: 2026-12-08
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_circular_pivot_workflow"
down_revision: Union[str, None] = "0005_mentor_google_dashboard"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column(
            "pending_pivot_prompt",
            postgresql.JSONB().with_variant(sa.JSON(), "sqlite"),
            nullable=True,
        ),
    )
    op.add_column(
        "nodes",
        sa.Column(
            "node_type",
            sa.String(length=32),
            nullable=False,
            server_default="task",
        ),
    )


def downgrade() -> None:
    op.drop_column("nodes", "node_type")
    op.drop_column("projects", "pending_pivot_prompt")
