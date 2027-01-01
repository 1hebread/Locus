import pytest
from datetime import date, timedelta
from httpx import AsyncClient
from sqlalchemy.exc import IntegrityError

from locus.config import get_settings
from locus.models.homework import Homework
from locus.models.lesson import Lesson
from locus.models.subject import Subject
from tests.helpers import next_valid_due_date

settings = get_settings()


@pytest.mark.asyncio
async def test_homework_crud_and_status_patch(
    client: AsyncClient,
    auth_headers: dict,
    test_subject: Subject,
):
    tomorrow = next_valid_due_date(1).isoformat()

    # Create HW
    res_create = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={
            "subject_id": test_subject.id,
            "title": "§ 12, упр. 4, 5",
            "due_date": tomorrow,
            "status": "TODO",
        },
    )
    assert res_create.status_code == 201
    hw_data = res_create.json()
    assert hw_data["title"] == "§ 12, упр. 4, 5"
    assert hw_data["status"] == "TODO"
    hw_id = hw_data["id"]

    # Patch status to DONE
    res_status = await client.patch(
        f"/api/v1/homework/{hw_id}/status",
        headers=auth_headers,
        json={"status": "DONE"},
    )
    assert res_status.status_code == 200
    assert res_status.json()["status"] == "DONE"

    # List homework filtering by status=DONE
    res_list = await client.get(
        "/api/v1/homework?status=DONE",
        headers=auth_headers,
    )
    assert res_list.status_code == 200
    items = res_list.json()
    assert any(h["id"] == hw_id for h in items)


@pytest.mark.asyncio
async def test_homework_is_shared_but_status_is_per_user(
    client: AsyncClient,
    auth_headers: dict,
    regular_auth_headers: dict,
    test_subject: Subject,
):
    tomorrow = next_valid_due_date(1).isoformat()

    res_create = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={
            "subject_id": test_subject.id,
            "title": "Общее задание",
            "due_date": tomorrow,
        },
    )
    assert res_create.status_code == 201
    hw_id = res_create.json()["id"]

    regular_list = await client.get(
        "/api/v1/homework",
        headers=regular_auth_headers,
    )
    assert regular_list.status_code == 200
    assert any(h["id"] == hw_id for h in regular_list.json())

    regular_status = await client.patch(
        f"/api/v1/homework/{hw_id}/status",
        headers=regular_auth_headers,
        json={"status": "DONE"},
    )
    assert regular_status.status_code == 200
    assert regular_status.json()["status"] == "DONE"

    admin_status = await client.get(
        f"/api/v1/homework/{hw_id}",
        headers=auth_headers,
    )
    assert admin_status.status_code == 200
    assert admin_status.json()["status"] == "TODO"


@pytest.mark.asyncio
async def test_homework_invalid_lesson_id_rejected(
    client: AsyncClient,
    auth_headers: dict,
    test_subject: Subject,
):
    """Providing a non-existent or foreign lesson_id must return 404."""
    tomorrow = next_valid_due_date(1).isoformat()
    res = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={
            "subject_id": test_subject.id,
            "lesson_id": 999999,
            "title": "Задание с неверным уроком",
            "due_date": tomorrow,
        },
    )
    assert res.status_code == 404
    assert "урок не найден" in res.json()["detail"].lower()


@pytest.mark.asyncio
async def test_homework_web_toggle(
    client: AsyncClient,
    auth_token: str,
    test_subject: Subject,
):
    """Test HTMX toggle endpoint in web UI."""
    from locus.config import get_settings
    settings = get_settings()
    client.cookies.set(settings.COOKIE_NAME, auth_token)

    tomorrow = next_valid_due_date(1).isoformat()

    # Create HW via web
    res_create = await client.post(
        "/homework",
        data={
            "subject_id": test_subject.id,
            "title": "Сочинение по литературе",
            "due_date": tomorrow,
        },
        follow_redirects=False,
    )
    assert res_create.status_code == 303

    # Check that homework is in list
    res_list = await client.get("/homework")
    assert res_list.status_code == 200
    assert "Сочинение по литературе" in res_list.text

    # Extract ID and toggle status via HTMX endpoint
    res_api = await client.get("/api/v1/homework")
    hw_id = res_api.json()[0]["id"]

    # Toggle to DONE (default full card view)
    res_toggle = await client.post(f"/homework/{hw_id}/toggle")
    assert res_toggle.status_code == 200
    assert "hw-done-title" in res_toggle.text

    # Toggle back to TODO with compact view (diary view)
    res_toggle_compact = await client.post(f"/homework/{hw_id}/toggle?view=compact")
    assert res_toggle_compact.status_code == 200
    assert "hw-done-title" not in res_toggle_compact.text
    assert f'id="hw-card-{hw_id}"' in res_toggle_compact.text

    # Toggle to DONE with unassigned view
    res_toggle_unassigned = await client.post(f"/homework/{hw_id}/toggle?view=unassigned")
    assert res_toggle_unassigned.status_code == 200
    assert "hw-done-title" in res_toggle_unassigned.text
    assert f'id="unassigned-hw-{hw_id}"' in res_toggle_unassigned.text


@pytest.mark.asyncio
async def test_set_status_concurrency_resilience(
    db_session,
    test_user,
    test_subject: Subject,
):
    """Test set_status correctly updates status idempotently."""
    from datetime import date
    from locus.homework_status import get_completion, set_status
    from locus.models.homework import Homework

    hw = Homework(
        subject_id=test_subject.id,
        title="Тест гонки",
        due_date=date(2026, 10, 25),
    )
    db_session.add(hw)
    await db_session.commit()
    await db_session.refresh(hw)

    # First call creates completion
    c1 = await set_status(db_session, hw.id, test_user.id, "DONE")
    await db_session.commit()
    assert c1.status == "DONE"

    # Second call updates completion
    c2 = await set_status(db_session, hw.id, test_user.id, "TODO")
    await db_session.commit()
    assert c2.status == "TODO"

    final = await get_completion(db_session, hw.id, test_user.id)
    assert final.status == "TODO"


@pytest.mark.asyncio
async def test_api_todo_filter_includes_uncompleted_and_excludes_done(
    client: AsyncClient,
    auth_headers: dict,
    test_subject: Subject,
):
    """REST API ?status=TODO returns tasks without completion records and excludes DONE tasks."""
    tomorrow = next_valid_due_date(1).isoformat()

    # Create task 1 (will stay uncompleted / default TODO)
    r1 = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={"subject_id": test_subject.id, "title": "Задача без completion", "due_date": tomorrow},
    )
    hw1_id = r1.json()["id"]

    # Create task 2 and mark it DONE
    r2 = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={"subject_id": test_subject.id, "title": "Задача выполненная", "due_date": tomorrow},
    )
    hw2_id = r2.json()["id"]
    await client.patch(
        f"/api/v1/homework/{hw2_id}/status",
        headers=auth_headers,
        json={"status": "DONE"},
    )

    # Filter ?status=TODO
    r_todo = await client.get("/api/v1/homework?status=TODO", headers=auth_headers)
    assert r_todo.status_code == 200
    ids_todo = [h["id"] for h in r_todo.json()]
    assert hw1_id in ids_todo
    assert hw2_id not in ids_todo


@pytest.mark.asyncio
async def test_homework_cannot_be_assigned_on_sunday(
    client: AsyncClient,
    auth_headers: dict,
    auth_token: str,
    test_subject: Subject,
    db_session,
):
    """Ensure homework cannot be assigned on Sunday via API and Web."""
    # Find next Sunday
    today = date.today()
    days_until_sunday = (7 - today.isoweekday()) % 7
    if days_until_sunday == 0:
        sunday = today
    else:
        sunday = today + timedelta(days=days_until_sunday)
    sunday_str = sunday.isoformat()

    # 1. API creation must fail with 422
    res_api = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={
            "subject_id": test_subject.id,
            "title": "Домашка на воскресенье",
            "due_date": sunday_str,
        },
    )
    assert res_api.status_code == 422
    assert "Нельзя записать домашнее задание на воскресенье" in res_api.text

    # 2. Web creation must fail with 400
    client.cookies.set(settings.COOKIE_NAME, auth_token)
    res_web = await client.post(
        "/homework",
        data={
            "subject_id": test_subject.id,
            "title": "Домашка на воскресенье через веб",
            "due_date": sunday_str,
        },
        follow_redirects=False,
    )
    assert res_web.status_code == 400
    assert "Нельзя записать домашнее задание на воскресенье" in res_web.text

    # 3. Sunday lesson is disabled in the six-day week -> modal save returns 404
    lesson = Lesson(
        subject_id=test_subject.id,
        day_of_week=7,
        lesson_number=1,
        start_time="08:30",
        end_time="09:15",
    )
    db_session.add(lesson)
    await db_session.commit()
    await db_session.refresh(lesson)

    res_modal = await client.post(
        f"/dashboard/lesson/{lesson.id}/homework?date={sunday_str}",
        data={"title": "Домашка на воскресенье из модалки"},
    )
    assert res_modal.status_code == 404
    assert "Урок не найден" in res_modal.text


@pytest.mark.asyncio
async def test_stored_sunday_due_date_is_hidden_until_sunday_enabled(
    client: AsyncClient,
    auth_headers: dict,
    db_session,
    test_subject: Subject,
):
    """A legacy Sunday row must not break output; it stays hidden in 6-day mode."""
    from locus.instance_settings import save_instance_settings

    today = date.today()
    sunday = today + timedelta(days=(7 - today.isoweekday()) % 7)
    hw = Homework(
        subject_id=test_subject.id,
        title="Легаси ДЗ на воскресенье",
        due_date=sunday,
    )
    db_session.add(hw)
    await db_session.commit()

    res = await client.get("/api/v1/homework", headers=auth_headers)

    assert res.status_code == 200
    assert "Легаси ДЗ на воскресенье" not in [h["title"] for h in res.json()]

    await save_instance_settings(db_session, {"seven_day_week": True})
    res = await client.get("/api/v1/homework", headers=auth_headers)

    assert res.status_code == 200
    assert "Легаси ДЗ на воскресенье" in [h["title"] for h in res.json()]


@pytest.mark.asyncio
async def test_one_homework_per_lesson_and_date(
    client: AsyncClient,
    auth_headers: dict,
    auth_token: str,
    test_subject: Subject,
):
    """A lesson can hold only one assignment per due date (no double-submit duplicates)."""
    lesson_res = await client.post(
        "/api/v1/schedule",
        headers=auth_headers,
        json={
            "subject_id": test_subject.id,
            "day_of_week": 1,
            "lesson_number": 1,
            "start_time": "08:00",
            "end_time": "08:45",
            "subgroup": None,
        },
    )
    assert lesson_res.status_code == 201
    lesson_id = lesson_res.json()["id"]
    due = next_valid_due_date(2).isoformat()
    payload = {
        "subject_id": test_subject.id,
        "lesson_id": lesson_id,
        "title": "Первое задание",
        "due_date": due,
    }

    first = await client.post("/api/v1/homework", headers=auth_headers, json=payload)
    assert first.status_code == 201

    # Editing the row itself must not be seen as a conflict with itself
    renamed = await client.put(
        f"/api/v1/homework/{first.json()['id']}",
        headers=auth_headers,
        json={"title": "Переименовано"},
    )
    assert renamed.status_code == 200

    duplicate = await client.post("/api/v1/homework", headers=auth_headers, json=payload)
    assert duplicate.status_code == 409

    # Moving another assignment onto the same lesson/date is rejected too
    other = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={"subject_id": test_subject.id, "title": "Второе задание", "due_date": due},
    )
    assert other.status_code == 201
    moved = await client.put(
        f"/api/v1/homework/{other.json()['id']}",
        headers=auth_headers,
        json={"lesson_id": lesson_id},
    )
    assert moved.status_code == 409

    # Web form duplicate is rejected as well
    client.cookies.set(settings.COOKIE_NAME, auth_token)
    web_duplicate = await client.post(
        "/homework",
        data={
            "subject_id": test_subject.id,
            "lesson_id": lesson_id,
            "title": "Дубль из формы",
            "due_date": due,
        },
    )
    assert web_duplicate.status_code == 409


@pytest.mark.asyncio
async def test_database_rejects_duplicate_lesson_and_date(db_session, test_subject: Subject):
    """The unique index backs the check up, so a race cannot slip a duplicate in."""
    lesson = Lesson(
        subject_id=test_subject.id,
        day_of_week=1,
        lesson_number=1,
        start_time="08:00",
        end_time="08:45",
    )
    db_session.add(lesson)
    await db_session.commit()

    due = next_valid_due_date(2)
    for title in ("Первое", "Второе"):
        db_session.add(
            Homework(subject_id=test_subject.id, lesson_id=lesson.id, title=title, due_date=due)
        )
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_duplicate_race_returns_conflict_not_500(
    client: AsyncClient,
    auth_headers: dict,
    db_session,
    test_subject: Subject,
    monkeypatch,
):
    """The pre-check can lose a race; the unique index answer must still be a 409."""
    lesson = Lesson(
        subject_id=test_subject.id,
        day_of_week=1,
        lesson_number=1,
        start_time="08:00",
        end_time="08:45",
    )
    db_session.add(lesson)
    await db_session.commit()

    payload = {
        "subject_id": test_subject.id,
        "lesson_id": lesson.id,
        "title": "Задание",
        "due_date": next_valid_due_date(2).isoformat(),
    }
    first = await client.post("/api/v1/homework", headers=auth_headers, json=payload)
    assert first.status_code == 201

    async def _precheck_lost(*args, **kwargs):
        return False

    monkeypatch.setattr("locus.api.homework.lesson_homework_exists", _precheck_lost)

    raced = await client.post("/api/v1/homework", headers=auth_headers, json=payload)
    assert raced.status_code == 409


@pytest.mark.asyncio
async def test_homework_title_validation_and_redirect_safety(
    client: AsyncClient,
    auth_headers: dict,
    auth_token: str,
    test_subject: Subject,
):
    from locus.homework_rules import HOMEWORK_TITLE_MAX_LENGTH

    due = next_valid_due_date(1).isoformat()

    res_blank = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={"subject_id": test_subject.id, "title": "   ", "due_date": due},
    )
    assert res_blank.status_code == 422

    res_create = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={"subject_id": test_subject.id, "title": "  Задание  ", "due_date": due},
    )
    assert res_create.status_code == 201
    hw_id = res_create.json()["id"]
    assert res_create.json()["title"] == "Задание"

    res_padded = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={
            "subject_id": test_subject.id,
            "title": " " + "x" * HOMEWORK_TITLE_MAX_LENGTH + " ",
            "due_date": due,
        },
    )
    assert res_padded.status_code == 201
    assert len(res_padded.json()["title"]) == HOMEWORK_TITLE_MAX_LENGTH

    for payload in (
        {"title": "   "},
        {"title": None},
        {"subject_id": None},
        {"due_date": None},
        {"status": None},
    ):
        res_bad = await client.put(
            f"/api/v1/homework/{hw_id}", headers=auth_headers, json=payload
        )
        assert res_bad.status_code == 422, payload

    client.cookies.set(settings.COOKIE_NAME, auth_token)
    res_web_blank = await client.post(
        "/homework",
        data={"subject_id": test_subject.id, "title": "   ", "due_date": due},
        follow_redirects=False,
    )
    assert res_web_blank.status_code == 400

    res_web_long = await client.post(
        "/homework",
        data={
            "subject_id": test_subject.id,
            "title": "x" * (HOMEWORK_TITLE_MAX_LENGTH + 1),
            "due_date": due,
        },
        follow_redirects=False,
    )
    assert res_web_long.status_code == 400

    res_redirect = await client.post(
        "/homework",
        data={
            "subject_id": test_subject.id,
            "title": "Безопасный редирект",
            "due_date": due,
            "return_url": "//evil.example/phish",
        },
        follow_redirects=False,
    )
    assert res_redirect.status_code == 303
    assert res_redirect.headers["location"] == "/homework"


@pytest.mark.asyncio
async def test_homework_lesson_must_belong_to_subject(
    client: AsyncClient,
    auth_headers: dict,
    auth_token: str,
    test_subject: Subject,
    db_session,
):
    other = Subject(name="Геометрия")
    db_session.add(other)
    await db_session.flush()
    other_lesson = Lesson(
        subject_id=other.id,
        day_of_week=1,
        lesson_number=1,
        start_time="08:00",
        end_time="08:45",
    )
    db_session.add(other_lesson)
    await db_session.commit()
    await db_session.refresh(other_lesson)

    due = next_valid_due_date(1).isoformat()
    res_api = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={
            "subject_id": test_subject.id,
            "lesson_id": other_lesson.id,
            "title": "Чужой урок",
            "due_date": due,
        },
    )
    assert res_api.status_code == 400
    assert "не совпадает" in res_api.json()["detail"]

    valid = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={"subject_id": test_subject.id, "title": "Задание", "due_date": due},
    )
    assert valid.status_code == 201
    moved = await client.put(
        f"/api/v1/homework/{valid.json()['id']}",
        headers=auth_headers,
        json={"lesson_id": other_lesson.id},
    )
    assert moved.status_code == 400

    client.cookies.set(settings.COOKIE_NAME, auth_token)
    res_web = await client.post(
        "/homework",
        data={
            "subject_id": test_subject.id,
            "lesson_id": other_lesson.id,
            "title": "Чужой урок из формы",
            "due_date": due,
        },
        follow_redirects=False,
    )
    assert res_web.status_code == 400

    own_lesson = Lesson(
        subject_id=test_subject.id,
        day_of_week=2,
        lesson_number=1,
        start_time="08:00",
        end_time="08:45",
    )
    db_session.add(own_lesson)
    await db_session.commit()
    await db_session.refresh(own_lesson)
    attached = await client.post(
        "/api/v1/homework",
        headers=auth_headers,
        json={
            "subject_id": test_subject.id,
            "lesson_id": own_lesson.id,
            "title": "Привязанное",
            "due_date": due,
        },
    )
    assert attached.status_code == 201
    res_switch = await client.put(
        f"/api/v1/homework/{attached.json()['id']}",
        headers=auth_headers,
        json={"subject_id": other.id},
    )
    assert res_switch.status_code == 400
