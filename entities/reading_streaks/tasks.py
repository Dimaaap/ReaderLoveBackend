import asyncio
import sys

from core.celery_app import celery_app
from core.models import db_helper
from . import service

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


async def _run_daily_streak_check() -> dict[str, int]:
    async with db_helper.session_factory() as session:
        return await service.run_daily_streak_check(db=session)


@celery_app.task(name="reading_streaks.daily_check_task")
def daily_reading_streak_check_task() -> dict[str, int]:
    return asyncio.run(_run_daily_streak_check())
