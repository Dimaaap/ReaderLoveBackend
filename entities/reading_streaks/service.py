from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.models.reading_sessions import ReadingSession
from core.models.reading_streak_state import ReadingStreak, StreakGoalType
from core.models.streak_freeze_days import StreakFreezeDay, StreakFreezeSource
from .schema import ReadingStreakDetailSchema

from entities.reading_streak_milestones import crud as milestone_crud
from . import crud

KYIV_TZ = ZoneInfo("Europe/Kyiv")


def get_kyiv_today() -> date:
    return datetime.now(KYIV_TZ).date()


def _get_missed_dates(
    last_active_date: date,
    reference_date: date,
    existing_frozen_dates: set[date],
) -> list[date]:
    missed_dates = []

    current_date = last_active_date + timedelta(days=1)

    while current_date < reference_date:
        if current_date not in existing_frozen_dates:
            missed_dates.append(current_date)

        current_date += timedelta(days=1)

    return missed_dates


def _day_bounds_utc(day: date) -> tuple[datetime, datetime]:
    start_local = datetime.combine(day, time.min, tzinfo=KYIV_TZ)
    end_local = start_local + timedelta(days=1)

    return (
        start_local.astimezone(ZoneInfo("UTC")),
        end_local.astimezone(ZoneInfo("UTC")),
    )


async def _session_pages(
    db: AsyncSession,
    user_id: str,
    day: date,
) -> int:
    start_utc, end_utc = _day_bounds_utc(day)

    result = await db.execute(
        select(ReadingSession).where(
            ReadingSession.user_id == user_id,
            ReadingSession.started_at >= start_utc,
            ReadingSession.started_at < end_utc,
        )
    )

    sessions = result.scalars().all()

    return sum(
        max(0, (session.end_page or 0) - (session.start_page or 0))
        for session in sessions
    )


async def _session_minutes(
    db: AsyncSession,
    user_id: str,
    day: date,
) -> int:
    start_utc, end_utc = _day_bounds_utc(day)

    result = await db.execute(
        select(ReadingSession).where(
            ReadingSession.user_id == user_id,
            ReadingSession.started_at >= start_utc,
            ReadingSession.started_at < end_utc,
        )
    )

    sessions = result.scalars().all()

    total_seconds = 0

    for session in sessions:
        if session.ended_at:
            duration = session.ended_at - session.started_at
            total_seconds += max(0, duration.total_seconds())

    return int(total_seconds // 60)


async def calculate_today_progress(
    db: AsyncSession,
    streak: ReadingStreak,
    today: date | None = None,
) -> int:
    today = today or get_kyiv_today()

    if streak.goal_type == StreakGoalType.PAGES:
        return await _session_pages(db, streak.user_id, today)

    if streak.goal_type == StreakGoalType.MINUTES:
        return await _session_minutes(db, streak.user_id, today)

    return 0


async def evaluate_streak_missed_days(
    db: AsyncSession,
    streak: ReadingStreak,
    reference_date: date | None = None,
) -> dict:
    reference_date = reference_date or get_kyiv_today()

    if not streak.last_active_date or streak.current_streak <= 0:
        return {
            "missed_days": 0,
            "missed_dates": [],
            "can_freeze_missed": False,
            "streak_reset": False,
            "requires_freeze_decision": False,
        }

    result = await db.execute(
        select(StreakFreezeDay.frozen_date).where(
            StreakFreezeDay.user_id == streak.user_id,
            StreakFreezeDay.streak_id == streak.id,
        )
    )

    existing_frozen_dates = set(result.scalars().all())

    missed_dates = _get_missed_dates(
        streak.last_active_date,
        reference_date,
        existing_frozen_dates,
    )

    missed_count = len(missed_dates)

    can_freeze = 0 < missed_count <= streak.freezes_available

    should_reset = missed_count > 0 and not can_freeze

    return {
        "missed_days": missed_count,
        "missed_dates": [day.isoformat() for day in missed_dates],
        "can_freeze_missed": can_freeze,
        "streak_reset": should_reset,
        "requires_freeze_decision": can_freeze,
    }


async def sync_streak_on_access(
    session: AsyncSession,
    streak: ReadingStreak,
    today: date | None = None,
):
    today = today or get_kyiv_today()

    if not streak.last_active_date or streak.current_streak <= 0:
        return streak, [], False, False

    result = await session.execute(
        select(StreakFreezeDay.frozen_date).where(
            StreakFreezeDay.user_id == streak.user_id,
            StreakFreezeDay.streak_id == streak.id,
        )
    )

    existing_frozen_dates = set(result.scalars().all())

    missed_dates = _get_missed_dates(
        streak.last_active_date,
        today,
        existing_frozen_dates,
    )

    if not missed_dates:
        return streak, [], False, False

    can_freeze = len(missed_dates) <= streak.freezes_available

    if can_freeze:
        return streak, missed_dates, True, False

    streak.current_streak = 0

    await session.commit()
    await session.refresh(streak)

    logger.info(
        "Reading streak reset: user_id={}, missed_days={}, freezes_available={}",
        streak.user_id,
        len(missed_dates),
        streak.freezes_available,
    )

    return streak, missed_dates, False, True


async def confirm_freeze_missed_days(
    db: AsyncSession,
    streak: ReadingStreak,
    reference_date: date | None = None,
):
    reference_date = reference_date or get_kyiv_today()

    try:
        result = await db.execute(
            select(ReadingStreak).where(ReadingStreak.id == streak.id).with_for_update()
        )

        streak = result.scalar_one_or_none()

        if not streak:
            raise ValueError("Reading streak not found")

        if not streak.last_active_date or streak.current_streak <= 0:
            raise ValueError("There is no active streak to recover")

        result = await db.execute(
            select(StreakFreezeDay.frozen_date).where(
                StreakFreezeDay.user_id == streak.user_id,
                StreakFreezeDay.streak_id == streak.id,
            )
        )

        existing_frozen_dates = set(result.scalars().all())

        missed_dates = _get_missed_dates(
            streak.last_active_date,
            reference_date,
            existing_frozen_dates,
        )

        if not missed_dates:
            raise ValueError("There are no missed days to freeze")

        if len(missed_dates) > streak.freezes_available:
            raise ValueError("Not enough freeze days available")

        freeze_records = [
            StreakFreezeDay(
                user_id=streak.user_id,
                streak_id=streak.id,
                frozen_date=missed_date,
                source=StreakFreezeSource.MANUAL,
            )
            for missed_date in missed_dates
        ]

        db.add_all(freeze_records)

        streak.freezes_available -= len(missed_dates)
        streak.last_active_date = missed_dates[-1]

        await db.commit()
        await db.refresh(streak)

        logger.info(
            "Missed days frozen: user_id={}, count={}, dates={}",
            streak.user_id,
            len(missed_dates),
            missed_dates,
        )

        return streak

    except IntegrityError:
        await db.rollback()
        raise ValueError("Some missed days have already been frozen")

    except Exception:
        await db.rollback()
        raise


async def _grant_milestone_freezes(
    streak: ReadingStreak,
    count: int,
) -> int:
    if count <= 0:
        return 0

    available_space = max(0, streak.max_freezes - streak.freezes_available)
    granted = min(count, available_space)

    streak.freezes_available += granted

    return granted


async def sync_streak_milestones(
    db: AsyncSession,
    streak: ReadingStreak,
):
    milestone_days = [7, 14, 30, 60, 100, 180, 365]

    unlocked_milestones = []
    granted_freezes = 0

    for days in milestone_days:
        if streak.best_streak < days:
            continue

        milestone_obj, created = await milestone_crud.get_or_create_milestone(
            session=db,
            user_id=streak.user_id,
            streak_id=streak.id,
            milestone_days=days,
        )

        if created:
            unlocked_milestones.append(milestone_obj)

    if unlocked_milestones:
        granted_freezes = await _grant_milestone_freezes(
            streak,
            len(unlocked_milestones),
        )

        await db.commit()
        await db.refresh(streak)

    return unlocked_milestones, granted_freezes


async def process_reading_session_completion(
    db: AsyncSession,
    user_id: int,
    active_date: date | None = None,
):
    today = active_date or get_kyiv_today()

    result = await db.execute(
        select(ReadingStreak).where(ReadingStreak.user_id == user_id)
    )

    streak = result.scalar_one_or_none()

    if not streak:
        logger.warning("Reading streak not found for user_id={}", user_id)
        return None

    progress = await calculate_today_progress(db, streak, today)

    if progress < streak.daily_goal_value:
        return streak

    if streak.last_active_date == today:
        return streak

    yesterday = today - timedelta(days=1)

    if streak.last_active_date == yesterday:
        streak.current_streak += 1

    else:
        result = await db.execute(
            select(StreakFreezeDay.id).where(
                StreakFreezeDay.user_id == user_id,
                StreakFreezeDay.streak_id == streak.id,
                StreakFreezeDay.frozen_date == yesterday,
            )
        )

        yesterday_frozen = result.scalar_one_or_none() is not None

        if yesterday_frozen and streak.current_streak > 0:
            streak.current_streak += 1
        else:
            streak.current_streak = 1

    streak.last_active_date = today

    streak.best_streak = max(
        streak.best_streak,
        streak.current_streak,
    )

    await db.commit()
    await db.refresh(streak)

    unlocked_milestones, granted_freezes = await sync_streak_milestones(
        db=db,
        streak=streak,
    )

    logger.info(
        "Reading streak updated: user_id={}, current={}, best={}, milestones={}, freezes_granted={}",
        user_id,
        streak.current_streak,
        streak.best_streak,
        len(unlocked_milestones),
        granted_freezes,
    )

    return streak


async def get_streak_detail(
    db: AsyncSession,
    user_id: str,
    with_relations: bool = True,
):
    query = select(ReadingStreak).where(ReadingStreak.user_id == user_id)

    if with_relations:
        query = query.options(
            selectinload(ReadingStreak.freezes),
            selectinload(ReadingStreak.milestones),
        )

    result = await db.execute(query)
    streak = result.scalar_one_or_none()

    if not streak:
        streak, _ = await crud.get_or_create_streak(
            session=db,
            user_id=user_id,
            with_relations=with_relations,
        )

        query = select(ReadingStreak).where(ReadingStreak.user_id == user_id)

        if with_relations:
            query = query.options(
                selectinload(ReadingStreak.freezes),
                selectinload(ReadingStreak.milestones),
            )

        result = await db.execute(query)
        streak = result.scalar_one()

    today = get_kyiv_today()

    streak, missed_dates, can_freeze, streak_reset = await sync_streak_on_access(
        session=db,
        streak=streak,
        today=today,
    )

    today_progress = await calculate_today_progress(
        db=db,
        streak=streak,
        today=today,
    )

    if with_relations:
        query = (
            select(ReadingStreak)
            .where(ReadingStreak.id == streak.id)
            .options(
                selectinload(ReadingStreak.freezes),
                selectinload(ReadingStreak.milestones),
            )
        )

        result = await db.execute(query)
        streak = result.scalar_one()

    detail = ReadingStreakDetailSchema.model_validate(streak)

    detail.today_progress = today_progress
    detail.is_goal_completed_today = today_progress >= streak.daily_goal_value
    detail.missed_days = len(missed_dates)
    detail.missed_dates = [missed_date.isoformat() for missed_date in missed_dates]
    detail.can_freeze_missed = can_freeze
    detail.streak_reset = streak_reset
    detail.requires_freeze_decision = (
        bool(missed_dates) and can_freeze and streak.current_streak > 0
    )

    return detail


async def run_daily_streak_check(
    db: AsyncSession,
    reference_date: date | None = None,
):
    reference_date = reference_date or get_kyiv_today()

    result = await db.execute(
        select(ReadingStreak).where(ReadingStreak.current_streak > 0)
    )

    streaks = result.scalars().all()

    checked = 0
    reset_count = 0
    pending_count = 0

    for streak in streaks:
        _, missed_dates, can_freeze, streak_reset = await sync_streak_on_access(
            session=db,
            streak=streak,
            today=reference_date,
        )

        checked += 1

        if streak_reset:
            reset_count += 1
        elif missed_dates and can_freeze:
            pending_count += 1

    logger.info(
        "Daily streak check completed: checked={}, reset={}, pending={}",
        checked,
        reset_count,
        pending_count,
    )

    return {
        "checked": checked,
        "reset": reset_count,
        "pending": pending_count,
    }
