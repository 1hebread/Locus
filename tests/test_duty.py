import re
from datetime import date

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from locus.attendance import sync_roster
from locus.config import get_settings
from locus.constants import DAY_NAMES
from locus.models.attendance import AttendanceRecord
from locus.models.duty_entry import DutyEntry
from locus.models.student import Student
from locus.models.user import User

settings = get_settings()


@pytest.fixture
def school_day(monkeypatch) -> date:
    """Fixed weekday: the roster covers Monday to Saturday and is empty on Sunday."""
    fixed = date(2026, 10, 22)  # Thursday
    monkeypatch.setattr("locus.duty.get_current_date", lambda: fixed)
    return fixed


async def add_students(db_session: AsyncSession, *names: str) -> list[Student]:
    students = [Student(full_name=name) for name in names]
    db_session.add_all(students)
    await db_session.commit()
    for student in students:
        await db_session.refresh(student)
    return students


def assign(db_session: AsyncSession, day_of_week: int, *students: Student) -> None:
    for student in students:
        db_session.add(DutyEntry(day_of_week=day_of_week, student_id=student.id))


def entry_class(html: str, full_name: str) -> str:
    """Class attribute of the duty entry line showing `full_name`."""
    for tag in re.finditer(r"<li(?=[\s>])[^>]*>.*?</li>", html, re.S):
        if not re.search(rf">\s*{re.escape(full_name)}\s*<", tag.group(0)):
            continue
        opening = re.match(r"<li[^>]*>", tag.group(0))
        match = re.search(r'class="([^"]*)"', opening.group(0))
        if match:
            return match.group(1)
    raise AssertionError(f"no duty entry for {full_name}")


@pytest.mark.asyncio
async def test_duty_page_requires_login(client: AsyncClient):
    res = await client.get("/duty", follow_redirects=False)

    assert res.status_code == 303
    assert res.headers["Location"] == "/login"


@pytest.mark.asyncio
async def test_duty_page_shows_today_roster(
    client: AsyncClient,
    test_user: User,
    auth_token: str,
    db_session: AsyncSession,
    school_day: date,
):
    ivan, petr = await add_students(db_session, "Петров Пётр", "Иванов Иван")
    assign(db_session, school_day.isoweekday(), ivan, petr)
    await db_session.commit()

    client.cookies.set(settings.COOKIE_NAME, auth_token)
    res = await client.get("/duty")

    assert res.status_code == 200
    assert res.text.index("Иванов Иван") < res.text.index("Петров Пётр")
    assert "Сегодня" in res.text
    assert "Вчера" in res.text
    assert "Завтра" in res.text
    # The old "you are on duty today" green marker is gone
    assert "text-accent-ink font-semibold" not in res.text
    class_tokens = entry_class(res.text, "Иванов Иван").split()
    assert "text-fg-soft" in class_tokens
    assert "text-fg-faint" not in class_tokens


@pytest.mark.parametrize(
    "status",
    ["TRUANT", "ABSENT_UNKNOWN", "RELEASED", "LEFT", "EXCUSED", "SICK"],
)
@pytest.mark.asyncio
async def test_duty_page_greys_out_absent_student_today(
    client: AsyncClient,
    test_user: User,
    auth_token: str,
    db_session: AsyncSession,
    school_day: date,
    status: str,
):
    (student,) = await add_students(db_session, "Иванов Иван")
    assign(db_session, school_day.isoweekday(), student)
    db_session.add(
        AttendanceRecord(
            student_id=student.id,
            attendance_date=school_day,
            status=status,
        )
    )
    await db_session.commit()

    client.cookies.set(settings.COOKIE_NAME, auth_token)
    res = await client.get("/duty")

    assert res.status_code == 200
    assert "text-fg-faint" in entry_class(res.text, "Иванов Иван")


@pytest.mark.asyncio
async def test_duty_page_keeps_late_student_normal(
    client: AsyncClient,
    test_user: User,
    auth_token: str,
    db_session: AsyncSession,
    school_day: date,
):
    (student,) = await add_students(db_session, "Иванов Иван")
    assign(db_session, school_day.isoweekday(), student)
    db_session.add(
        AttendanceRecord(
            student_id=student.id,
            attendance_date=school_day,
            status="LATE",
        )
    )
    await db_session.commit()

    client.cookies.set(settings.COOKIE_NAME, auth_token)
    res = await client.get("/duty")

    assert res.status_code == 200
    assert "text-fg-faint" not in entry_class(res.text, "Иванов Иван")


@pytest.mark.asyncio
async def test_duty_page_greys_only_today(
    client: AsyncClient,
    test_user: User,
    auth_token: str,
    db_session: AsyncSession,
    school_day: date,
):
    (student,) = await add_students(db_session, "Иванов Иван")
    # Assigned to the previous weekday, absent today: only today's card greys
    assign(db_session, school_day.isoweekday() - 1, student)
    db_session.add(
        AttendanceRecord(
            student_id=student.id,
            attendance_date=school_day,
            status="SICK",
        )
    )
    await db_session.commit()

    client.cookies.set(settings.COOKIE_NAME, auth_token)
    res = await client.get("/duty")

    assert res.status_code == 200
    assert "text-fg-faint" not in entry_class(res.text, "Иванов Иван")


@pytest.mark.asyncio
async def test_duty_labels_on_sunday_point_to_the_coming_week(
    client: AsyncClient,
    test_user: User,
    auth_token: str,
    monkeypatch,
):
    """The recurring roster labels the nearest Monday as 'Завтра' on Sunday."""
    monkeypatch.setattr("locus.duty.get_current_date", lambda: date(2026, 10, 25))

    client.cookies.set(settings.COOKIE_NAME, auth_token)
    res = await client.get("/duty")

    assert res.status_code == 200
    assert "Сегодня" not in res.text

    monday_card = res.text.split("Понедельник", 1)[1].split("Вторник", 1)[0]
    assert "Завтра" in monday_card
    assert "Вчера" in res.text.split("Суббота", 1)[1]


@pytest.mark.asyncio
async def test_duty_picker_offers_only_active_students(
    client: AsyncClient,
    test_user: User,
    auth_token: str,
    db_session: AsyncSession,
):
    active, archived = await add_students(db_session, "Иванов Иван", "Архивный Ученик")
    archived.is_active = False
    await db_session.commit()

    client.cookies.set(settings.COOKIE_NAME, auth_token)
    res = await client.get("/duty")

    assert res.status_code == 200
    assert f'value="{active.id}"' in res.text
    assert f'value="{archived.id}"' not in res.text


@pytest.mark.asyncio
async def test_regular_user_cannot_save_duty(
    client: AsyncClient,
    regular_user: User,
    regular_token: str,
    db_session: AsyncSession,
    school_day: date,
):
    (student,) = await add_students(db_session, "Иванов Иван")
    client.cookies.set(settings.COOKIE_NAME, regular_token)
    res = await client.post(
        "/duty/1", data={"student_ids": [str(student.id)]}, follow_redirects=False
    )

    assert res.status_code == 403
    assert (await db_session.execute(select(DutyEntry))).scalars().all() == []


@pytest.mark.asyncio
async def test_admin_saves_duty_day(
    client: AsyncClient,
    test_user: User,
    auth_token: str,
    db_session: AsyncSession,
):
    ivan, petr = await add_students(db_session, "Иванов Иван", "Петров Пётр")
    client.cookies.set(settings.COOKIE_NAME, auth_token)
    res = await client.post(
        "/duty/1",
        data={"student_ids": [str(ivan.id), str(petr.id)]},
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["Location"] == "/duty"

    rows = (await db_session.execute(select(DutyEntry))).scalars().all()
    assert sorted((row.day_of_week, row.student_id) for row in rows) == [
        (1, ivan.id),
        (1, petr.id),
    ]

    # Submitting an empty list clears the day
    cleared = await client.post("/duty/1", data={}, follow_redirects=False)
    assert cleared.status_code == 303
    assert (await db_session.execute(select(DutyEntry))).scalars().all() == []


@pytest.mark.asyncio
async def test_headman_saves_duty_day(
    client: AsyncClient,
    headman_user: User,
    headman_token: str,
    db_session: AsyncSession,
):
    (student,) = await add_students(db_session, "Иванов Иван")
    client.cookies.set(settings.COOKIE_NAME, headman_token)

    page = await client.get("/duty")
    assert page.status_code == 200
    assert f'value="{student.id}"' in page.text

    res = await client.post(
        "/duty/2", data={"student_ids": [str(student.id)]}, follow_redirects=False
    )
    assert res.status_code == 303

    rows = (await db_session.execute(select(DutyEntry))).scalars().all()
    assert [(row.day_of_week, row.student_id) for row in rows] == [(2, student.id)]


@pytest.mark.asyncio
async def test_duty_web_rejects_unknown_and_sunday(
    client: AsyncClient,
    test_user: User,
    auth_token: str,
    db_session: AsyncSession,
):
    client.cookies.set(settings.COOKIE_NAME, auth_token)

    unknown = await client.post("/duty/1", data={"student_ids": ["999"]})
    assert unknown.status_code == 404

    sunday = await client.post("/duty/7", data={})
    assert sunday.status_code == 400
    assert sunday.json()["detail"] == "Нельзя назначить дежурных на воскресенье"

    bad = await client.post("/duty/1", data={"student_ids": ["abc"]})
    assert bad.status_code == 400

    assert (await db_session.execute(select(DutyEntry))).scalars().all() == []


@pytest.mark.asyncio
async def test_removed_student_leaves_duty_roster(
    db_session: AsyncSession,
    school_day: date,
):
    ivan, petr = await add_students(db_session, "Иванов Иван", "Петров Пётр")
    assign(db_session, school_day.isoweekday(), ivan, petr)
    await db_session.commit()

    await sync_roster(db_session, "Иванов Иван")
    await db_session.commit()

    rows = (await db_session.execute(select(DutyEntry))).scalars().all()
    assert [(row.student_id) for row in rows] == [ivan.id]


@pytest.mark.asyncio
async def test_api_duty_requires_auth(client: AsyncClient):
    res = await client.get("/api/v1/duty")

    assert res.status_code == 401


@pytest.mark.asyncio
async def test_api_lists_duty_days(
    client: AsyncClient,
    test_user: User,
    regular_user: User,
    auth_headers: dict,
    db_session: AsyncSession,
    school_day: date,
):
    petr, ivan = await add_students(db_session, "Петров Пётр", "Иванов Иван")
    assign(db_session, school_day.isoweekday(), petr, ivan)
    db_session.add(
        AttendanceRecord(
            student_id=petr.id,
            attendance_date=school_day,
            status="TRUANT",
        )
    )
    await db_session.commit()

    res = await client.get("/api/v1/duty", headers=auth_headers)

    assert res.status_code == 200
    days = res.json()
    assert [day["day_of_week"] for day in days] == list(range(1, 7))
    assert [day["name"] for day in days] == [DAY_NAMES[num] for num in range(1, 7)]

    today_payload = days[school_day.isoweekday() - 1]
    assert today_payload["is_today"] is True
    assert today_payload["entries"] == [
        {"student_id": ivan.id, "full_name": "Иванов Иван", "absent": False},
        {"student_id": petr.id, "full_name": "Петров Пётр", "absent": True},
    ]
    assert [day["is_today"] for day in days].count(True) == 1


@pytest.mark.asyncio
async def test_api_admin_replaces_duty_day(
    client: AsyncClient,
    test_user: User,
    auth_headers: dict,
    db_session: AsyncSession,
):
    ivan, petr = await add_students(db_session, "Иванов Иван", "Петров Пётр")

    res = await client.put(
        "/api/v1/duty/3",
        json={"student_ids": [petr.id, ivan.id, ivan.id]},
        headers=auth_headers,
    )

    assert res.status_code == 200
    payload = res.json()
    assert payload["day_of_week"] == 3
    assert payload["name"] == DAY_NAMES[3]
    assert [entry["full_name"] for entry in payload["entries"]] == [
        "Иванов Иван",
        "Петров Пётр",
    ]
    assert all(entry["absent"] is False for entry in payload["entries"])

    again = await client.put("/api/v1/duty/3", json={"student_ids": []}, headers=auth_headers)
    assert again.status_code == 200
    assert again.json()["entries"] == []

    rows = (await db_session.execute(select(DutyEntry))).scalars().all()
    assert rows == []


@pytest.mark.asyncio
async def test_api_headman_replaces_duty_day(
    client: AsyncClient,
    headman_user: User,
    headman_auth_headers: dict,
    db_session: AsyncSession,
):
    (student,) = await add_students(db_session, "Иванов Иван")
    res = await client.put(
        "/api/v1/duty/4",
        json={"student_ids": [student.id]},
        headers=headman_auth_headers,
    )

    assert res.status_code == 200
    assert [entry["student_id"] for entry in res.json()["entries"]] == [student.id]


@pytest.mark.asyncio
async def test_api_regular_user_cannot_update_duty(
    client: AsyncClient,
    regular_user: User,
    regular_auth_headers: dict,
    db_session: AsyncSession,
):
    (student,) = await add_students(db_session, "Иванов Иван")
    res = await client.put(
        "/api/v1/duty/1",
        json={"student_ids": [student.id]},
        headers=regular_auth_headers,
    )

    assert res.status_code == 403
    assert (await db_session.execute(select(DutyEntry))).scalars().all() == []


@pytest.mark.asyncio
async def test_api_duty_rejects_bad_day_and_students(
    client: AsyncClient,
    test_user: User,
    auth_headers: dict,
    db_session: AsyncSession,
):
    for day in (0, 8):
        res = await client.put(
            f"/api/v1/duty/{day}", json={"student_ids": []}, headers=auth_headers
        )
        assert res.status_code == 422

    sunday = await client.put("/api/v1/duty/7", json={"student_ids": []}, headers=auth_headers)
    assert sunday.status_code == 400
    assert sunday.json()["detail"] == "Нельзя назначить дежурных на воскресенье"

    assert (
        await client.put("/api/v1/duty/1", json={}, headers=auth_headers)
    ).status_code == 200
    assert (
        await client.put("/api/v1/duty/1", json={"student_ids": ["x"]}, headers=auth_headers)
    ).status_code == 422
    assert (
        await client.put("/api/v1/duty/1", json={"student_ids": [999]}, headers=auth_headers)
    ).status_code == 404
    assert (await db_session.execute(select(DutyEntry))).scalars().all() == []
