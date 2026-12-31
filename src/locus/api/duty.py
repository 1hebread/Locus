from typing import List

from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy.ext.asyncio import AsyncSession

from locus.api.deps import get_current_headman, get_current_user
from locus.database import get_db
from locus.duty import load_duty_days, set_duty_students, unknown_student_ids
from locus.instance_settings import is_school_weekday
from locus.models.user import User
from locus.schemas.duty import DutyDayOut, DutyDayUpdate

router = APIRouter(prefix="/duty", tags=["Duty"])


@router.get("", response_model=List[DutyDayOut])
async def list_duty_days(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Duty roster for the active school weekdays."""
    return await load_duty_days(db)


@router.put("/{day_of_week}", response_model=DutyDayOut)
async def update_duty_day(
    data: DutyDayUpdate,
    day_of_week: int = Path(ge=1, le=7),
    current_user: User = Depends(get_current_headman),
    db: AsyncSession = Depends(get_db),
):
    """Replace one school weekday's duty list with class roster students (headman/admin only)."""
    if not is_school_weekday(day_of_week):
        day_name = "воскресенье" if day_of_week == 7 else "субботу" if day_of_week == 6 else "этот день"
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Нельзя назначить дежурных на {day_name}",
        )
    if await unknown_student_ids(db, data.student_ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ученик не найден",
        )
    await set_duty_students(db, day_of_week, data.student_ids)
    await db.commit()
    days = await load_duty_days(db)
    return days[day_of_week - 1]
