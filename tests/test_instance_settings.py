from types import SimpleNamespace

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from locus.config import get_settings
from locus.constants import get_current_datetime
from locus.instance_settings import (
    default_instance_settings,
    get_last_school_day,
    get_school_days,
    get_timezone,
    load_instance_settings,
    reset_instance_setting,
    reset_instance_settings_cache,
)
from locus.models.instance_setting import InstanceSetting
from locus.models.user import User

settings = get_settings()
ENV_TZ = settings.TIMEZONE
DEFAULT_SETTINGS = {
    "timezone": ENV_TZ,
    "six_day_week": True,
    "seven_day_week": False,
}


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    reset_instance_settings_cache()
    yield
    reset_instance_settings_cache()


@pytest.mark.asyncio
async def test_api_settings_default_to_env(
    client: AsyncClient,
    test_user: User,
    auth_headers: dict,
):
    res = await client.get("/api/v1/settings", headers=auth_headers)

    assert res.status_code == 200
    assert res.json() == DEFAULT_SETTINGS


@pytest.mark.asyncio
async def test_api_settings_require_admin(
    client: AsyncClient,
    regular_user: User,
    regular_auth_headers: dict,
):
    res = await client.get("/api/v1/settings", headers=regular_auth_headers)
    assert res.status_code == 403

    res = await client.put(
        "/api/v1/settings",
        json={"timezone": "UTC"},
        headers=regular_auth_headers,
    )
    assert res.status_code == 403


@pytest.mark.asyncio
async def test_api_settings_put_persists_and_applies(
    client: AsyncClient,
    test_user: User,
    auth_headers: dict,
):
    res = await client.put(
        "/api/v1/settings",
        json={"timezone": "UTC"},
        headers=auth_headers,
    )

    assert res.status_code == 200
    assert res.json() == {**DEFAULT_SETTINGS, "timezone": "UTC"}
    assert get_timezone().key == "UTC"
    assert get_current_datetime().tzinfo.key == "UTC"

    res = await client.get("/api/v1/settings", headers=auth_headers)
    assert res.json() == {**DEFAULT_SETTINGS, "timezone": "UTC"}


@pytest.mark.asyncio
async def test_api_settings_partial_put_keeps_other_values(
    client: AsyncClient,
    test_user: User,
    auth_headers: dict,
):
    res = await client.put(
        "/api/v1/settings",
        json={"six_day_week": False},
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert res.json()["six_day_week"] is False
    assert res.json()["seven_day_week"] is False
    assert res.json()["timezone"] == ENV_TZ
    assert get_school_days() == (1, 2, 3, 4, 5)

    res = await client.put(
        "/api/v1/settings",
        json={"timezone": "UTC"},
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert res.json()["six_day_week"] is False
    assert res.json()["timezone"] == "UTC"


@pytest.mark.asyncio
async def test_api_settings_seven_day_modes(
    client: AsyncClient,
    test_user: User,
    auth_headers: dict,
):
    res = await client.put(
        "/api/v1/settings",
        json={"seven_day_week": True},
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert res.json()["six_day_week"] is True
    assert res.json()["seven_day_week"] is True
    assert get_school_days() == (1, 2, 3, 4, 5, 6, 7)
    assert get_last_school_day() == 7

    res = await client.put(
        "/api/v1/settings",
        json={"six_day_week": False},
        headers=auth_headers,
    )
    assert res.status_code == 422
    assert "7-дневная учебная неделя требует 6-дневной" in res.text
    assert get_school_days() == (1, 2, 3, 4, 5, 6, 7)


@pytest.mark.asyncio
async def test_api_settings_reject_unknown_timezone(
    client: AsyncClient,
    test_user: User,
    auth_headers: dict,
):
    res = await client.put(
        "/api/v1/settings",
        json={"timezone": "Mars/Olympus"},
        headers=auth_headers,
    )

    assert res.status_code == 422
    assert get_timezone().key == ENV_TZ


@pytest.mark.asyncio
async def test_config_page_shows_default_timezone(
    client: AsyncClient,
    test_user: User,
    auth_token: str,
):
    client.cookies.set(settings.COOKIE_NAME, auth_token)
    res = await client.get("/admin/settings")

    assert res.status_code == 200
    assert "Конфигурация" in res.text
    assert ENV_TZ in res.text
    assert "Система" in res.text


@pytest.mark.asyncio
async def test_config_page_week_controls(
    client: AsyncClient,
    test_user: User,
    auth_token: str,
):
    client.cookies.set(settings.COOKIE_NAME, auth_token)
    res = await client.get("/admin/settings")

    assert res.status_code == 200
    assert "Учебная неделя" in res.text
    assert "6-дневная учебная неделя (понедельник–суббота)" in res.text
    assert "7-дневная учебная неделя (понедельник–воскресенье)" in res.text
    assert "Добавляет воскресенье как учебный день" in res.text
    assert "Надеюсь, этот параметр не будет включён" in res.text
    assert 'id="six_day_week"' in res.text
    assert 'id="seven_day_week"' in res.text
    assert "if (seven.checked && !six.checked) six.checked = true" in res.text
    assert 'disabled' not in res.text.split('id="seven_day_week"')[1].split('>')[0]


@pytest.mark.asyncio
async def test_config_page_forbidden_for_regular_user(
    client: AsyncClient,
    regular_user: User,
    regular_token: str,
):
    client.cookies.set(settings.COOKIE_NAME, regular_token)
    res = await client.get("/admin/settings")

    assert res.status_code == 403


@pytest.mark.asyncio
async def test_config_save_and_reset(
    client: AsyncClient,
    test_user: User,
    auth_token: str,
):
    client.cookies.set(settings.COOKIE_NAME, auth_token)

    res = await client.post(
        "/admin/settings",
        data={"timezone": "UTC"},
        follow_redirects=False,
    )
    assert res.status_code == 303
    assert res.headers["Location"] == "/admin/settings?saved=1"
    assert get_timezone().key == "UTC"

    page = await client.get("/admin/settings?saved=1")
    assert "Сохранено." in page.text
    assert 'formaction="/admin/settings/reset/timezone"' in page.text

    res = await client.post(
        "/admin/settings/reset/timezone",
        follow_redirects=False,
    )
    assert res.status_code == 303
    assert res.headers["Location"] == "/admin/settings?reset=1"
    assert get_timezone().key == ENV_TZ


@pytest.mark.asyncio
async def test_config_save_and_reset_school_week(
    client: AsyncClient,
    test_user: User,
    auth_token: str,
):
    client.cookies.set(settings.COOKIE_NAME, auth_token)

    # Saving env defaults stores no overrides
    res = await client.post(
        "/admin/settings",
        data={"section": "week", "six_day_week": "on"},
        follow_redirects=False,
    )
    assert res.status_code == 303
    page = await client.get("/admin/settings?saved=1")
    assert 'formaction="/admin/settings/reset/six_day_week"' not in page.text
    assert 'formaction="/admin/settings/reset/seven_day_week"' not in page.text

    # Both unchecked -> 5-day week
    res = await client.post(
        "/admin/settings",
        data={"section": "week"},
        follow_redirects=False,
    )
    assert res.status_code == 303
    assert get_school_days() == (1, 2, 3, 4, 5)

    page = await client.get("/admin/settings?saved=1")
    assert 'formaction="/admin/settings/reset/six_day_week"' in page.text
    assert 'formaction="/admin/settings/reset/seven_day_week"' not in page.text

    # Reset only six-day -> env defaults: 6-day on, 7-day off
    res = await client.post(
        "/admin/settings/reset/six_day_week",
        follow_redirects=False,
    )
    assert res.status_code == 303
    assert get_school_days() == (1, 2, 3, 4, 5, 6)

    # Both checked -> 7-day week
    res = await client.post(
        "/admin/settings",
        data={"section": "week", "six_day_week": "on", "seven_day_week": "on"},
        follow_redirects=False,
    )
    assert res.status_code == 303
    assert get_school_days() == (1, 2, 3, 4, 5, 6, 7)

    page = await client.get("/admin/settings?saved=1")
    assert 'formaction="/admin/settings/reset/six_day_week"' not in page.text
    assert 'formaction="/admin/settings/reset/seven_day_week"' in page.text

    res = await client.post(
        "/admin/settings/reset/seven_day_week",
        follow_redirects=False,
    )
    assert res.status_code == 303
    assert get_school_days() == (1, 2, 3, 4, 5, 6)


@pytest.mark.asyncio
async def test_config_save_rejects_seven_day_without_six(
    client: AsyncClient,
    test_user: User,
    auth_token: str,
):
    client.cookies.set(settings.COOKIE_NAME, auth_token)

    res = await client.post(
        "/admin/settings",
        data={"section": "week", "seven_day_week": "on"},
    )

    assert res.status_code == 400
    assert "7-дневная учебная неделя требует 6-дневной" in res.text
    assert get_school_days() == (1, 2, 3, 4, 5, 6)


@pytest.mark.asyncio
async def test_config_save_rejects_unknown_timezone(
    client: AsyncClient,
    test_user: User,
    auth_token: str,
):
    client.cookies.set(settings.COOKIE_NAME, auth_token)

    res = await client.post("/admin/settings", data={"timezone": "Mars/Olympus"})

    assert res.status_code == 400
    assert "Неизвестный часовой пояс" in res.text
    assert get_timezone().key == ENV_TZ


@pytest.mark.asyncio
async def test_invalid_week_combination_keeps_other_settings(db_session: AsyncSession):
    db_session.add_all(
        [
            InstanceSetting(key="timezone", value="UTC"),
            InstanceSetting(key="six_day_week", value=False),
            InstanceSetting(key="seven_day_week", value=True),
        ]
    )
    await db_session.commit()

    loaded = await load_instance_settings(db_session)
    defaults = default_instance_settings()

    assert loaded.timezone == "UTC"
    assert loaded.six_day_week is defaults.six_day_week
    assert loaded.seven_day_week is defaults.seven_day_week


@pytest.mark.asyncio
async def test_reset_six_day_week_clears_incompatible_seven_day_override(
    db_session: AsyncSession,
    monkeypatch,
):
    monkeypatch.setattr(
        "locus.instance_settings.get_settings",
        lambda: SimpleNamespace(
            TIMEZONE=ENV_TZ,
            SIX_DAY_WEEK=False,
            SEVEN_DAY_WEEK=False,
        ),
    )
    db_session.add_all(
        [
            InstanceSetting(key="timezone", value="UTC"),
            InstanceSetting(key="six_day_week", value=True),
            InstanceSetting(key="seven_day_week", value=True),
        ]
    )
    await db_session.commit()

    await reset_instance_setting(db_session, "six_day_week")

    loaded = await load_instance_settings(db_session)
    assert loaded.timezone == "UTC"
    assert loaded.six_day_week is False
    assert loaded.seven_day_week is False
    keys = set((await db_session.execute(select(InstanceSetting.key))).scalars().all())
    assert keys == {"timezone"}


@pytest.mark.asyncio
async def test_broken_stored_value_falls_back_to_env(db_session: AsyncSession):
    db_session.add(InstanceSetting(key="timezone", value="Not/AZone"))
    db_session.add(InstanceSetting(key="unknown_future_key", value={"anything": 1}))
    await db_session.commit()

    loaded = await load_instance_settings(db_session)

    assert loaded.timezone == ENV_TZ


@pytest.mark.asyncio
async def test_config_htmx_save_and_error_return_partial(
    client: AsyncClient,
    test_user: User,
    auth_token: str,
):
    client.cookies.set(settings.COOKIE_NAME, auth_token)

    res = await client.post(
        "/admin/settings",
        data={"timezone": "UTC"},
        headers={"HX-Request": "true"},
    )
    assert res.status_code == 200
    assert 'id="config-settings"' in res.text
    assert "Сохранено." in res.text
    assert "<html" not in res.text
    assert get_timezone().key == "UTC"

    res = await client.post(
        "/admin/settings",
        data={"timezone": "Mars/Olympus"},
        headers={"HX-Request": "true"},
    )
    assert res.status_code == 200
    assert "Неизвестный часовой пояс" in res.text
    assert 'id="config-settings"' in res.text

    res = await client.post(
        "/admin/settings/reset/timezone",
        headers={"HX-Request": "true"},
    )
    assert res.status_code == 200
    assert "Сброшено к значению по умолчанию." in res.text
    assert get_timezone().key == ENV_TZ
