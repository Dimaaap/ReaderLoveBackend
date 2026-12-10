from loguru import logger
from sqlalchemy import asc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from core.models import Book, BookAuthors, BookSeries, User, UserBookAssociation
from core.models.user_book_association import BookReadStatus, TrackingType
from entities.book_series.schema import (
    BookInSeriesItemSchema,
    BookSeriesCreate,
    BookSeriesDetailsSchema,
    BookSeriesSchema,
    BookSeriesShelfSchema,
    BookSeriesUpdate,
    BookSeriesUpdatePartial,
)


def _calculate_book_progress_percent(
    book: Book, assoc: UserBookAssociation | None
) -> tuple[bool, bool, float, int, BookReadStatus | None]:
    if not assoc:
        return (False, False, 0.0, 0, None)

    status_val = assoc.status
    last_page = assoc.last_read_page or 0
    last_percent = assoc.last_read_percent or 0.0
    tracking_type = assoc.tracking_type or TrackingType.PAGES
    pages_count = book.pages_count or 0

    if tracking_type == TrackingType.PERCENT:
        percent = max(
            0.0,
            min(100.0, float(last_percent)),
        )
    else:
        percent = (
            max(0.0, min(100.0, round((last_page / pages_count) * 100, 1)))
            if pages_count > 0
            else 0.0
        )

    is_read = status_val == BookReadStatus.FINISHED or (
        0 < pages_count <= last_page and status_val != BookReadStatus.WANT_TO_READ
    )
    is_reading = (not is_read) and (
        status_val == BookReadStatus.READING or percent > 0.0
    )

    if is_read and percent < 100.0:
        percent = 100.0

    return is_read, is_reading, percent, last_page, status_val


async def get_all_series(
    session: AsyncSession, search: str | None = None
) -> list[BookSeriesSchema]:
    logger.info(f"Try to get all book series with search={search}")
    statement = select(BookSeries).order_by(asc(BookSeries.title), asc(BookSeries.id))

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        statement = statement.where(
            BookSeries.title.ilike(pattern) | BookSeries.slug.ilike(pattern)
        )

    result = await session.execute(statement)
    series_list = result.scalars()

    return [BookSeriesSchema.model_validate(s) for s in series_list]


async def get_series_by_id(
    session: AsyncSession, series_id: int
) -> BookSeriesDetailsSchema | None:
    logger.info(f"Try to get series with id={series_id}")

    statement = (
        select(BookSeries)
        .where(BookSeries.id == series_id)
        .options(
            selectinload(BookSeries.books)
            .selectinload(Book.authors)
            .selectinload(BookAuthors.country)
        )
    )

    result = await session.execute(statement)
    series_obj = result.scalar_one_or_none()

    if not series_obj:
        return None

    sorted_books = sorted(
        series_obj.books,
        key=lambda b: (b.series_order is None, b.series_order or 0, b.id),
    )

    items = [
        BookInSeriesItemSchema(
            id=b.id,
            title=b.title,
            slug=b.slug,
            image_link=b.image_link,
            pages_count=b.pages_count,
            series_order=b.series_order,
            authors=b.authors,
        )
        for b in sorted_books
    ]

    return BookSeriesDetailsSchema(
        id=series_obj.id,
        title=series_obj.title,
        slug=series_obj.slug,
        description=series_obj.description,
        total_books=series_obj.total_books,
        books=items,
    )


async def get_series_by_slug(session: AsyncSession, slug: str) -> BookSeries | None:
    statement = select(BookSeries).where(BookSeries.slug == slug)
    result = await session.execute(statement)
    return result.scalar_one_or_none()


async def create_series(
    session: AsyncSession, data: BookSeriesCreate
) -> BookSeriesSchema:
    logger.info(f"Try to create book series: { data.title }")
    series_obj = BookSeries(**data.model_dump())
    session.add(series_obj)
    await session.commit()
    await session.refresh(series_obj)
    return BookSeriesSchema.model_validate(series_obj)


async def update_series(
    session: AsyncSession,
    series_id: int,
    data: BookSeriesUpdate | BookSeriesUpdatePartial,
    partial: bool = False,
) -> BookSeriesSchema | None:
    logger.info(f"Try to update book series id={series_id}, partial={partial}")
    statement = select(BookSeries).where(BookSeries.id == series_id)
    result = await session.execute(statement)
    series_obj = result.scalar_one_or_none()

    if not series_obj:
        return None

    update_data = data.model_dump(exclude_unset=partial)
    for key, value in update_data.items():
        setattr(series_obj, key, value)

    await session.commit()
    await session.refresh(series_obj)
    return BookSeriesSchema.model_validate(series_obj)


async def delete_series(session: AsyncSession, series_id: int) -> bool:
    logger.info(f"Try to delete book series id={series_id}")
    statement = select(BookSeries).where(BookSeries.id == series_id)
    result = await session.execute(statement)
    series_obj = result.scalar_one_or_none()

    if not series_obj:
        return False

    await session.delete(series_obj)
    await session.commit()
    return True


async def _build_series_shelf(
    session: AsyncSession, series_obj: BookSeries, user_id: str | int | None
) -> BookSeriesShelfSchema:
    associations_by_book_id: dict[int, UserBookAssociation] = {}

    book_ids = [b.id for b in series_obj.books]

    if user_id and book_ids:
        assoc_statement = select(UserBookAssociation).where(
            UserBookAssociation.user_id == user_id,
            UserBookAssociation.book_id.in_(book_ids),
        )
        assoc_res = await session.execute(assoc_statement)

        for assoc in assoc_res.scalars().all():
            associations_by_book_id[assoc.book_id] = assoc

    sorted_books = sorted(
        series_obj.books,
        key=lambda b: (b.series_order is None, b.series_order or 0, b.id),
    )

    shelf_items: list[BookInSeriesItemSchema] = []
    read_count = 0

    for book in sorted_books:
        assoc = associations_by_book_id.get(book.id)
        is_read, is_reading, progress_percent, last_read_page, status_val = (
            _calculate_book_progress_percent(book, assoc)
        )

        if is_read:
            read_count += 1

        shelf_items.append(
            BookInSeriesItemSchema(
                id=book.id,
                title=book.title,
                slug=book.slug,
                image_link=book.image_link,
                pages_count=book.pages_count,
                series_order=book.series_order,
                authors=book.authors,
                status=status_val,
                last_read_page=last_read_page,
                progress_percent=progress_percent,
                is_read=is_read,
                is_reading=is_reading,
            )
        )

    total_books_count = series_obj.total_books or len(shelf_items)
    completion_percent = (
        round((read_count / total_books_count) * 100, 1)
        if total_books_count > 0
        else 0.0
    )

    return BookSeriesShelfSchema(
        id=series_obj.id,
        title=series_obj.title,
        slug=series_obj.slug,
        description=series_obj.description,
        total_books=series_obj.total_books,
        books=shelf_items,
        read_books_count=read_count,
        total_series_books_count=total_books_count,
        completion_percent=completion_percent,
    )


async def get_series_shelf_for_user(
    session: AsyncSession, series_id: int, username: str | None = None
) -> BookSeriesShelfSchema | None:
    logger.info(f"Try to build shelf for series_id={series_id}, username={username}")

    statement = (
        select(BookSeries)
        .where(BookSeries.id == series_id)
        .options(
            selectinload(BookSeries.books)
            .selectinload(Book.authors)
            .selectinload(BookAuthors.country)
        )
    )
    result = await session.execute(statement)
    series_obj = result.scalar_one_or_none()

    if not series_obj:
        return None

    user_id = None
    if username:
        user_statement = select(User.id).where(User.username == username)
        user_res = await session.execute(user_statement)
        user_id = user_res.scalar_one_or_none()

    return await _build_series_shelf(session, series_obj, user_id)


async def get_user_series_shelves(
    session: AsyncSession,
    username: str,
    only_started: bool = False,
    search: str | None = None,
    limit: int = 7,
    offset: int = 0,
) -> list[BookSeriesShelfSchema]:
    logger.info(
        f"Try to get series shelves for username={username}, only_started={only_started}, search={search},"
        f"limit {limit}, offset={offset}"
    )
    user_stmt = select(User.id).where(User.username == username)
    user_res = await session.execute(user_stmt)
    user_id = user_res.scalar_one_or_none()
    if not user_id:
        return []

    statement = (
        select(BookSeries)
        .options(
            selectinload(BookSeries.books)
            .selectinload(Book.authors)
            .selectinload(BookAuthors.country)
        )
        .order_by(asc(BookSeries.title), asc(BookSeries.id))
    )

    if only_started:
        statement = statement.where(
            BookSeries.books.any(
                Book.user_associations.any(UserBookAssociation.user_id == user_id)
            )
        )

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        statement = statement.where(
            BookSeries.title.ilike(pattern) | BookSeries.slug.ilike(pattern)
        )
    statement = statement.limit(limit).offset(offset)

    result = await session.execute(statement)
    series_list = result.scalars().unique().all()

    shelves: list[BookSeriesShelfSchema] = []
    for series_obj in series_list:
        shelf = await _build_series_shelf(session, series_obj, user_id)
        shelves.append(shelf)

    return shelves
