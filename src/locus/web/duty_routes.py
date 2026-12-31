from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from locus.api.deps import get_current_headman_web, get_current_user_web
from locus.database import get_db
from locus.duty import (
    load_active_students,
    load_duty_days,
    set_duty_students,
    unknown_student_ids,
)
from locus.instance_settings import is_school_weekday
from locus.models.user import User
from locus.templates_config import templates

router = APIRouter(prefix="/duty", tags=["Web Duty"])


@router.get("", response_class=HTMLResponse)
async def duty_page(
    request: Request,
    current_user: User = Depends(get_current_user_web),
    db: AsyncSession = Depends(get_db),
):
    return templates.TemplateResponse(
        request=request,
        name="duty/index.html",
        context={
            "current_user": current_user,
            "active_page": "duty",
            "days": await load_duty_days(db),
            "students": (
                await load_active_students(db)
                if current_user.is_headman or current_user.is_admin
                else []
            ),
        },
    )


@router.post("/{day_of_week}")
async def save_duty_day(
    request: Request,
    day_of_week: int = Path(ge=1, le=7),
    current_user: User = Depends(get_current_headman_web),
    db: AsyncSession = Depends(get_db),
):
    if not is_school_weekday(day_of_week):
        day_name = "воскресенье" if day_of_week == 7 else "субботу" if day_of_week == 6 else "этот день"
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Нельзя назначить дежурных на {day_name}",
        )

    form = await request.form()
    try:
        student_ids = [int(value) for value in form.getlist("student_ids")]
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Некорректный ученик",
        )

    if await unknown_student_ids(db, student_ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ученик не найден",
        )

    await set_duty_students(db, day_of_week, student_ids)
    await db.commit()
    return RedirectResponse(url="/duty", status_code=status.HTTP_303_SEE_OTHER)
