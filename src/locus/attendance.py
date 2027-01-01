from dataclasses import dataclass
from datetime import date
from typing import Iterable

from sqlalchemy import and_, delete, literal, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from locus.constants import (
    ATTENDANCE_ABSENCE_STATUSES,
    AttendanceStatus,
    DAY_NAMES,
    get_current_date,
)
from locus.instance_settings import is_school_date
from locus.models.attendance import AttendanceRecord, get_utc_now
from locus.models.duty_entry import DutyEntry
from locus.models.student import Student
from locus.models.vacation import Vacation
from locus.schemas.attendance import (
    AttendanceCounts,
    AttendanceDayOut,
    AttendanceMarkIn,
    AttendanceStudentOut,
)
from locus.schemas.vacation import VacationOut

MAX_STUDENT_NAME_LENGTH = 255
MAX_ROSTER_TEXT_LENGTH = 20_000

ABSENT_REPORT_REASONS = {
    AttendanceStatus.TRUANT.value: "прогул",
    AttendanceStatus.ABSENT_UNKNOWN.value: "неизвестно",
    AttendanceStatus.RELEASED.value: "отпустили",
    AttendanceStatus.LEFT.value: "ушёл",
    AttendanceStatus.EXCUSED.value: "уважительная причина",
    AttendanceStatus.SICK.value: "болеет",
}

_UNSET = object()

# shortcut: in-process day versions work only with a single uvicorn worker
# (render.yaml). Use LISTEN/NOTIFY or Redis if the app is scaled out.
_day_versions: dict[date, int] = {}


def day_version(target: date) -> int:
    return _day_versions.get(target, 0)


def bump_day_version(target: date) -> None:
    _day_versions[target] = _day_versions.get(target, 0) + 1


@dataclass
class DaySummary:
    date: date
    is_editable: bool
    counts: AttendanceCounts
    absent_report: str


class RosterTextError(ValueError):
    """Raised when the pasted class roster cannot be parsed."""


def parse_roster_text(text: str) -> list[str]:
    """Split a textarea into unique full names, preserving their order."""
    if len(text) > MAX_ROSTER_TEXT_LENGTH:
        raise RosterTextError("text_too_long")

    names: list[str] = []
    for raw_line in text.splitlines():
        name = " ".join(raw_line.split())
        if not name:
            continue
        if len(name) > MAX_STUDENT_NAME_LENGTH:
            raise RosterTextError("name_too_long")
        if name not in names:
            names.append(name)
    return names


async def sync_roster(db: AsyncSession, text: str) -> None:
    """Reconcile the class roster with textarea contents.

    Existing names keep their id (and attendance history); missing names are
    archived rather than deleted; archived names are reactivated if they return.
    """
    names = parse_roster_text(text)
    # shortcut: full names are encrypted (random ciphertext), so the DB cannot
    # enforce uniqueness; two simultaneous roster saves can insert the same
    # student twice. Add a deterministic name hash if multiple editors become common.
    result = await db.execute(select(Student))
    existing = {student.full_name: student for student in result.scalars().all()}

    for name in names:
        student = existing.get(name)
        if student:
            student.is_active = True
        else:
            db.add(Student(full_name=name))

    archived_ids = []
    for name, student in existing.items():
        if name not in names:
            student.is_active = False
            archived_ids.append(student.id)

    # Removed students also drop out of the duty roster
    if archived_ids:
        await db.execute(delete(DutyEntry).where(DutyEntry.student_id.in_(archived_ids)))


async def find_vacation(db: AsyncSession, target: date) -> Vacation | None:
    return (
        await db.execute(
            select(Vacation)
            .where(Vacation.start_date <= target, Vacation.end_date >= target)
            .order_by(Vacation.start_date)
            .limit(1)
        )
    ).scalars().first()


def _new_counts() -> dict[str, int]:
    return {
        AttendanceStatus.PRESENT.value: 0,
        AttendanceStatus.TRUANT.value: 0,
        AttendanceStatus.LATE.value: 0,
        AttendanceStatus.EXCUSED.value: 0,
        AttendanceStatus.SICK.value: 0,
    }


def _add_count(counts: dict[str, int], status: str | None, absence_values: set[str]) -> bool:
    """Count one status; return False when the student counts as unmarked."""
    if status in absence_values:
        status = AttendanceStatus.TRUANT.value
    if status in counts:
        counts[status] += 1
        return True
    return False


async def load_students_with_statuses(
    db: AsyncSession, target: date
) -> list[tuple[Student, str | None]]:
    """Visible students (active plus archived marked on the date) with their status."""
    result = await db.execute(
        select(Student, AttendanceRecord.status)
        .outerjoin(
            AttendanceRecord,
            and_(
                AttendanceRecord.student_id == Student.id,
                AttendanceRecord.attendance_date == target,
            ),
        )
        .where(or_(Student.is_active == True, AttendanceRecord.id.is_not(None)))
    )
    rows = list(result.all())
    # Full names are Fernet-encrypted, so SQL ordering would sort ciphertext.
    rows.sort(key=lambda row: row[0].full_name.casefold())
    return rows


async def build_day(
    db: AsyncSession,
    target: date,
    can_edit: bool,
    today: date | None = None,
    vacation: Vacation | None | object = _UNSET,
) -> AttendanceDayOut:
    today = today or get_current_date()
    rows = await load_students_with_statuses(db, target)
    if vacation is _UNSET:
        vacation = await find_vacation(db, target)
    weekday_is_school = is_school_date(target)
    statuses = (
        {student.id: status for student, status in rows if status is not None}
        if weekday_is_school
        else {}
    )

    is_school_day = weekday_is_school and vacation is None

    counts = _new_counts()
    absence_values = {status.value for status in ATTENDANCE_ABSENCE_STATUSES}
    unmarked = 0
    for student, _ in rows:
        if not _add_count(counts, statuses.get(student.id), absence_values):
            unmarked += 1

    return AttendanceDayOut(
        date=target,
        day_of_week=target.isoweekday(),
        day_name=DAY_NAMES[target.isoweekday()],
        is_school_day=is_school_day,
        is_editable=can_edit and is_school_day and target <= today,
        vacation=VacationOut.model_validate(vacation) if vacation else None,
        students=[
            AttendanceStudentOut(
                id=student.id,
                full_name=student.full_name,
                is_active=student.is_active,
                status=statuses.get(student.id),
            )
            for student, _ in rows
        ],
        counts=AttendanceCounts(
            present=counts[AttendanceStatus.PRESENT.value],
            absent=counts[AttendanceStatus.TRUANT.value],
            late=counts[AttendanceStatus.LATE.value],
            excused=counts[AttendanceStatus.EXCUSED.value],
            sick=counts[AttendanceStatus.SICK.value],
            unmarked=unmarked,
        ),
    )


async def build_day_summary(
    db: AsyncSession, target: date, can_edit: bool
) -> DaySummary:
    """Counts and absent report for a mark response without decrypting all names."""
    result = await db.execute(
        select(Student.id, AttendanceRecord.status)
        .outerjoin(
            AttendanceRecord,
            and_(
                AttendanceRecord.student_id == Student.id,
                AttendanceRecord.attendance_date == target,
            ),
        )
        .where(or_(Student.is_active == True, AttendanceRecord.id.is_not(None)))
    )
    counts = _new_counts()
    absence_values = {status.value for status in ATTENDANCE_ABSENCE_STATUSES}
    unmarked = 0
    absent: list[tuple[int, str]] = []
    for student_id, status in result.all():
        if not _add_count(counts, status, absence_values):
            unmarked += 1
        if status in ABSENT_REPORT_REASONS:
            absent.append((student_id, status))

    absent_report = ""
    if absent:
        name_rows = await db.execute(
            select(Student.id, Student.full_name).where(
                Student.id.in_([student_id for student_id, _ in absent])
            )
        )
        names = dict(name_rows.all())
        entries = sorted(
            ((names[student_id], status) for student_id, status in absent),
            key=lambda entry: entry[0].casefold(),
        )
        absent_report = "\n".join(
            f"{name} — {ABSENT_REPORT_REASONS[status]}" for name, status in entries
        )

    return DaySummary(
        date=target,
        is_editable=can_edit,
        counts=AttendanceCounts(
            present=counts[AttendanceStatus.PRESENT.value],
            absent=counts[AttendanceStatus.TRUANT.value],
            late=counts[AttendanceStatus.LATE.value],
            excused=counts[AttendanceStatus.EXCUSED.value],
            sick=counts[AttendanceStatus.SICK.value],
            unmarked=unmarked,
        ),
        absent_report=absent_report,
    )


async def mark_date_error(
    db: AsyncSession,
    target: date,
    today: date | None = None,
) -> str | None:
    """Return a human-readable reason why marks cannot be changed, if any."""
    today = today or get_current_date()
    if target > today:
        return "Нельзя отмечать посещаемость на будущую дату"
    if not is_school_date(target):
        if target.isoweekday() == 7:
            return "В воскресенье занятий нет"
        return "В этот день занятий нет"
    if await find_vacation(db, target):
        return "На эту дату приходятся каникулы"
    return None


async def get_active_student(db: AsyncSession, student_id: int) -> Student | None:
    return await db.scalar(
        select(Student).where(Student.id == student_id, Student.is_active == True)
    )


async def get_record(
    db: AsyncSession,
    target: date,
    student_id: int,
) -> AttendanceRecord | None:
    return await db.scalar(
        select(AttendanceRecord)
        .where(
            AttendanceRecord.attendance_date == target,
            AttendanceRecord.student_id == student_id,
        )
        .execution_options(populate_existing=True)
    )


async def _insert_mark(
    db: AsyncSession,
    target: date,
    student_id: int,
    status: str,
    marked_by_id: int,
) -> AttendanceRecord:
    try:
        async with db.begin_nested():
            record = AttendanceRecord(
                student_id=student_id,
                attendance_date=target,
                status=status,
                marked_by_id=marked_by_id,
            )
            db.add(record)
            await db.flush()
            return record
    except IntegrityError:
        record = await get_record(db, target, student_id)
        if record:
            record.status = status
            record.marked_by_id = marked_by_id
            return record
        raise


async def toggle_mark(
    db: AsyncSession,
    target: date,
    student_id: int,
    status: str,
    marked_by_id: int,
    expected: str | None | object = _UNSET,
) -> AttendanceRecord | None:
    """Set a mark, or clear it when the same status is clicked again.

    With `expected` (the status the client rendered), a stale click never
    clears a mark someone else already changed.
    """
    record = await get_record(db, target, student_id)
    if expected is _UNSET:
        should_clear = record is not None and record.status == status
    elif status == expected:
        if record is None:
            return None
        should_clear = True
    else:
        should_clear = False
    if should_clear:
        # Conditional delete: if someone changed the status meanwhile, keep their mark.
        result = await db.execute(
            delete(AttendanceRecord).where(
                AttendanceRecord.student_id == student_id,
                AttendanceRecord.attendance_date == target,
                AttendanceRecord.status == status,
            )
        )
        if result.rowcount:
            return None
        return await get_record(db, target, student_id)
    if record:
        record.status = status
        record.marked_by_id = marked_by_id
        return record
    return await _insert_mark(db, target, student_id, status, marked_by_id)


def _insert_for(db: AsyncSession):
    return sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert


async def apply_marks(
    db: AsyncSession,
    target: date,
    marks: Iterable[AttendanceMarkIn],
    marked_by_id: int,
) -> None:
    marks = list(marks)
    to_clear = [mark.student_id for mark in marks if mark.status is None]
    to_set = [
        (mark.student_id, mark.status.value)
        for mark in marks
        if mark.status is not None
    ]
    if to_clear:
        await db.execute(
            delete(AttendanceRecord).where(
                AttendanceRecord.attendance_date == target,
                AttendanceRecord.student_id.in_(to_clear),
            )
        )
    if to_set:
        now = get_utc_now()
        insert_fn = _insert_for(db)
        stmt = insert_fn(AttendanceRecord).values(
            [
                {
                    "student_id": student_id,
                    "attendance_date": target,
                    "status": status,
                    "marked_by_id": marked_by_id,
                    "updated_at": now,
                }
                for student_id, status in to_set
            ]
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["student_id", "attendance_date"],
            set_={
                "status": stmt.excluded.status,
                "marked_by_id": stmt.excluded.marked_by_id,
                "updated_at": stmt.excluded.updated_at,
            },
        )
        await db.execute(stmt)


async def mark_unmarked(
    db: AsyncSession,
    target: date,
    status: AttendanceStatus,
    marked_by_id: int,
) -> int:
    """Set `status` for active students who have no mark on the date."""
    insert_fn = _insert_for(db)
    stmt = insert_fn(AttendanceRecord).from_select(
        ["student_id", "attendance_date", "status", "marked_by_id", "updated_at"],
        select(
            Student.id,
            literal(target),
            literal(status.value),
            literal(marked_by_id),
            literal(get_utc_now()),
        ).where(Student.is_active == True),
    )
    stmt = stmt.on_conflict_do_nothing(index_elements=["student_id", "attendance_date"])
    result = await db.execute(stmt)
    return result.rowcount or 0
