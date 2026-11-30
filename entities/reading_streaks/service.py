from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from loguru import logger
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.models.reading_sessions import ReadingSession
from core.models.reading_streak_state import ReadingStreak, StreakGoalType
from core.models.streak_freeze_days import StreakFreezeSource
from entities.reading_streak_milestones import crud as milestone_crud
from entities.reading_streak_milestones.schema import StreakMilestoneCreate
from entities.reading_streaks import crud as streak_crud
from entities.reading_streaks.schema import ReadingStreakDetailSchema
from entities.streak_freeze_days import crud as freeze_crud
from entities.streak_freeze_days.schema import StreakFreezeDayCreate

KYIV_TZ = ZoneInfo("Europe/Kyiv")
DEFAULT_MILESTONES: tuple[int, ...] = tuple([i for i in range(1, 10_000, 5)])


def get_kyiv_today() -> date:
    return datetime.now(KYIV_TZ).date()


def _day_bounds_utc(target_day: date) -> tuple[datetime, datetime]:
    start_local = datetime.combine(target_day, time.min, tzinfo=KYIV_TZ)
    end_local = datetime.combine(target_day, time.max, tzinfo=KYIV_TZ)
    return start_local.astimezone(ZoneInfo("UTC")), end_local.astimezone(
        ZoneInfo("UTC")
    )


def _session_pages(session_obj: ReadingSession) -> int:
    start_page = getattr(session_obj, "start_page", None)
    end_page = getattr(session_obj, "end_page", None)

    if start_page is not None and end_page is not None:
        return max(0, int(end_page) - int(start_page))
    return max(0, int(getattr(session_obj, "pages_read", 0) or 0))


def _session_minutes(session_obj: ReadingSession) -> int:
    net_seconds = getattr(session_obj, "net_duration_seconds", None)

    if net_seconds is not None and net_seconds > 0:
        return max(1, int(net_seconds) // 60)

    duration_minutes = getattr(session_obj, "duration_minutes", None)
    if duration_minutes is not None:
        return max(0, int(duration_minutes))

    started_at = getattr(session_obj, "started_at", None)
    ended_at = getattr(session_obj, "ended_at", None)

    if started_at and ended_at and ended_at > started_at:
        seconds = int((ended_at - started_at).total_seconds())
        return max(1, seconds // 60)

    return 0


async def calculate_today_progress(
    db: AsyncSession,
    user_id: str,
    goal_type: StreakGoalType,
    target_day: date | None = None,
) -> int:
    day = target_day or get_kyiv_today()
    start_utc, end_utc = _day_bounds_utc(day)

    activity_dt = ReadingSession.ended_at.is_not(None)
    statement = select(ReadingSession).where(
        ReadingSession.user_id == user_id,
        activity_dt,
        ReadingSession.ended_at >= start_utc,
        ReadingSession.ended_at <= end_utc,
    )
    result = await db.execute(statement)
    sessions = list(result.scalars().all())

    if goal_type == StreakGoalType.PAGES:
        return sum(_session_pages(s) for s in sessions)

    return sum(_session_minutes(s) for s in sessions)


async def sync_streak_milestones(
    db: AsyncSession,
    streak: ReadingStreak,
    milestones: tuple[int, ...] = DEFAULT_MILESTONES,
) -> list[int]:
    newly_unlocked: list[int] = []

    for threshold in milestones:
        if streak.current_streak < threshold:
            continue

        existing = await milestone_crud.get_user_milestone_by_days(
            session=db, user_id=streak.user_id, milestone_days=threshold
        )

        if existing:
            continue

        payload = StreakMilestoneCreate(
            user_id=streak.user_id, streak_id=streak.id, milestone_days=threshold
        )

        try:
            await milestone_crud.create_milestone(session=db, milestone_data=payload)
            newly_unlocked.append(threshold)
        except IntegrityError:
            await db.rollback()

    return newly_unlocked


async def process_reading_session_completion(
    db: AsyncSession, user_id: str, active_date: date | None = None
) -> dict:
    today = active_date or get_kyiv_today()
    streak, _ = await streak_crud.get_or_create_streak(
        session=db, user_id=user_id, with_relations=False
    )

    today_progress = await calculate_today_progress(
        db, user_id, goal_type=streak.goal_type, target_day=today
    )

    goal_completed = today_progress >= streak.daily_goal_value
    unlocked_milestones: list[int] = []

    if goal_completed:
        if streak.last_active_date == today:
            pass
        elif streak.last_active_date == today - timedelta(days=1):
            streak.current_streak += 1
            streak.last_active_date = today
        else:
            streak.current_streak = 1
            streak.last_active_date = today

        if streak.current_streak > streak.best_streak:
            streak.best_streak = streak.current_streak

        await db.commit()
        await db.refresh(streak)
        unlocked_milestones = await sync_streak_milestones(db=db, streak=streak)

        logger.info(
            f"Streak recalculated for user {user_id}: current={streak.current_streak}, "
            f"best={streak.best_streak}, unlocked={unlocked_milestones}"
        )

    return {
        "streak": streak,
        "today_progress": today_progress,
        "is_goal_completed_today": goal_completed,
        "newly_unlocked_milestones": unlocked_milestones,
    }


async def get_streak_detail(
    db: AsyncSession, user_id: str, with_relations: bool = True
) -> ReadingStreakDetailSchema:
    streak, _ = await streak_crud.get_or_create_streak(
        session=db,
        user_id=user_id,
        with_relations=with_relations,
    )
    today_progress = await calculate_today_progress(
        db=db,
        user_id=user_id,
        goal_type=streak.goal_type,
        target_day=get_kyiv_today(),
    )
    detail = ReadingStreakDetailSchema.model_validate(streak)
    detail.today_progress = today_progress
    detail.is_goal_completed_today = today_progress >= streak.daily_goal_value
    return detail


async def run_daily_streak_check(
    db: AsyncSession, reference_date: date | None = None
) -> dict[str, int]:
    today = reference_date or get_kyiv_today()
    yesterday = today - timedelta(days=1)

    streaks_to_check = await streak_crud.get_active_streaks_for_check(
        session=db, cutoff_date=yesterday
    )

    frozen_count = reset_count = 0

    for streak in streaks_to_check:
        existing_freeze = await freeze_crud.get_freeze_day_by_date(
            db, streak.user_id, yesterday
        )

        if existing_freeze:
            continue

        if streak.freezes_available > 0:
            freeze_payload = StreakFreezeDayCreate(
                user_id=streak.user_id,
                streak_id=streak.id,
                frozen_date=yesterday,
                source=StreakFreezeSource.AUTOMATIC,
            )

            try:
                await freeze_crud.create_freeze_day(db, freeze_payload)
                await streak_crud.consume_streak_freeze(db, streak)
                frozen_count += 1
            except IntegrityError:
                await db.rollback()
        else:
            await streak_crud.reset_current_streak(session=db, streak=streak)
            reset_count += 1

        logger.info(
            f"Daily streak check completed for date={today}: "
            f"checked={len(streaks_to_check)}, frozen={frozen_count}, reset={reset_count}"
        )
        return {
            "checked": len(streaks_to_check),
            "frozen": frozen_count,
            "reset": reset_count,
        }
