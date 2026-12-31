from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from locus.api.deps import get_current_admin
from locus.database import get_db
from locus.instance_settings import (
    InstanceSettings,
    InstanceSettingsUpdate,
    load_instance_settings,
    save_instance_settings,
)
from locus.models.user import User

router = APIRouter(prefix="/settings", tags=["Settings"])


@router.get("", response_model=InstanceSettings)
async def read_instance_settings(
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Get instance-wide settings (admin only)."""
    return await load_instance_settings(db)


@router.put("", response_model=InstanceSettings)
async def update_instance_settings(
    data: InstanceSettingsUpdate,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Update instance-wide settings (admin only); omitted fields keep their values."""
    update = data.model_dump(exclude_unset=True)
    current = await load_instance_settings(db)
    try:
        updated = InstanceSettings(**{**current.model_dump(), **update})
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        )
    await save_instance_settings(db, update)
    return updated
