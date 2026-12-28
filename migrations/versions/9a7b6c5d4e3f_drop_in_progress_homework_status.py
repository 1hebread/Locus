"""drop IN_PROGRESS homework status

Revision ID: 9a7b6c5d4e3f
Revises: f7c8d9e0f1a2
Create Date: 2026-12-28 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.sql import column, table


# revision identifiers, used by Alembic.
revision: str = "9a7b6c5d4e3f"
down_revision: Union[str, Sequence[str], None] = "f7c8d9e0f1a2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    completions = table(
        "homework_completions",
        column("status", sa.String(length=20)),
    )
    op.execute(
        completions.update()
        .where(completions.c.status == "IN_PROGRESS")
        .values(status="TODO")
    )


def downgrade() -> None:
    pass
