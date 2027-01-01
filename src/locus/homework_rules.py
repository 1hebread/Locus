from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from locus.instance_settings import is_school_date
from locus.models.homework import Homework
from locus.models.lesson import Lesson
from locus.models.subject import Subject

LESSON_SLOT_TAKEN = "На этот урок уже записано домашнее задание на эту дату"
LESSON_SUBJECT_MISMATCH = "Предмет задания не совпадает с предметом урока"
HOMEWORK_TITLE_MAX_LENGTH = 200


async def subject_has_subgroups(db: AsyncSession, subject: Subject) -> bool:
    """Whether the subject is split into subgroups (teacher2 or subgroup lessons)."""
    if subject.teacher2_name and subject.teacher2_name.strip():
        return True
    result = await db.execute(
        select(Lesson.id)
        .where(Lesson.subject_id == subject.id, Lesson.subgroup.is_not(None))
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


def homework_date_error(value: date) -> str | None:
    """Reject due dates on days that are not active school days."""
    if is_school_date(value):
        return None
    weekday = value.isoweekday()
    if weekday == 7:
        return "Нельзя записать домашнее задание на воскресенье"
    if weekday == 6:
        return "Нельзя записать домашнее задание на субботу"
    return "Нельзя записать домашнее задание на нешкольный день"


async def lesson_homework_exists(
    db: AsyncSession,
    lesson_id: int,
    due_date: date,
    exclude_id: int | None = None,
) -> bool:
    """A lesson holds at most one assignment per due date."""
    stmt = select(Homework.id).where(
        Homework.lesson_id == lesson_id,
        Homework.due_date == due_date,
    )
    if exclude_id is not None:
        stmt = stmt.where(Homework.id != exclude_id)
    return (await db.execute(stmt.limit(1))).scalar_one_or_none() is not None
