from fastapi import APIRouter

from .views import router as reading_streak_freeze_router

router = APIRouter()
router.include_router(reading_streak_freeze_router, prefix="/reading_streak_freeze")
