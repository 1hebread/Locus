from typing import List

from pydantic import BaseModel, Field


class DutyEntryOut(BaseModel):
    student_id: int
    full_name: str
    absent: bool = False


class DutyDayUpdate(BaseModel):
    student_ids: List[int] = Field(default_factory=list)


class DutyDayOut(BaseModel):
    day_of_week: int
    name: str
    entries: List[DutyEntryOut]
    is_today: bool
