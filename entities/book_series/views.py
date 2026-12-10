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


@router.get("/shelves/{username}", response_model=list[BookSeriesShelfSchema])
async def get_user_series_shelves(
    username: str,
    only_started: bool = Query(default=True),
    search: str | None = Query(default=None),
    limit: int = Query(default=7, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    normalized_search = search.strip().lower() if search else ""
    cache_key = (
        f"book_series:shelves:{username}:only_started:{only_started}:"
        f"search:{normalized_search}:limit:{limit}:offset:{offset}"
    )

    try:
        cached = await redis_client.get(cache_key)
        if cached:
            logger.info(
                f"Get series shelves for user {username} (only_started={only_started},"
                f"search={normalized_search}, limit={limit}, offset={offset}) from Redis cache"
            )
            return json.loads(cached)
    except Exception as e:
        logger.error(f"[Redis Cache Read Error - book_series:shelves]: {e}")

    shelves = await crud.get_user_series_shelves(
        session=session,
        username=username,
        only_started=only_started,
        search=normalized_search or None,
        limit=limit,
        offset=offset,
    )

    try:
        await redis_client.set(
            name=cache_key,
            value=json.dumps(
                [item.model_dump(mode="json") for item in shelves], ensure_ascii=False
            ),
            ex=SHELF_CACHE_TTL,
        )
    except Exception as e:
        logger.error(f"[Redis Cache Write Error -book_series:shelves]: {e}")

    return shelves


@router.get("/{series_id}/shelf", response_model=BookSeriesShelfSchema)
async def get_series_shelf(
    series_id: int,
    username: str | None = Query(default=None),
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    cache_key = f"book_series:{series_id}:shelf:user:{username or 'anon'}"

    try:
        cached = await redis_client.get(cache_key)
        if cached:
            logger.info(
                f"Get shelf for series {series_id} (user={username}) from Redis cache"
            )
            return json.loads(cached)
    except Exception as e:
        logger.error(f"[Redis Cache Read Error - book_series:shelf]: {e}]")

    shelf = await crud.get_series_shelf_for_user(
        session,
        series_id,
        username,
    )

    if not shelf:
        logger.error(f"Book series with id {series_id} was not found")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Book series not found"
        )

    try:
        await redis_client.set(
            name=cache_key, value=shelf.model_dump_json(), ex=SHELF_CACHE_TTL
        )
    except Exception as e:
        logger.error(f"[Redis Cache Write Error - book_series:shelf]: {e}]")

    return shelf


@router.get("/{series_id}", response_model=BookSeriesDetailsSchema)
async def get_series_by_id(
    series_id: int, session: AsyncSession = Depends(db_helper.scoped_session_dependency)
):
    cache_key = f"book_series:{series_id}"

    try:
        cached = await redis_client.get(cache_key)

        if cached:
            logger.info(f"Get book series {series_id} from Redis cache")
            return json.loads(cached)
    except Exception as e:
        logger.error(f"Redis Cache Read Error - book_series:id]: {e}")

    series_obj = await crud.get_series_by_id(session, series_id)
    if not series_obj:
        logger.error(f"Book series with id {series_id} was not found")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Book series not found"
        )

    try:
        await redis_client.set(
            name=cache_key, value=series_obj.model_dump_json(), ex=SHELF_CACHE_TTL
        )
    except Exception as e:
        logger.error(f"[Redis Cache Write Error - book_series:id]: {e}")

    return series_obj


@router.post("/", response_model=BookSeriesSchema, status_code=status.HTTP_201_CREATED)
async def create_series(
    data: BookSeriesCreate,
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    existing = await crud.get_series_by_slug(session, data.slug)

    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Book series with slug '{data.slug}' already exists",
        )

    created = await crud.create_series(session, data)
    logger.info(f"Created book series id={created.id}, slug={created.slug}")
    await _invalidate_series_cache(created.id)
    return created


@router.patch("/{series_id}", response_model=BookSeriesSchema)
async def update_series(
    series_id: int,
    data: BookSeriesUpdatePartial,
    session: AsyncSession = Depends(db_helper.scoped_session_dependency),
):
    if data.slug is not None:
        existing = await crud.get_series_by_slug(session, data.slug)
        if existing and existing.id != series_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Book series with slug '{data.slug}' already exists",
            )

    updated = await crud.update_series(session, series_id, data, partial=True)

    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Book series not found"
        )

    await _invalidate_series_cache(series_id)
    return updated


@router.delete("/{series_id}", status_code=status.HTTP_200_OK)
async def delete_series(
    series_id: int, session: AsyncSession = Depends(db_helper.scoped_session_dependency)
):
    deleted = await crud.delete_series(session, series_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Book series not found"
        )
    await _invalidate_series_cache(series_id)
    return {"ok": True}
