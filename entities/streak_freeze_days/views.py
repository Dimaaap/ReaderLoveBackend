from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from loguru import logger
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.models import db_helper
from core.models.streak_freeze_days import StreakFreezeSource
from entities.reading_streaks import crud as streak_crud
from entities.streak_freeze_days import crud as freeze_crud
from entities.streak_freeze_days.schema import (
    StreakFreezeDayCreate,
    StreakFreezeDaySchema,
    StreakFreezeDayUpdatePartial,
)
from utils.auth import get_current_user_id

router = APIRouter(tags=["Streak Freeze Day"])


@router.get("/", response_model=list[StreakFreezeDaySchema])
async def get_my_freeze_days(
    start_date: date | None = Query(
        None, description="Початкова дата діапазону (YYYY-MM-DD)"
    ),
    end_date: date | None = Query(
        None, description="Кінцева дата діапазону (YYYY-MM-DD)"
    ),
    user_id: str = Depends(get_current_user_id),
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    logger.info(
        f"Getting freeze days for user {user_id} (start_date={start_date}, end_date={end_date})"
    )

    return await freeze_crud.get_user_freeze_days(
        session, user_id, start_date, end_date
    )


@router.get("/{frozen_date}", response_model=StreakFreezeDaySchema)
async def get_freeze_day_by_date(
    frozen_date: date,
    user_id: str = Depends(get_current_user_id),
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    freeze_day = await freeze_crud.get_freeze_day_by_date(session, user_id, frozen_date)

    if not freeze_day:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Freeze day not found"
        )
    return freeze_day


@router.post(
    "/", response_model=StreakFreezeDaySchema, status_code=status.HTTP_201_CREATED
)
async def create_manual_freeze_day(
    frozen_date: date,
    source: StreakFreezeSource = Query(
        StreakFreezeSource.MANUAL,
        description="Джерело заморозки (manual, automatic, reward)",
    ),
    user_id: str = Depends(get_current_user_id),
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    streak, _ = await streak_crud.get_or_create_streak(session, user_id)

    if streak.freezes_available <= 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No available streak freezes left",
        )

    existing = await freeze_crud.get_freeze_day_by_date(session, user_id, frozen_date)

    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Freeze day already exists for this date",
        )

    payload = StreakFreezeDayCreate(
        user_id=user_id, streak_id=streak.id, frozen_date=frozen_date, source=source
    )

    try:
        freeze_day = await freeze_crud.create_freeze_day(session, payload)
    except IntegrityError as e:
        detail = (
            e._notes[0]
            if getattr(e, "_notes", None)
            else "Freeze day already exists for this date"
        )
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)

    await streak_crud.consume_streak_freeze(session, streak)

    if streak.last_active_date is None or frozen_date > streak.last_active_date:
        streak.last_active_date = frozen_date
        if streak.current_streak == 0:
            streak.current_streak = 1
        if streak.current_streak > streak.best_streak:
            streak.best_streak = streak.current_streak
        await session.commit()
        await session.refresh(streak)

    return freeze_day


@router.patch("/{frozen_date}", response_model=StreakFreezeDaySchema)
async def patch_freeze_day(
    frozen_date: date,
    data: StreakFreezeDayUpdatePartial,
    user_id: str = Depends(get_current_user_id),
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    freeze_day = await freeze_crud.get_freeze_day_by_date(session, user_id, frozen_date)

    if not freeze_day:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Freeze day not found"
        )

    return await freeze_crud.update_freeze_day(session, freeze_day, data, True)


@router.delete("/{frozen_date}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_freeze_day(
    frozen_date: date,
    user_id: str = Depends(get_current_user_id),
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    deleted = await freeze_crud.delete_freeze_day(session, user_id, frozen_date)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Freeze day not found"
        )

    return None
