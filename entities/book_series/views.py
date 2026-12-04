import json

from fastapi import APIRouter, Depends, HTTPException, Query, status
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from core.models import db_helper
from core.redis_config import redis_client
from entities.book_series.schema import (
    BookSeriesCreate,
    BookSeriesDetailsSchema,
    BookSeriesSchema,
    BookSeriesShelfSchema,
    BookSeriesUpdatePartial,
)
from . import crud

router = APIRouter(tags=["Book Series"])

SERIES_CACHE_TTL = 600
SHELF_CACHE_TTL = 120


async def _invalidate_series_cache(series_id: int | None = None) -> None:
    try:
        async for key in redis_client.scan_iter("book_series:all*"):
            await redis_client.delete(key)
        async for key in redis_client.scan_iter("book_series:shelves*"):
            await redis_client.delete(key)
        if series_id is not None:
            await redis_client.delete(f"book_series:{series_id}")
            async for key in redis_client.scan_iter(f"book_series:{series_id}:shelf*"):
                await redis_client.delete(key)
    except Exception as e:
        logger.error(f"[Redis Cache Invalidate Error - book_series]: {e}")


@router.get("/", response_model=list[BookSeriesSchema])
async def get_all_series(
    search: str | None = Query(default=None),
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    normalized_search = search.strip().lower() if search else ""
    cache_key = (
        f"book_series:all:search:{normalized_search}"
        if normalized_search
        else "book_series:all"
    )

    try:
        cached = await redis_client.get(cache_key)
        if cached:
            logger.info(
                f"Get all book series (search={normalized_search}) from Redis cache"
            )
            return json.loads(cached)
    except Exception as e:
        logger.error(f"[Redis Cache Read Error - book_series:all]: {e}]")

    series_list = await crud.get_all_series(session=session, search=normalized_search)
    result = [BookSeriesSchema.model_validate(item) for item in series_list]

    try:
        await redis_client.set(
            name=cache_key,
            value=json.dumps(
                [s.model_dump(mode="json") for s in result], ensure_ascii=False
            ),
            ex=SERIES_CACHE_TTL,
        )
    except Exception as e:
        logger.error(f"[Redis Cache Write Error - book_series:all]: {e}")

    return result
