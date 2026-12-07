from fastapi import APIRouter

from .social_links import router as social_links_router
from .reviews import router as reviews_router
from .oferta import router as oferta_router
from .users import router as users_router
from .book_genres import router as book_genres_router
from .book_authors import router as book_authors_router
from .books import router as books_router
from .template_quotes import router as template_quotes_router
from .reading_sessions import router as reading_sessions_router
from .book_notes import router as book_notes_router
from .user_goals import router as user_goal_router
from .user_goals_progress import router as user_goals_progress_router
from .book_reviews import router as book_reviews_router
from .book_publishers import router as book_publishers_router
from .session_reactions import router as reading_sessions_reactions_router
from .challenges import router as challenges_router
from .book_selections import router as book_selections_router
from .stats import router as stats_router
from .admin import router as admin_router
from .changelog import router as changelog_router
from .book_collections import router as book_collections_router
from .reading_cycle import router as reading_cycle_router
from .countries import router as countries_router
from .reading_streak_milestones import router as reading_streak_milestone_router
from .streak_freeze_days import router as streak_freeze_days
from .reading_streaks import router as reading_streaks_router
from .book_series import router as book_series_router

router = APIRouter(prefix="/api/v1")
router.include_router(social_links_router)
router.include_router(reviews_router)
router.include_router(oferta_router)
router.include_router(users_router)
router.include_router(book_genres_router)
router.include_router(book_authors_router)
router.include_router(books_router)
router.include_router(template_quotes_router)
router.include_router(reading_sessions_router)
router.include_router(book_notes_router)
router.include_router(user_goal_router)
router.include_router(user_goals_progress_router)
router.include_router(book_reviews_router)
router.include_router(book_publishers_router)
router.include_router(reading_sessions_reactions_router)
router.include_router(challenges_router)
router.include_router(book_selections_router)
router.include_router(stats_router)
router.include_router(admin_router)
router.include_router(changelog_router)
router.include_router(book_collections_router)
router.include_router(reading_cycle_router)
router.include_router(countries_router)
router.include_router(reading_streak_milestone_router)
router.include_router(streak_freeze_days)
router.include_router(reading_streaks_router)
router.include_router(book_series_router)
