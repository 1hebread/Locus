"""add instance settings table

Revision ID: a9b0c1d2e3f4
Revises: 9a7b6c5d4e3f
Create Date: 2026-12-21 18:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "a9b0c1d2e3f4"
down_revision: Union[str, Sequence[str], None] = "9a7b6c5d4e3f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    # Development runs Base.metadata.create_all on startup, so the table may already exist.
    if not inspector.has_table("instance_settings"):
        op.create_table(
            "instance_settings",
            sa.Column("key", sa.String(length=64), nullable=False),
            sa.Column("value", sa.JSON(), nullable=False),
            sa.PrimaryKeyConstraint("key"),
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("instance_settings"):
        op.drop_table("instance_settings")
