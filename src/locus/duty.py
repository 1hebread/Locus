from datetime import timedelta
from typing import Any, Dict, List

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from locus.constants import (
    ATTENDANCE_MISSING_STATUSES,
    DAY_NAMES,
    get_current_date,
    relative_day_label,
)
from locus.instance_settings import get_school_days
from locus.models.attendance import AttendanceRecord
from locus.models.duty_entry import DutyEntry
from locus.models.student import Student


async def load_active_students(db: AsyncSession) -> List[Student]:
    """Active class roster, alphabetical by full name."""
    result = await db.execute(select(Student).where(Student.is_active == True))
    students = list(result.scalars().all())
    students.sort(key=lambda student: student.full_name.casefold())
    return students


async def load_duty_days(db: AsyncSession) -> List[Dict[str, Any]]:
    """The configured school weekdays with their duty students.

    Entries are alphabetical by full name. `absent` is set only for today's
    card, from today's attendance marks.
    """
    school_days = get_school_days()
    today = get_current_date()
    today_num = today.isoweekday()

    rows = (
        await db.execute(
            select(DutyEntry.day_of_week, Student.id, Student.full_name)
            .join(Student, Student.id == DutyEntry.student_id)
        )
    ).all()

    absent_ids = set(
        (
            await db.execute(
                select(AttendanceRecord.student_id).where(
                    AttendanceRecord.attendance_date == today,
                    AttendanceRecord.status.in_(
                        [status.value for status in ATTENDANCE_MISSING_STATUSES]
                    ),
                )
            )
        ).scalars().all()
    )

    entries_by_day: Dict[int, List[Dict[str, Any]]] = {num: [] for num in school_days}
    for day_of_week, student_id, full_name in rows:
        if day_of_week not in entries_by_day:
            continue
        entries_by_day[day_of_week].append(
            {
                "student_id": student_id,
                "full_name": full_name,
                "absent": day_of_week == today_num and student_id in absent_ids,
            }
        )

    days = []
    for day_num in school_days:
        # The roster repeats every week: label relative to the nearest occurrence.
        delta = (day_num - today_num + 3) % 7 - 3
        entries = sorted(
            entries_by_day[day_num],
            key=lambda entry: entry["full_name"].casefold(),
        )
        days.append(
            {
                "day_of_week": day_num,
                "name": DAY_NAMES[day_num],
                "entries": entries,
                "is_today": day_num == today_num,
                "relative_label": relative_day_label(today + timedelta(days=delta), today),
            }
        )
    return days


async def unknown_student_ids(db: AsyncSession, student_ids: List[int]) -> List[int]:
    """Ids that are not active class roster students (missing or archived)."""
    if not student_ids:
        return []
    found = set(
        (
            await db.execute(
                select(Student.id).where(
                    Student.id.in_(student_ids),
                    Student.is_active == True,
                )
            )
        ).scalars().all()
    )
    return [student_id for student_id in dict.fromkeys(student_ids) if student_id not in found]


async def set_duty_students(
    db: AsyncSession, day_of_week: int, student_ids: List[int]
) -> None:
    """Replace one weekday's duty list; the caller commits."""
    await db.execute(delete(DutyEntry).where(DutyEntry.day_of_week == day_of_week))
    for student_id in dict.fromkeys(student_ids):
        db.add(DutyEntry(day_of_week=day_of_week, student_id=student_id))
