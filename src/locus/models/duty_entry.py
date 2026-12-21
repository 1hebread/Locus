from sqlalchemy import ForeignKey, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from locus.database import Base


class DutyEntry(Base):
    """One student on duty on one school weekday."""

    __tablename__ = "duty_entries"
    __table_args__ = (
        UniqueConstraint(
            "day_of_week",
            "student_id",
            name="uq_duty_entries_day_student",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    day_of_week: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    # Deleting a student removes them from the roster
    student_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("students.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
