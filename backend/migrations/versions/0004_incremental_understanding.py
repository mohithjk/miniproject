"""Add incremental understanding and parent_node_id columns.

Revision ID: 0004_incremental_understanding
Revises: 0003_project_summaries, 0002_project_invites
Create Date: 2026-12-08
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_incremental_understanding"
down_revision: Union[str, tuple[str, ...], None] = (
    "0003_project_summaries",
    "0002_project_invites",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column(
            "repository_context",
            postgresql.JSONB().with_variant(sa.JSON(), "sqlite"),
            nullable=True,
        ),
    )
    op.add_column(
        "projects",
        sa.Column(
            "project_understanding",
            postgresql.JSONB().with_variant(sa.JSON(), "sqlite"),
            nullable=True,
        ),
    )
    op.add_column(
        "projects",
        sa.Column(
            "understanding_confirmed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    with op.batch_alter_table("nodes") as batch_op:
        batch_op.add_column(sa.Column("parent_node_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_nodes_parent_node_id_nodes",
            "nodes",
            ["parent_node_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("nodes") as batch_op:
        batch_op.drop_constraint("fk_nodes_parent_node_id_nodes", type_="foreignkey")
        batch_op.drop_column("parent_node_id")
    op.drop_column("projects", "understanding_confirmed")
    op.drop_column("projects", "project_understanding")
    op.drop_column("projects", "repository_context")
