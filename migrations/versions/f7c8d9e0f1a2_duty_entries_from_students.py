"""replace duty text with duty entries linked to students

Revision ID: f7c8d9e0f1a2
Revises: f4a5b6c7d8e9
Create Date: 2026-12-21 12:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "f7c8d9e0f1a2"
down_revision: Union[str, Sequence[str], None] = "f4a5b6c7d8e9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())

    # Duty roster is now picked from the class roster; old free-text rosters
    # cannot be matched to students and are dropped.
    if inspector.has_table("duty_days"):
        op.drop_table("duty_days")

    # Development runs Base.metadata.create_all on startup, so the table may already exist.
    if not inspector.has_table("duty_entries"):
        op.create_table(
            "duty_entries",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("day_of_week", sa.Integer(), nullable=False),
            sa.Column("student_id", sa.Integer(), nullable=False),
            sa.ForeignKeyConstraint(["student_id"], ["students.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "day_of_week",
                "student_id",
                name="uq_duty_entries_day_student",
            ),
        )
        op.create_index(op.f("ix_duty_entries_id"), "duty_entries", ["id"], unique=False)
        op.create_index(
            op.f("ix_duty_entries_day_of_week"),
            "duty_entries",
            ["day_of_week"],
            unique=False,
        )
        op.create_index(
            op.f("ix_duty_entries_student_id"),
            "duty_entries",
            ["student_id"],
            unique=False,
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("duty_entries"):
        op.drop_table("duty_entries")
    if not inspector.has_table("duty_days"):
        op.create_table(
            "duty_days",
            sa.Column("day_of_week", sa.Integer(), nullable=False),
            sa.Column("text", sa.Text(), nullable=True),
            sa.PrimaryKeyConstraint("day_of_week"),
        )
