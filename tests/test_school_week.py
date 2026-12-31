from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from locus.config import get_settings
from locus.instance_settings import (
    InstanceSettings,
    default_instance_settings,
    get_last_school_day,
    get_school_days,
    next_school_date,
    previous_school_date,
    set_cached_settings,
)
from locus.lesson_suggestion import get_next_lesson_suggestion
from locus.models.attendance import AttendanceRecord
from locus.models.homework import Homework
from locus.models.homework_event import HomeworkEvent
from locus.models.lesson import Lesson
from locus.models.student import Student
from locus.models.subject import Subject
from locus.models.user import User
from tests.helpers import add_homework

TZ = ZoneInfo("Asia/Almaty")
TODAY = date(2026, 11, 24)  # Tuesday
SATURDAY = date(2026, 11, 21)
SUNDAY = date(2026, 11, 22)
MONDAY = date(2026, 11, 23)


def use_week(six_day: bool, seven_day: bool) -> None:
    set_cached_settings(
        InstanceSettings(
            timezone=get_settings().TIMEZONE,
            six_day_week=six_day,
            seven_day_week=seven_day,
        )
    )


@pytest.fixture
def fixed_today(monkeypatch) -> date:
    monkeypatch.setattr("locus.attendance.get_current_date", lambda: TODAY)
    monkeypatch.setattr("locus.api.attendance.get_current_date", lambda: TODAY)
    monkeypatch.setattr("locus.web.attendance_routes.get_current_date", lambda: TODAY)
    return TODAY


def test_env_week_defaults_and_day_helpers(monkeypatch):
    def load(six: bool, seven: bool):
        monkeypatch.setattr(
            "locus.instance_settings.get_settings",
            lambda: SimpleNamespace(
                TIMEZONE="Asia/Almaty",
                SIX_DAY_WEEK=six,
                SEVEN_DAY_WEEK=seven,
            ),
        )
        return default_instance_settings()

    mon_fri = load(False, False)
    assert (mon_fri.six_day_week, mon_fri.seven_day_week) == (False, False)
    mon_sat = load(True, False)
    assert (mon_sat.six_day_week, mon_sat.seven_day_week) == (True, False)
    mon_sun = load(True, True)
    assert (mon_sun.six_day_week, mon_sun.seven_day_week) == (True, True)
    invalid = load(False, True)
    assert (invalid.six_day_week, invalid.seven_day_week) == (True, False)

    set_cached_settings(mon_sat)
    assert get_school_days() == (1, 2, 3, 4, 5, 6)
    assert get_last_school_day() == 6
    assert next_school_date(SUNDAY) == MONDAY
    assert previous_school_date(SUNDAY) == SATURDAY

    set_cached_settings(mon_fri)
    assert get_school_days() == (1, 2, 3, 4, 5)
    assert next_school_date(SATURDAY) == MONDAY
    assert previous_school_date(SATURDAY) == date(2026, 11, 20)

    set_cached_settings(mon_sun)
    assert get_school_days() == (1, 2, 3, 4, 5, 6, 7)
    assert next_school_date(SUNDAY) == SUNDAY
    assert previous_school_date(SUNDAY) == SUNDAY


@pytest.mark.asyncio
async def test_five_day_week_hides_saturday_everywhere(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    auth_headers: dict,
    auth_token: str,
    test_subject: Subject,
    fixed_today: date,
):
    use_week(False, False)
    settings = get_settings()
    client.cookies.set(settings.COOKIE_NAME, auth_token)
    hidden_date = date.today() + timedelta(days=(5 - date.today().weekday()) % 7 or 7)

    hidden_lesson = Lesson(
        subject_id=test_subject.id,
        day_of_week=6,
        lesson_number=1,
        start_time="08:30",
        end_time="09:15",
        week_type="ALL",
    )
    db_session.add(hidden_lesson)
    hidden_homework = await add_homework(
        db_session,
        test_user,
        subject_id=test_subject.id,
        title="Субботнее задание",
        due_date=hidden_date,
    )
    student = Student(full_name="Иванов Иван")
    db_session.add(student)
    await db_session.flush()
    db_session.add(
        AttendanceRecord(
            student_id=student.id,
            attendance_date=SATURDAY,
            status="PRESENT",
            marked_by_id=test_user.id,
        )
    )
    await db_session.commit()
    await db_session.refresh(hidden_lesson)

    # Schedule: hidden day is not listed and cannot be written or edited.
    res = await client.get("/api/v1/schedule", headers=auth_headers)
    assert res.status_code == 200
    assert all(item["day_of_week"] <= 5 for item in res.json())

    res = await client.get(f"/api/v1/schedule/{hidden_lesson.id}", headers=auth_headers)
    assert res.status_code == 404

    res = await client.post(
        "/api/v1/schedule",
        headers=auth_headers,
        json={
            "subject_id": test_subject.id,
            "day_of_week": 6,
            "lesson_number": 2,
            "week_type": "ALL",
        },
    )
    assert res.status_code == 422

    page = await client.get("/schedule")
    assert page.status_code == 200
    assert "Суббота" not in page.text

    res = await client.post(
        "/schedule",
        data={
            "subject_id": test_subject.id,
            "day_of_week": 6,
            "lesson_number": 2,
            "start_time": "08:30",
            "end_time": "09:15",
        },
    )
    assert res.status_code == 400

    # Disabled-day lessons cannot be opened, edited, cloned or deleted via web.
    res = await client.get(
        f"/dashboard/lesson/{hidden_lesson.id}/modal?date={MONDAY.isoformat()}"
    )
    assert res.status_code == 404
    res = await client.post(
        f"/schedule/{hidden_lesson.id}/edit",
        data={
            "subject_id": test_subject.id,
            "day_of_week": 1,
            "lesson_number": 1,
            "start_time": "08:30",
            "end_time": "09:15",
        },
    )
    assert res.status_code == 404
    res = await client.post(
        f"/schedule/{hidden_lesson.id}/clone",
        headers={"Accept": "application/json"},
    )
    assert res.status_code == 404
    res = await client.delete(f"/schedule/{hidden_lesson.id}")
    assert res.status_code == 404

    # Duty: only Monday–Friday, Saturday rejected.
    res = await client.get("/api/v1/duty", headers=auth_headers)
    assert [day["day_of_week"] for day in res.json()] == [1, 2, 3, 4, 5]

    res = await client.put(
        "/api/v1/duty/6",
        json={"student_ids": [student.id]},
        headers=auth_headers,
    )
    assert res.status_code == 400
    assert res.json()["detail"] == "Нельзя назначить дежурных на субботу"

    res = await client.post("/duty/6", data={})
    assert res.status_code == 400

    # Attendance: hidden Saturday is a non-school day and its stored marks are hidden.
    res = await client.get(
        f"/api/v1/attendance?date={SATURDAY.isoformat()}",
        headers=auth_headers,
    )
    assert res.status_code == 200
    data = res.json()
    assert data["is_school_day"] is False
    assert data["is_editable"] is False
    assert data["students"][0]["status"] is None
    assert data["counts"]["present"] == 0

    res = await client.put(
        f"/api/v1/attendance/{SATURDAY.isoformat()}",
        json={"marks": [{"student_id": student.id, "status": "PRESENT"}]},
        headers=auth_headers,
    )
    assert res.status_code == 400
    assert res.json()["detail"] == "В этот день занятий нет"

    # Homework: hidden Saturday rows disappear, new/updated due dates rejected.
    res = await client.get(
        f"/api/v1/homework?due_date={hidden_date.isoformat()}",
        headers=auth_headers,
    )
    assert res.json() == []

    res = await client.get(
        f"/api/v1/homework/{hidden_homework.id}",
        headers=auth_headers,
    )
    assert res.status_code == 404

    res = await client.patch(
        f"/api/v1/homework/{hidden_homework.id}/status",
        headers=auth_headers,
        json={"status": "DONE"},
    )
    assert res.status_code == 404

    res = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={
            "subject_id": test_subject.id,
            "title": "Новое",
            "due_date": SATURDAY.isoformat(),
            "lesson_id": hidden_lesson.id,
        },
    )
    assert res.status_code == 422

    res = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={
            "subject_id": test_subject.id,
            "title": "Новое",
            "due_date": SATURDAY.isoformat(),
        },
    )
    assert res.status_code == 422
    assert "Нельзя записать домашнее задание на субботу" in res.text

    page = await client.get("/homework")
    assert page.status_code == 200
    assert "Субботнее задание" not in page.text

    res = await client.post(
        "/homework",
        data={
            "subject_id": test_subject.id,
            "title": "Новое",
            "due_date": SATURDAY.isoformat(),
        },
    )
    assert res.status_code == 400
    assert "Нельзя записать домашнее задание на субботу" in res.text

    # Hidden homework cannot be toggled or deleted via web.
    res = await client.post(f"/homework/{hidden_homework.id}/toggle")
    assert res.status_code == 404
    res = await client.delete(f"/homework/{hidden_homework.id}")
    assert res.status_code == 200
    assert await db_session.get(Homework, hidden_homework.id) is not None

    # Summary for the hidden day is empty.
    res = await client.get(
        f"/api/v1/summary?date={hidden_date.isoformat()}",
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert res.json()["lessons"] == []
    assert res.json()["unassigned_homework"] == []

    # Dashboard explicit history date jumps to the next active day.
    page = await client.get(f"/?date={SATURDAY.isoformat()}")
    assert page.status_code == 200
    assert "Понедельник" in page.text
    assert "23 ноября" in page.text

    # Re-enabling Saturday restores the stored data.
    use_week(True, False)
    res = await client.get(f"/api/v1/schedule/{hidden_lesson.id}", headers=auth_headers)
    assert res.status_code == 200
    res = await client.get(f"/api/v1/homework/{hidden_homework.id}", headers=auth_headers)
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_seven_day_week_enables_sunday(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    auth_headers: dict,
    auth_token: str,
    test_subject: Subject,
    fixed_today: date,
    monkeypatch,
):
    use_week(True, True)
    client.cookies.set(get_settings().COOKIE_NAME, auth_token)

    # Schedule: Sunday lessons can be created, listed and read.
    res = await client.post(
        "/api/v1/schedule",
        headers=auth_headers,
        json={
            "subject_id": test_subject.id,
            "day_of_week": 7,
            "lesson_number": 1,
            "week_type": "ALL",
        },
    )
    assert res.status_code == 201
    lesson = res.json()

    res = await client.get("/api/v1/schedule?day_of_week=7", headers=auth_headers)
    assert [item["id"] for item in res.json()] == [lesson["id"]]

    page = await client.get("/schedule")
    assert page.status_code == 200
    assert "Воскресенье" in page.text

    # Duty: Sunday is included and editable.
    student = Student(full_name="Иванов Иван")
    db_session.add(student)
    await db_session.commit()
    await db_session.refresh(student)

    res = await client.get("/api/v1/duty", headers=auth_headers)
    assert [day["day_of_week"] for day in res.json()] == [1, 2, 3, 4, 5, 6, 7]

    res = await client.put(
        "/api/v1/duty/7",
        json={"student_ids": [student.id]},
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert [item["student_id"] for item in res.json()["entries"]] == [student.id]

    # Attendance: Sunday is a school day and can be marked.
    res = await client.get(
        f"/api/v1/attendance?date={SUNDAY.isoformat()}",
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert res.json()["is_school_day"] is True
    assert res.json()["is_editable"] is True

    # Attendance web page and HTMX mark work on Sunday too.
    page = await client.get(f"/attendance?date={SUNDAY.isoformat()}")
    assert page.status_code == 200
    assert student.full_name in page.text
    res = await client.post(
        f"/attendance/{student.id}/mark?date={SUNDAY.isoformat()}&status=LATE",
        headers={"HX-Request": "true"},
    )
    assert res.status_code == 200
    res = await client.get(
        f"/api/v1/attendance?date={SUNDAY.isoformat()}",
        headers=auth_headers,
    )
    assert res.json()["students"][0]["status"] == "LATE"

    res = await client.put(
        f"/api/v1/attendance/{SUNDAY.isoformat()}",
        json={"marks": [{"student_id": student.id, "status": "PRESENT"}]},
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert res.json()["students"][0]["status"] == "PRESENT"

    # Duty web page and form include Sunday.
    page = await client.get("/duty")
    assert page.status_code == 200
    assert "Воскресенье" in page.text
    res = await client.post(
        "/duty/7",
        data={"student_ids": [str(student.id)]},
        follow_redirects=False,
    )
    assert res.status_code == 303
    res = await client.get("/api/v1/duty", headers=auth_headers)
    sunday_duty = next(day for day in res.json() if day["day_of_week"] == 7)
    assert [entry["student_id"] for entry in sunday_duty["entries"]] == [student.id]

    # Homework: Sunday due dates are accepted and shown in the summary.
    from locus.api import homework as api_homework

    push_calls = []
    monkeypatch.setattr(
        api_homework,
        "notify_homework_change",
        lambda *args: push_calls.append(args),
    )
    res = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={
            "subject_id": test_subject.id,
            "title": "Воскресное задание",
            "due_date": SUNDAY.isoformat(),
        },
    )
    assert res.status_code == 201
    sunday_hw_id = res.json()["id"]
    assert push_calls and push_calls[0][-1] == SUNDAY

    # Sunday homework is audited and old Sunday homework is cleaned up normally.
    events = (
        await db_session.execute(
            select(HomeworkEvent).where(HomeworkEvent.homework_id == sunday_hw_id)
        )
    ).scalars().all()
    assert any(
        event.action == "created"
        and event.changes["due_date"] == [None, SUNDAY.isoformat()]
        for event in events
    )
    from locus.homework_cleanup import purge_old_homework

    old_sunday_hw = Homework(
        subject_id=test_subject.id,
        title="Старое воскресное задание",
        due_date=date.today() - timedelta(days=40),
    )
    db_session.add(old_sunday_hw)
    await db_session.commit()
    await db_session.refresh(old_sunday_hw)
    await purge_old_homework(db_session, 30)
    assert await db_session.get(Homework, old_sunday_hw.id) is None

    res = await client.get(
        f"/api/v1/summary?date={SUNDAY.isoformat()}",
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert any(lesson["lesson_number"] == 1 for lesson in res.json()["lessons"])

    # Dashboard opens Sunday when requested and by default on an active Sunday.
    page = await client.get(f"/?date={SUNDAY.isoformat()}")
    assert page.status_code == 200
    assert "Воскресенье" in page.text
    assert "22 ноября" in page.text

    monkeypatch.setattr("locus.web.dashboard_routes.get_current_date", lambda: SUNDAY)
    monkeypatch.setattr("locus.constants.get_current_date", lambda: SUNDAY)
    page = await client.get("/")
    assert page.status_code == 200
    assert "Воскресенье" in page.text
    assert "22 ноября" in page.text


def test_saturday_suggestion_skips_saturday_only_in_five_day_week():
    def lesson(lesson_id, subject_id, day):
        return SimpleNamespace(
            id=lesson_id,
            subject_id=subject_id,
            subject=SimpleNamespace(name="Алгебра"),
            day_of_week=day,
            start_time="08:30",
            end_time="09:15",
        )

    lessons = [
        lesson(1, 1, 5),  # Friday source
        lesson(2, 1, 6),  # Saturday elective
        lesson(3, 1, 1),  # Monday
    ]
    friday = datetime(2026, 10, 23, 9, 0, tzinfo=TZ)

    use_week(False, False)
    suggestion = get_next_lesson_suggestion(lessons, friday)
    assert suggestion is not None
    assert suggestion["target_lesson_id"] == 3
    assert suggestion["next_date_iso"] == "2026-10-26"

    use_week(True, False)
    suggestion = get_next_lesson_suggestion(lessons, friday)
    assert suggestion is not None
    assert suggestion["target_lesson_id"] == 2
    assert suggestion["next_date_iso"] == "2026-10-24"

    lessons.append(lesson(4, 1, 7))  # Sunday
    use_week(True, True)
    suggestion = get_next_lesson_suggestion(lessons, friday)
    assert suggestion is not None
    assert suggestion["target_lesson_id"] == 2
    assert suggestion["next_date_iso"] == "2026-10-24"
    # On Saturday after class the next occurrence is Sunday.
    saturday = datetime(2026, 10, 24, 9, 0, tzinfo=TZ)
    suggestion = get_next_lesson_suggestion(lessons, saturday)
    assert suggestion is not None
    assert suggestion["target_lesson_id"] == 4
    assert suggestion["next_date_iso"] == "2026-10-25"
