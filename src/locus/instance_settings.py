from datetime import date, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ValidationError, field_validator, model_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from locus.config import get_settings
from locus.models.instance_setting import InstanceSetting

FALLBACK_TIMEZONE = "Asia/Almaty"
SEVEN_DAY_REQUIRES_SIX_DAY = "7-дневная учебная неделя требует 6-дневной"


def timezone_error(value: str) -> str | None:
    try:
        ZoneInfo(value)
    except Exception:
        return "Неизвестный часовой пояс. Пример: Asia/Almaty"
    return None


class InstanceSettings(BaseModel):
    """Instance-wide settings. Fields default to the env values in config.py."""

    timezone: str
    six_day_week: bool
    seven_day_week: bool

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        value = value.strip()
        if error := timezone_error(value):
            raise ValueError(error)
        return value

    @model_validator(mode="after")
    def _validate_week_length(self) -> "InstanceSettings":
        if self.seven_day_week and not self.six_day_week:
            raise ValueError(SEVEN_DAY_REQUIRES_SIX_DAY)
        return self


class InstanceSettingsUpdate(BaseModel):
    """Partial update payload for PUT /api/v1/settings."""

    timezone: str | None = None
    six_day_week: bool | None = None
    seven_day_week: bool | None = None

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if error := timezone_error(value):
            raise ValueError(error)
        return value

    @model_validator(mode="after")
    def _reject_explicit_nulls(self) -> "InstanceSettingsUpdate":
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f"Поле '{field}' не может быть null")
        return self


def env_timezone() -> str:
    value = get_settings().TIMEZONE.strip()
    return FALLBACK_TIMEZONE if timezone_error(value) else value


def default_instance_settings() -> InstanceSettings:
    six_day_week = get_settings().SIX_DAY_WEEK
    seven_day_week = get_settings().SEVEN_DAY_WEEK
    if seven_day_week and not six_day_week:
        six_day_week, seven_day_week = True, False
    return InstanceSettings(
        timezone=env_timezone(),
        six_day_week=six_day_week,
        seven_day_week=seven_day_week,
    )


async def stored_setting_keys(db: AsyncSession) -> set[str]:
    return set((await db.execute(select(InstanceSetting.key))).scalars().all())


async def load_instance_settings(db: AsyncSession) -> InstanceSettings:
    defaults = default_instance_settings()
    data = defaults.model_dump()
    for row in (await db.execute(select(InstanceSetting))).scalars().all():
        if row.key in InstanceSettings.model_fields:
            data[row.key] = row.value
    # Reset only invalid fields to defaults so one broken row cannot discard the rest
    for _ in range(len(InstanceSettings.model_fields)):
        try:
            return InstanceSettings(**data)
        except ValidationError as exc:
            bad = {error["loc"][0] for error in exc.errors() if error.get("loc")}
            if not bad:
                bad = {"six_day_week", "seven_day_week"}
            changed = False
            for field in bad & InstanceSettings.model_fields.keys():
                if data[field] != getattr(defaults, field):
                    data[field] = getattr(defaults, field)
                    changed = True
            if not changed:
                break
    return defaults


async def save_instance_settings(db: AsyncSession, data: dict[str, Any]) -> None:
    defaults = default_instance_settings().model_dump()
    for key, value in data.items():
        row = await db.get(InstanceSetting, key)
        if key in defaults and value == defaults[key]:
            if row is not None:
                await db.delete(row)
            continue
        if row is None:
            db.add(InstanceSetting(key=key, value=value))
        else:
            row.value = value
    await db.commit()
    await refresh_settings_cache(db)


async def reset_instance_setting(db: AsyncSession, key: str) -> None:
    await db.execute(delete(InstanceSetting).where(InstanceSetting.key == key))
    if key == "six_day_week" and not default_instance_settings().six_day_week:
        seven = await db.get(InstanceSetting, "seven_day_week")
        if seven is not None and seven.value:
            await db.delete(seven)
    await db.commit()
    await refresh_settings_cache(db)


_cached_settings: InstanceSettings | None = None


def set_cached_settings(settings: InstanceSettings | None) -> None:
    global _cached_settings
    _cached_settings = settings


def reset_instance_settings_cache() -> None:
    set_cached_settings(None)


async def refresh_settings_cache(db: AsyncSession) -> None:
    set_cached_settings(await load_instance_settings(db))


def _current_settings() -> InstanceSettings:
    return _cached_settings if _cached_settings is not None else default_instance_settings()


def get_timezone() -> ZoneInfo:
    # shortcut: per-process cache, other workers pick up a new timezone only after a restart
    name = _current_settings().timezone
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo(FALLBACK_TIMEZONE)


def get_school_days() -> tuple[int, ...]:
    current = _current_settings()
    last_day = 7 if current.seven_day_week else 6 if current.six_day_week else 5
    return tuple(range(1, last_day + 1))


def get_last_school_day() -> int:
    return get_school_days()[-1]


def is_school_weekday(day_of_week: int) -> bool:
    return 1 <= day_of_week <= get_last_school_day()


def is_school_date(value: date) -> bool:
    return is_school_weekday(value.isoweekday())


def next_school_date(value: date) -> date:
    candidate = value
    for _ in range(7):
        if is_school_date(candidate):
            return candidate
        candidate += timedelta(days=1)
    return value


def previous_school_date(value: date) -> date:
    candidate = value
    for _ in range(7):
        if is_school_date(candidate):
            return candidate
        candidate -= timedelta(days=1)
    return value
