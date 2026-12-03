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
UTC_TZ = ZoneInfo("UTC")
DEFAULT_MILESTONES: tuple[int, ...] = tuple(range(5, 10_001, 5))


def get_kyiv_today() -> date:
    return datetime.now(KYIV_TZ).date()


def _day_bounds_utc(target_day: date, naive: bool = False) -> tuple[datetime, datetime]:
    start_local = datetime.combine(target_day, time.min, tzinfo=KYIV_TZ)
    end_local = datetime.combine(target_day, time.max, tzinfo=KYIV_TZ)
    start_utc = start_local.astimezone(UTC_TZ)
    end_utc = end_local.astimezone(UTC_TZ)

    if naive:
        return start_utc.replace(tzinfo=None), end_utc.replace(tzinfo=None)
    return start_utc, end_utc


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
    if duration_minutes is not None and duration_minutes > 0:
        return int(duration_minutes)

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

    col_type = getattr(ReadingSession.ended_at.type, "tzinfo", None)
    is_naive_col = (
        getattr(ReadingSession.ended_at.type, "timezone", True) is False
        or col_type is None
    )

    start_dt, end_dt = _day_bounds_utc(day, naive=False)
    statement = select(ReadingSession).where(
        ReadingSession.user_id == str(user_id),
        ReadingSession.ended_at.is_not(None),
    )
    result = await db.execute(statement)
    all_finished = list(result.scalars().all())

    filtered_sessions: list[ReadingSession] = []
    for s in all_finished:
        ended = s.ended_at
        if ended is None:
            continue
        if ended.tzinfo is None:
            ended_utc = ended.replace(tzinfo=UTC_TZ)
        else:
            ended_utc = ended.astimezone(UTC_TZ)

        if start_dt <= ended_utc <= end_dt:
            filtered_sessions.append(s)

    if goal_type == StreakGoalType.PAGES:
        return sum(_session_pages(s) for s in filtered_sessions)

    return sum(_session_minutes(s) for s in filtered_sessions)


async def sync_streak_milestones(
    db: AsyncSession,
    streak: ReadingStreak,
    milestones: tuple[int, ...] = DEFAULT_MILESTONES,
) -> tuple[list[int], int]:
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

    granted_freezes = 0
    if newly_unlocked:
        granted_freezes = await _grant_milestone_freezes(
            streak=streak, count=len(newly_unlocked)
        )
        await db.commit()
        await db.refresh(streak)

    return newly_unlocked, granted_freezes


async def _grant_milestone_freezes(
    streak: ReadingStreak,
    count: int,
) -> int:
    if count <= 0:
        return 0

    current_freezes = int(getattr(streak, "freezes_available", 0) or 0)
    max_freezes = getattr(streak, "max_freezes", None)

    if max_freezes is not None:
        new_freezes = min(int(max_freezes), current_freezes + count)
    else:
        new_freezes = current_freezes + count

    granted = max(0, new_freezes - current_freezes)
    streak.freezes_available = new_freezes
    return granted


async def process_reading_session_completion(
    db: AsyncSession, user_id: str, active_date: date | None = None
) -> dict:
    today = active_date or get_kyiv_today()
    yesterday = today - timedelta(days=1)

    streak, _ = await streak_crud.get_or_create_streak(
        session=db, user_id=str(user_id), with_relations=False
    )

    today_progress = await calculate_today_progress(
        db, str(user_id), goal_type=streak.goal_type, target_day=today
    )

    goal_completed = today_progress >= streak.daily_goal_value
    unlocked_milestones: list[int] = []

    if goal_completed:
        if streak.last_active_date == today:
            pass
        elif streak.last_active_date == yesterday:
            streak.current_streak += 1
            streak.last_active_date = today
        else:
            yesterday_freeze = await freeze_crud.get_freeze_day_by_date(
                db, streak.user_id, yesterday
            )
            if yesterday_freeze and streak.current_streak > 0:
                streak.current_streak += 1
            else:
                streak.current_streak = 1
            streak.last_active_date = today

        if streak.current_streak > streak.best_streak:
            streak.best_streak = streak.current_streak

        await db.commit()
        await db.refresh(streak)
        unlocked_milestones, granted_freezes = await sync_streak_milestones(
            db=db, streak=streak
        )

        logger.info(
            f"Streak recalculated for user {user_id}: current={streak.current_streak}, "
            f"best={streak.best_streak}, unlocked={unlocked_milestones}"
        )
    else:
        logger.info(
            f"Daily goal not reached yet for user {user_id}: "
            f"progress={today_progress}/{streak.daily_goal_value} ({streak.goal_type})"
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
        user_id=str(user_id),
        with_relations=with_relations,
    )
    today_progress = await calculate_today_progress(
        db=db,
        user_id=str(user_id),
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

    frozen_count = 0
    reset_count = 0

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
