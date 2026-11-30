from fastapi import APIRouter, Depends, HTTPException, Query, status
from loguru import logger
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.models import db_helper
from . import crud
from .schema import (
    ReadingStreakCreate,
    ReadingStreakDetailSchema,
    ReadingStreakGoalUpdate,
    ReadingStreakSchema,
    ReadingStreakUpdatePartial,
)
from utils.auth import get_current_user_id

router = APIRouter(tags=["Reading Streak"])


@router.get("/", response_model=ReadingStreakDetailSchema)
async def get_my_streak(
    with_relations: bool = Query(True, description="Підтягнути заморожені дні та віхи"),
    user_id: str = Depends(get_current_user_id),
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    logger.info(
        f"Getting reading streak for user {user_id} (with_relations={with_relations})"
    )

    streak, _ = await crud.get_or_create_streak(session, user_id, with_relations)

    return ReadingStreakDetailSchema.model_validate(streak)


@router.post(
    "/", response_model=ReadingStreakSchema, status_code=status.HTTP_201_CREATED
)
async def create_my_streak(
    data: ReadingStreakUpdatePartial,
    user_id: str = Depends(get_current_user_id),
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    payload = ReadingStreakCreate(
        user_id=user_id, **data.model_dump(exclude_unset=True)
    )

    try:
        return await crud.create_streak(session=session, streak_data=payload)
    except IntegrityError as e:
        detail = (
            e._notes[0]
            if getattr(e, "_notes", None)
            else "Reading streak for this user already exists"
        )
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


@router.patch("/", response_model=ReadingStreakSchema)
async def patch_my_streak(
    data: ReadingStreakUpdatePartial,
    user_id: str = Depends(get_current_user_id),
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    streak, _ = await crud.get_or_create_streak(session, user_id)

    return await crud.update_streak(session, streak, streak_update=data, partial=True)


@router.patch("/goal", response_model=ReadingStreakSchema)
async def update_my_streak_goal(
    goal_data: ReadingStreakGoalUpdate,
    user_id: str = Depends(get_current_user_id),
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    streak, _ = await crud.get_or_create_streak(session, user_id)
    return await crud.update_streak_goal(session, streak, goal_data)


@router.post("/freezes/add", response_model=ReadingStreakSchema)
async def add_freeze_to_my_streak(
    amount: int = Query(
        1, ge=1, le=30, description="Кількість заморозок для додавання"
    ),
    user_id: str = Depends(get_current_user_id),
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    streak, _ = await crud.get_or_create_streak(session, user_id)
    return await crud.add_streak_freezes(session, streak, amount)


@router.post("/reset", response_model=ReadingStreakSchema)
async def reset_my_streak(
    user_id: str = Depends(get_current_user_id),
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    streak, _ = await crud.get_or_create_streak(session, user_id)
    return await crud.reset_current_streak(session, streak)


@router.delete("/", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_streak(
    user_id: str = Depends(get_current_user_id),
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    deleted = await crud.delete_streak(session, user_id)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Reading streak not found"
        )

    return None
