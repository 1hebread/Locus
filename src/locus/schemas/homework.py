from datetime import date, datetime
from typing import Any, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator

from locus.constants import HomeworkStatus
from locus.homework_rules import HOMEWORK_TITLE_MAX_LENGTH, homework_date_error
from locus.schemas.subject import SubjectOut


class HomeworkBase(BaseModel):
    subject_id: int
    lesson_id: Optional[int] = None
    title: str = Field(min_length=1, max_length=HOMEWORK_TITLE_MAX_LENGTH)
    due_date: date
    subgroup: Optional[str] = None
    status: HomeworkStatus = HomeworkStatus.TODO

    @field_validator("subgroup", mode="before")
    @classmethod
    def normalize_subgroup(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        v_str = str(v).strip()
        if not v_str or v_str in ("0", "all", "none", "None"):
            return None
        if v_str not in ("1", "2", "boys", "girls"):
            raise ValueError("Подгруппа должна быть 1, 2, 'boys' или 'girls'")
        return v_str


class HomeworkIn(HomeworkBase):
    """Input-only rules. Output schemas must not inherit them: a stored row that
    breaks a rule (e.g. a legacy Sunday due_date) would fail the whole response."""

    @field_validator("title", mode="before")
    @classmethod
    def strip_title(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v

    @field_validator("title")
    @classmethod
    def validate_title(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Текст задания не может быть пустым")
        return v

    @field_validator("due_date")
    @classmethod
    def validate_school_day(cls, v: date) -> date:
        if error := homework_date_error(v):
            raise ValueError(error)
        return v


class HomeworkCreate(HomeworkIn):
    pass


class HomeworkUpdate(BaseModel):
    subject_id: Optional[int] = None
    lesson_id: Optional[int] = None
    title: Optional[str] = Field(default=None, min_length=1, max_length=HOMEWORK_TITLE_MAX_LENGTH)
    due_date: Optional[date] = None
    subgroup: Optional[str] = None
    status: Optional[HomeworkStatus] = None

    @field_validator("subgroup", mode="before")
    @classmethod
    def normalize_subgroup(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        v_str = str(v).strip()
        if not v_str or v_str in ("0", "all", "none", "None"):
            return None
        if v_str not in ("1", "2", "boys", "girls"):
            raise ValueError("Подгруппа должна быть 1, 2, 'boys' или 'girls'")
        return v_str

    @field_validator("title", mode="before")
    @classmethod
    def strip_title(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v

    @field_validator("title")
    @classmethod
    def validate_title(cls, v: Optional[str]) -> str:
        if v is None or not v.strip():
            raise ValueError("Текст задания не может быть пустым")
        return v.strip()

    @field_validator("due_date")
    @classmethod
    def validate_school_day(cls, v: Optional[date]) -> date:
        if v is None:
            raise ValueError("Дата сдачи не может быть пустой")
        if error := homework_date_error(v):
            raise ValueError(error)
        return v

    @field_validator("subject_id", "status")
    @classmethod
    def check_not_none(cls, v: Any, info) -> Any:
        if v is None:
            raise ValueError(f"Поле '{info.field_name}' не может быть пустым")
        return v


class HomeworkStatusUpdate(BaseModel):
    status: HomeworkStatus


class HomeworkOut(HomeworkBase):
    id: int
    created_at: datetime
    updated_at: datetime
    subject: Optional[SubjectOut] = None

    model_config = ConfigDict(from_attributes=True)
