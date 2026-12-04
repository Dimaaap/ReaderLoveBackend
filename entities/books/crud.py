import asyncio
from fastapi import status, HTTPException
from datetime import datetime, timezone, timedelta

from loguru import logger
from sqlalchemy import select, func, case, desc, cast, Date, or_, and_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from core.models import (
    Book,
    BookGenres,
    BookAuthors,
    db_helper,
    UserBookAssociation,
    User,
    ReadingSession,
    BookReview,
    BookPublisher,
    BookSeries,
)
from core.models.user_book_association import BookReadStatus, TrackingType
from entities.books.utils import calculate_streak
from .data import books
from entities.books.schema import (
    BookSchema,
    BookCreate,
    BookUpdate,
    BookUpdatePartial,
    UserBookSchema,
    BookDetailSchema,
    BookSchemaWithSessions,
    MiniReadingSessionSchema,
    UserBookStatusUpdate,
    ActiveReadingSessionSchema,
)

from entities.reading_sessions.crud import get_user_book_reading_cycles


async def search_crud(statement, search):
    search = search.strip()

    author_full_name = func.concat(BookAuthors.first_name, " ", BookAuthors.last_name)
    statement = statement.where(
        or_(
            Book.title.ilike(f"%{search}%"),
            Book.isbn.ilike(f"%{search}%"),
            Book.series.has(BookSeries.title.ilike(f"%{search}%")),
            Book.authors.any(
                or_(
                    BookAuthors.first_name.ilike(f"%{search}%"),
                    BookAuthors.last_name.ilike(f"%{search}%"),
                    author_full_name.ilike(f"%{search}%"),
                )
            ),
        )
    )

    return statement


async def get_all_books(
    session: AsyncSession, limit: int | None = None, search: str | None = None
) -> list[BookSchema]:

    logger.info(f"Try to get all books with params: search={search}, limit={limit}")
    statement = (
        select(Book)
        .options(
            selectinload(Book.authors).selectinload(BookAuthors.country),
            selectinload(Book.genres),
            selectinload(Book.series),
        )
        .order_by(Book.id)
    )

    if search:
        statement = await search_crud(statement, search)

    if limit is not None:
        statement = statement.limit(limit)

    result = await session.execute(statement)

    books = result.scalars().unique().all()
    return [BookSchema.model_validate(book) for book in books]


async def get_book_by_id_without_username(
    session: AsyncSession, book_id: int
) -> BookSchema | None:
    logger.info(f"Try to get book with id {book_id}")
    statement = (
        select(Book)
        .where(Book.id == book_id)
        .options(
            selectinload(Book.authors).selectinload(BookAuthors.country),
            selectinload(Book.genres),
            selectinload(Book.publisher),
        )
    )

    result = await session.execute(statement)
    book = result.scalar_one_or_none()

    if not book:
        logger.error(f"Failed to get book with id {book_id} book was not found in db")
        return None

    return BookSchema.model_validate(book)


async def get_book_by_id(
    session: AsyncSession, book_id: int, username: str
) -> BookSchemaWithSessions | None:
    logger.info(f"Try to get book with id {book_id}")
    statement = (
        select(Book)
        .where(Book.id == book_id)
        .options(
            selectinload(Book.authors).selectinload(BookAuthors.country),
            selectinload(Book.genres),
            selectinload(Book.publisher),
            selectinload(Book.reviews),
            selectinload(Book.series),
        )
    )

    result = await session.execute(statement)
    book = result.scalar_one_or_none()

    if not book:
        logger.error(f"Failed to get book with id {book_id} book was not found in db")
        return None

    reviews = getattr(book, "reviews", [])
    reviews_count = len(reviews)
    avg_rating = (
        sum(r.rating for r in reviews) / reviews_count if reviews_count > 0 else 0.0
    )

    book_detail = BookDetailSchema.model_validate(book)
    book_detail.rating = round(avg_rating, 1)
    book_detail.reviews_count = reviews_count

    if username:
        user_stmt = (
            select(
                User.id,
                UserBookAssociation.last_read_page,
                UserBookAssociation.last_read_percent,
                UserBookAssociation.tracking_type,
                UserBookAssociation.status,
            )
            .outerjoin(
                UserBookAssociation,
                (UserBookAssociation.user_id == User.id)
                & (UserBookAssociation.book_id == book.id),
            )
            .where(User.username == username)
        )
        user_result = await session.execute(user_stmt)
        user_row = user_result.first()

        if user_row and user_row.id:
            user_id, last_read_page, last_read_percent, tracking_type, status_val = (
                user_row
            )

            book_detail.read_pages = last_read_page or 0
            book_detail.last_read_percent = last_read_percent or 0.0
            book_detail.tracking_type = tracking_type or TrackingType.PAGES
            book_detail.status = (
                status_val.value if hasattr(status_val, "value") else status_val
            )

            stats_statement = select(
                func.count(ReadingSession.id).label("sessions_count"),
                func.max(
                    case(
                        (ReadingSession.ended_at.is_(None), ReadingSession.id),
                        else_=None,
                    )
                ).label("active_session_id"),
            ).where(
                ReadingSession.book_id == book.id, ReadingSession.user_id == user_id
            )

            stats_result = await session.execute(stats_statement)
            stats = stats_result.one()

            book_detail.reading_sessions_count = stats.sessions_count
            book_detail.active_session_id = stats.active_session_id
            logger.info(
                f"Calculated reading sessions count ({stats.sessions_count}) "
                f"and active session_id ({stats.active_session_id}) for book"
            )

    return BookSchemaWithSessions.model_validate(book_detail)


async def get_book_by_slug(session: AsyncSession, book_slug: str) -> Book | None:
    logger.info(f"Try to get book with slug {book_slug}")

    statement = (
        select(Book)
        .where(Book.slug == book_slug)
        .options(
            selectinload(Book.authors).selectinload(BookAuthors.country),
            selectinload(Book.genres),
        )
    )

    result = await session.execute(statement)
    return result.scalar_one_or_none()


async def get_book_by_slug_for_user_with_status(
    session: AsyncSession, book_slug: str, username: str
) -> Book | None:
    logger.info(f"Try to get book {book_slug} for user {username}")

    book_statement = (
        select(Book)
        .where(Book.slug == book_slug)
        .options(
            selectinload(Book.authors).selectinload(BookAuthors.country),
            selectinload(Book.genres),
            selectinload(Book.reviews).selectinload(BookReview.user),
        )
    )

    result_book = await session.execute(book_statement)
    book = result_book.scalar_one_or_none()

    if not book:
        logger.error(f"Failed to get book {book_slug} Book not found")
        return None

    user_statement = select(User.id).where(User.username == username)
    result_user = await session.execute(user_statement)
    user_id = result_user.scalar_one_or_none()
    user_status = None
    last_read_page = 0
    last_read_percent = 0.0
    tracking_type = TrackingType.PAGES
    sessions_count = 0
    active_session_id = None

    if user_id:
        associated_statement = select(
            UserBookAssociation.status,
            UserBookAssociation.last_read_page,
            UserBookAssociation.last_read_percent,
            UserBookAssociation.tracking_type,
        ).where(
            UserBookAssociation.book_id == book.id,
            UserBookAssociation.user_id == user_id,
        )

        associated_res = await session.execute(associated_statement)
        associated_row = associated_res.first()

        if associated_row:
            user_status, last_read_page, last_read_percent, tracking_type = (
                associated_row
            )

        stats_statement = select(
            func.count(ReadingSession.id).label("sessions_count"),
            func.max(
                case((ReadingSession.ended_at.is_(None), ReadingSession.id), else_=None)
            ).label("active_session_id"),
        ).where(ReadingSession.book_id == book.id, ReadingSession.user_id == user_id)

        stats_result = await session.execute(stats_statement)
        stats = stats_result.one()
        sessions_count = stats.sessions_count
        active_session_id = stats.active_session_id

    book_detail = BookDetailSchema.model_validate(book)

    book_detail.reading_sessions_count = sessions_count
    book_detail.active_session_id = active_session_id
    book_detail.read_pages = last_read_page or 0
    book_detail.last_read_percent = last_read_percent or 0.0
    book_detail.tracking_type = tracking_type or TrackingType.PAGES
    book_detail.status = user_status

    return book_detail.model_dump(by_alias=False)


async def delete_user_book_status(
    session: AsyncSession, username: str, book_slug: str
) -> bool:
    logger.info(
        f"Try to delete reading book status in book {book_slug} for user {username}"
    )
    statement = (
        select(UserBookAssociation)
        .join(User, UserBookAssociation.user_id == User.id)
        .join(Book, UserBookAssociation.book_id == Book.id)
        .where(User.username == username, Book.slug == book_slug)
    )

    result = await session.execute(statement)
    assoc = result.scalar_one_or_none()
    logger.info(assoc)

    if assoc:
        await session.delete(assoc)
        await session.commit()
        return True

    return False


async def get_book_by_slug_for_user_with_sessions_stats(
    session: AsyncSession,
    book_slug: str,
    username: str,
    limit: int = 5,
) -> BookSchemaWithSessions | None:

    logger.info(
        f"Try to get book {book_slug} with reading sessions "
        f"for user {username} with limit={limit}"
    )

    book_statement = (
        select(Book)
        .where(Book.slug == book_slug)
        .options(
            selectinload(Book.authors).selectinload(BookAuthors.country),
            selectinload(Book.genres),
            selectinload(Book.reviews),
            selectinload(Book.series),
        )
    )

    book_result = await session.execute(book_statement)
    book = book_result.scalar_one_or_none()

    if not book:
        logger.error(f"Book {book_slug} was not found")
        return None

    user_stmt = (
        select(
            User.id,
            UserBookAssociation.last_read_page,
            UserBookAssociation.last_read_percent,
            UserBookAssociation.tracking_type,
        )
        .outerjoin(
            UserBookAssociation,
            (UserBookAssociation.user_id == User.id)
            & (UserBookAssociation.book_id == book.id),
        )
        .where(User.username == username)
    )

    user_result = await session.execute(user_stmt)
    user_row = user_result.first()

    if not user_row or user_row.id is None:

        book_data = BookSchema.model_validate(book).model_dump()

        book_data.update(
            {
                "reading_cycle_history": None,
                "reading_sessions_count": 0,
                "read_pages": 0,
                "last_read_percent": 0.0,
                "tracking_type": TrackingType.PAGES,
                "weekly_read_pages": 0,
                "active_session_id": None,
                "active_session": None,
                "recent_sessions": [],
                "current_streak": 0,
            }
        )

        return BookSchemaWithSessions.model_validate(book_data)

    user_id, assoc_last_read_page, assoc_last_read_percent, tracking_type = user_row

    reading_cycle_history = await get_user_book_reading_cycles(
        session=session,
        username=username,
        book_id=book.id,
    )

    latest_session_stmt = (
        select(ReadingSession.end_page)
        .where(
            ReadingSession.book_id == book.id,
            ReadingSession.user_id == user_id,
        )
        .order_by(desc(ReadingSession.started_at))
        .limit(1)
    )

    latest_session_result = await session.execute(latest_session_stmt)
    latest_end_page = latest_session_result.scalar_one_or_none()

    read_pages = (
        latest_end_page if latest_end_page is not None else (assoc_last_read_page or 0)
    )

    last_read_percent = assoc_last_read_percent or 0.0

    active_session_statement = (
        select(ReadingSession)
        .where(
            ReadingSession.book_id == book.id,
            ReadingSession.user_id == user_id,
            ReadingSession.ended_at.is_(None),
        )
        .order_by(desc(ReadingSession.started_at))
        .limit(1)
    )

    active_session_result = await session.execute(active_session_statement)
    active_session = active_session_result.scalar_one_or_none()

    active_reading_session_data = None

    if active_session:
        active_reading_session_data = ActiveReadingSessionSchema(
            id=active_session.id,
            started_at=active_session.started_at,
            net_duration_seconds=active_session.net_duration_seconds,
            is_paused=active_session.is_paused,
        )

    seven_days_ago = datetime.now(timezone.utc) - timedelta(days=7)

    stats_statement = select(
        func.count(ReadingSession.id).label("sessions_count"),
        func.coalesce(
            func.sum(
                case(
                    (
                        (ReadingSession.started_at >= seven_days_ago)
                        & (ReadingSession.end_page >= ReadingSession.start_page),
                        ReadingSession.end_page - ReadingSession.start_page,
                    ),
                    else_=0,
                )
            ),
            0,
        ).label("weekly_pages"),
    ).where(
        ReadingSession.book_id == book.id,
        ReadingSession.user_id == user_id,
    )

    stats_result = await session.execute(stats_statement)
    stats = stats_result.one()

    recent_session_statement = (
        select(ReadingSession)
        .where(
            ReadingSession.book_id == book.id,
            ReadingSession.user_id == user_id,
        )
        .order_by(desc(ReadingSession.started_at))
        .limit(limit)
    )

    recent_sessions_result = await session.execute(recent_session_statement)
    db_recent_sessions = recent_sessions_result.scalars().all()

    recent_sessions = [
        MiniReadingSessionSchema.model_validate(s) for s in db_recent_sessions
    ]

    dates_statement = (
        select(cast(ReadingSession.started_at, Date))
        .where(
            ReadingSession.book_id == book.id,
            ReadingSession.user_id == user_id,
        )
        .distinct()
        .order_by(desc(cast(ReadingSession.started_at, Date)))
    )

    dates_result = await session.execute(dates_statement)
    reading_dates = dates_result.scalars().all()

    current_streak = calculate_streak(reading_dates)

    book_base_data = BookSchema.model_validate(book).model_dump()

    book_base_data.update(
        {
            "reading_sessions_count": stats.sessions_count,
            "read_pages": read_pages,
            "last_read_percent": last_read_percent,
            "tracking_type": tracking_type or TrackingType.PAGES,
            "weekly_read_pages": stats.weekly_pages,
            "active_session_id": active_session.id if active_session else None,
            "active_session": active_reading_session_data,
            "recent_sessions": recent_sessions,
            "current_streak": current_streak,
            "reading_cycle_history": reading_cycle_history,
        }
    )

    return BookSchemaWithSessions.model_validate(book_base_data)


async def set_user_book_status(
    session: AsyncSession, username: str, book_slug: str, data: UserBookStatusUpdate
) -> UserBookAssociation:
    logger.info(
        f"Try to set book status in book {book_slug} for user {username} with data {data}"
    )
    user_statement = select(User.id).where(User.username == username)
    user_res = await session.execute(user_statement)
    user_id = user_res.scalar_one_or_none()

    if not user_id:
        logger.error(
            f"Failed to set book status in book {book_slug} for user {username} user was not found"
        )
        raise ValueError("User not found")

    book_statement = select(Book.id).where(Book.slug == book_slug)
    book_res = await session.execute(book_statement)
    book_id = book_res.scalar_one_or_none()

    if not book_id:
        logger.error(
            f"Failed to set book status in book {book_slug} for user {username} book was not found"
        )
        raise ValueError("Book not found")

    assoc_statement = select(UserBookAssociation).where(
        UserBookAssociation.user_id == user_id, UserBookAssociation.book_id == book_id
    )

    assoc_res = await session.execute(assoc_statement)
    assoc = assoc_res.scalar_one_or_none()

    if assoc:
        assoc.status = data.status
        if data.tracking_type is not None:
            assoc.tracking_type = data.tracking_type
        if data.last_read_page is not None:
            assoc.last_read_page = data.last_read_page
        if data.last_read_percent is not None:
            assoc.last_read_percent = data.last_read_percent
    else:
        assoc = UserBookAssociation(
            user_id=user_id,
            book_id=book_id,
            status=data.status,
            tracking_type=data.tracking_type or TrackingType.PAGES,
            custom_image_link=data.custom_image_link,
            cover_color=data.cover_color,
            last_read_page=data.last_read_page or 0,
            last_read_percent=data.last_read_percent or 0.0,
        )
        session.add(assoc)

    latest_session_statement = (
        select(ReadingSession.end_page)
        .where(ReadingSession.book_id == book_id, ReadingSession.user_id == user_id)
        .order_by(desc(ReadingSession.started_at))
        .limit(1)
    )
    latest_session_res = await session.execute(latest_session_statement)
    latest_end_page = latest_session_res.scalar_one_or_none()

    if data.last_read_page is not None and assoc.tracking_type == TrackingType.PAGES:
        logger.info(
            f"Added last_read_page for book {book_slug}: last read page is {data.last_read_page}"
        )
        assoc.last_read_page = data.last_read_page
    elif latest_end_page is not None and assoc.tracking_type == TrackingType.PAGES:
        logger.info(
            f"Added last_read_page for book {book_slug}: last read page is {latest_end_page}"
        )
        assoc.last_read_page = latest_end_page

    if (
        data.last_read_percent is not None
        and assoc.tracking_type == TrackingType.PERCENT
    ):
        logger.info(
            f"Added last_read_percent for book {book_slug}: last read percent is {data.last_read_percent}"
        )
        assoc.last_read_percent = data.last_read_percent

    await session.commit()
    await session.refresh(assoc)
    return assoc


async def update_user_book_cover_and_color(
    session: AsyncSession,
    username: str,
    book_slug: str,
    custom_image_link: str | None = None,
    cover_color: str | None = None,
) -> UserBookAssociation:
    logger.info(f"Try to update cover/color for book {book_slug} and user {username}")

    user_stmt = select(User.id).where(User.username == username)
    user_res = await session.execute(user_stmt)
    user_id = user_res.scalar_one_or_none()
    if not user_id:
        raise ValueError("User not found")

    book_stmt = select(Book.id).where(Book.slug == book_slug)
    book_res = await session.execute(book_stmt)
    book_id = book_res.scalar_one_or_none()
    if not book_id:
        raise ValueError("Book not found")

    assoc_statement = select(UserBookAssociation).where(
        UserBookAssociation.user_id == user_id, UserBookAssociation.book_id == book_id
    )
    assoc_res = await session.execute(assoc_statement)
    assoc = assoc_res.scalar_one_or_none()

    if assoc:
        assoc.custom_image_link = custom_image_link
        if cover_color is not None:
            assoc.cover_color = cover_color
    else:
        assoc = UserBookAssociation(
            user_id=user_id,
            book_id=book_id,
            custom_image_link=custom_image_link,
            cover_color=cover_color,
            status=BookReadStatus.WANT_TO_READ,
            tracking_type=TrackingType.PAGES,
            last_read_page=0,
            last_read_percent=0.0,
        )
        session.add(assoc)

    await session.commit()
    await session.refresh(assoc)
    return assoc


async def get_user_library_for_export(
    session: AsyncSession,
    username: str,
    status_filter: str = "all",
    include_notes: bool = True,
) -> list[dict]:
    statement = (
        select(
            Book,
            UserBookAssociation.status,
            UserBookAssociation.last_read_page,
            UserBookAssociation.last_read_percent,
            UserBookAssociation.tracking_type,
        )
        .join(UserBookAssociation, Book.id == UserBookAssociation.book_id)
        .join(User, UserBookAssociation.user_id == User.id)
        .where(User.username == username)
        .options(
            selectinload(Book.authors).selectinload(BookAuthors.country),
            selectinload(Book.genres),
        )
    )

    status_map = {
        "want_to_read": BookReadStatus.WANT_TO_READ,
        "reading": BookReadStatus.READING,
        "finished": BookReadStatus.FINISHED,
        "paused": BookReadStatus.PAUSED,
        "abandoned": BookReadStatus.ABANDONED,
    }

    if status_filter in status_map:
        statement = statement.where(
            UserBookAssociation.status == status_map[status_filter]
        )

    if include_notes:
        statement = statement.options(selectinload(Book.notes))

    result = await session.execute(statement)
    rows = result.all()

    export_data = []

    for book, status_val, last_read_page, last_read_percent, tracking_type in rows:
        item = {
            "title": book.title,
            "authors": ", ".join(
                [
                    (
                        f"{a.first_name} {a.last_name}"
                        if hasattr(a, "first_name") and a.first_name
                        else a.last_name
                    )
                    for a in book.authors
                ]
            ),
            "genres": ", ".join([g.title for g in book.genres]),
            "pages": getattr(book, "pages_count", getattr(book, "pages", None)),
            "tracking_type": tracking_type,
            "last_read_page": last_read_page or 0,
            "last_read_percent": last_read_percent or 0.0,
            "status": (
                status_val.value if hasattr(status_val, "value") else str(status_val)
            ),
        }

        if include_notes:
            notes_list = getattr(book, "notes", [])
            item["notes"] = [n.note_text for n in notes_list] if notes_list else []

        export_data.append(item)

    return export_data


async def get_book_by_slug_for_user(
    session: AsyncSession, book_slug: str, username: str
) -> BookDetailSchema | None:
    logger.info(f"Try to get book {book_slug} for user {username}")

    book_statement = (
        select(Book)
        .where(Book.slug == book_slug)
        .options(
            selectinload(Book.authors).selectinload(BookAuthors.country),
            selectinload(Book.genres),
            selectinload(Book.publisher),
            selectinload(Book.reviews).options(selectinload(BookReview.user)),
            selectinload(Book.series),
        )
    )

    book_result = await session.execute(book_statement)
    book = book_result.scalar_one_or_none()

    if not book:
        logger.error(
            f"Failed to get book {book_slug} for user {username} book was not found"
        )
        return None

    user_assoc_stmt = (
        select(
            User.id,
            UserBookAssociation.last_read_page,
            UserBookAssociation.last_read_percent,
            UserBookAssociation.tracking_type,
            UserBookAssociation.status,
            UserBookAssociation.custom_image_link,
            UserBookAssociation.cover_color,
        )
        .outerjoin(
            UserBookAssociation,
            (UserBookAssociation.user_id == User.id)
            & (UserBookAssociation.book_id == book.id),
        )
        .where(User.username == username)
    )

    result = await session.execute(user_assoc_stmt)
    user_row = result.first()

    user_id = None
    custom_image_link = None
    cover_color = None
    sessions_count = 0
    active_session_id = None
    active_session_data = None
    reading_cycle_history = None

    last_read_page = 0
    last_read_percent = 0.0
    tracking_type = TrackingType.PAGES
    read_status = None

    if user_row and user_row.id:
        user_id = user_row.id
        last_read_page = user_row.last_read_page
        last_read_percent = user_row.last_read_percent
        tracking_type = user_row.tracking_type
        read_status = user_row.status
        custom_image_link = user_row.custom_image_link
        cover_color = user_row.cover_color

        sessions_statement = (
            select(ReadingSession)
            .where(
                ReadingSession.book_id == book.id,
                ReadingSession.user_id == user_id,
            )
            .order_by(desc(ReadingSession.started_at))
        )

        sessions_result = await session.execute(sessions_statement)
        sessions = sessions_result.scalars().all()

        sessions_count = len(sessions)

        active_session = next(
            (session for session in sessions if session.ended_at is None),
            None,
        )

        if active_session:
            active_session_id = active_session.id

            active_session_data = ActiveReadingSessionSchema(
                id=active_session.id,
                started_at=active_session.started_at,
                paused_at=active_session.paused_at,
                net_duration_seconds=active_session.net_duration_seconds,
                is_paused=active_session.is_paused,
            )

        reading_cycle_history = await get_user_book_reading_cycles(
            session=session, username=username, book_id=book.id
        )

    book_detail = BookDetailSchema.model_validate(book)

    book_detail.reviews_count = len(book.reviews)

    if book.reviews:
        book_detail.rating = round(
            sum(review.rating for review in book.reviews) / len(book.reviews), 1
        )
    else:
        book_detail.rating = 0

    user_review = (
        max(
            (review for review in book.reviews if review.user_id == user_id),
            key=lambda review: review.created_at,
            default=None,
        )
        if user_id
        else None
    )
    book_detail.user_rating = user_review.rating if user_review else None

    book_detail.reading_sessions_count = sessions_count
    book_detail.read_pages = last_read_page or 0
    book_detail.last_read_percent = last_read_percent or 0.0
    book_detail.tracking_type = tracking_type or TrackingType.PAGES
    book_detail.active_session = active_session_data
    book_detail.active_session_id = active_session_id
    book_detail.status = read_status
    book_detail.custom_image_link = custom_image_link
    book_detail.cover_color = cover_color
    book_detail.reading_cycle_history = reading_cycle_history

    return book_detail


async def get_current_main_reading_book(
    session: AsyncSession, username: str, limit: int = 5
) -> BookSchemaWithSessions | None:
    logger.info(f"Try to get current book for user {username}")
    user_statement = select(User.id).where(User.username == username)
    user_result = await session.execute(user_statement)
    user_id = user_result.scalar_one_or_none()

    if not user_id:
        logger.error(
            f"Failed to get current book for user {username} user was not found"
        )
        return None

    active_session_statement = (
        select(Book.slug)
        .join(ReadingSession, Book.id == ReadingSession.book_id)
        .where(ReadingSession.user_id == user_id, ReadingSession.ended_at.is_(None))
        .limit(1)
    )
    result = await session.execute(active_session_statement)
    book_slug = result.scalar_one_or_none()

    if not book_slug:
        logger.info(f"Not found book with reading sessions")
        last_read_statement = (
            select(Book.slug)
            .join(ReadingSession, Book.id == ReadingSession.book_id)
            .join(UserBookAssociation, Book.id == UserBookAssociation.book_id)
            .where(
                ReadingSession.user_id == user_id,
                UserBookAssociation.user_id == user_id,
                UserBookAssociation.status == BookReadStatus.READING,
            )
            .order_by(desc(ReadingSession.started_at))
            .limit(1)
        )
        result = await session.execute(last_read_statement)
        book_slug = result.scalar_one_or_none()

    if not book_slug:
        fallback_statement = (
            select(Book.slug)
            .join(UserBookAssociation, Book.id == UserBookAssociation.book_id)
            .where(
                UserBookAssociation.user_id == user_id,
                UserBookAssociation.status == BookReadStatus.READING,
            )
            .order_by(desc(UserBookAssociation.updated_at))
            .limit(1)
        )
        result = await session.execute(fallback_statement)
        book_slug = result.scalar_one_or_none()

    if book_slug:
        return await get_book_by_slug_for_user_with_sessions_stats(
            session, book_slug, username, limit
        )

    return None


async def get_similar_books(
    session: AsyncSession, book_id: int, limit: int = 6
) -> list[Book]:
    statement = (
        select(Book)
        .where(Book.id == book_id)
        .options(
            selectinload(Book.genres),
            selectinload(Book.authors).selectinload(BookAuthors.country),
        )
    )

    result = await session.execute(statement)
    current_book = result.scalar_one_or_none()

    if not current_book:
        return []

    genre_ids = [genre.id for genre in current_book.genres]
    author_ids = [author.id for author in current_book.authors]

    if not genre_ids and not author_ids:
        fallback_statement = (
            select(Book)
            .where(Book.id != book_id)
            .options(
                selectinload(Book.authors).selectinload(BookAuthors.country),
                selectinload(Book.genres),
                selectinload(Book.reviews),
            )
            .limit(limit)
        )
        result = await session.execute(fallback_statement)
        books = list(result.scalars().all())
    else:
        genre_match_score = func.count(BookGenres.id).label("genre_score")
        similar_books_statement = (
            select(Book)
            .join(Book.genres)
            .where(Book.id != book_id, BookGenres.id.in_(genre_ids))
            .group_by(Book.id)
            .order_by(desc(genre_match_score), desc(Book.rating))
            .options(
                selectinload(Book.authors).selectinload(BookAuthors.country),
                selectinload(Book.genres),
                selectinload(Book.reviews),
            )
            .limit(limit)
        )
        result = await session.execute(similar_books_statement)
        books = list(result.scalars().all())

    for book in books:
        book.reviews_count = len(book.reviews)
        if book.reviews:
            book.rating = round(
                sum(review.rating for review in book.reviews) / len(book.reviews), 1
            )
        else:
            book.rating = 0.0
    return books


async def create_book(session: AsyncSession, data: BookCreate) -> Book:
    book_data = data.model_dump(exclude={"authors", "genres", "publisher"})
    logger.info(f"Try to create book with data {book_data}")
    book = Book(**book_data)

    if data.authors:
        authors = []

        for author_data in data.authors:
            author_statement = select(BookAuthors).where(
                BookAuthors.first_name == author_data.first_name,
                BookAuthors.last_name == author_data.last_name,
            )
            author_result = await session.execute(author_statement)
            author = author_result.scalar_one_or_none()

            if author is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=(
                        f"Автор "
                        f"{author_data.first_name} "
                        f"{author_data.last_name} "
                        f"не знайдений"
                    ),
                )
            authors.append(author)

        book.authors = authors

    if data.genres:
        genres_statement = select(BookGenres).where(BookGenres.title.in_(data.genres))
        genres_result = await session.execute(genres_statement)
        fetched_genres = list(genres_result.scalars().all())

        book.genres = fetched_genres

    if data.publisher:
        publisher_statement = select(BookPublisher).where(
            BookPublisher.slug == data.publisher
        )

        publisher_result = await session.execute(publisher_statement)
        publisher = publisher_result.scalar_one_or_none()

        if publisher is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Видавництво '{data.publisher}' не знайдене",
            )
        book.publisher = publisher

    session.add(book)
    await session.flush()

    book_id = book.id

    await session.commit()

    statement = (
        select(Book)
        .options(
            selectinload(Book.authors).selectinload(BookAuthors.country),
            selectinload(Book.genres),
            selectinload(Book.publisher),
        )
        .where(Book.id == book_id)
    )

    result = await session.execute(statement)

    book = result.scalar_one()

    return book


async def update_book(
    session: AsyncSession,
    book: Book,
    book_update: BookUpdate | BookUpdatePartial,
    partial: bool = False,
) -> Book:
    update_data = book_update.model_dump(
        exclude_unset=partial, exclude={"authors", "genres"}
    )

    for key, value in update_data.items():
        setattr(book, key, value)

    if book_update.authors is not None:
        author_last_names = [author.last_name for author in book_update.authors]
        authors_stmt = select(BookAuthors).where(
            BookAuthors.last_name.in_(author_last_names)
        )
        authors_result = await session.execute(authors_stmt)
        book.authors = list(authors_result.scalars().all())

    if book_update.genres is not None:
        genres_stmt = select(BookGenres).where(BookGenres.title.in_(book_update.genres))
        genres_result = await session.execute(genres_stmt)
        book.genres = list(genres_result.scalars().all())

    await session.commit()
    await session.refresh(book)
    return book


async def get_user_active_books_for_notes(
    username: str, session: AsyncSession
) -> list[UserBookSchema]:
    statement = (
        select(
            Book,
            UserBookAssociation.status,
            UserBookAssociation.tracking_type,
            UserBookAssociation.last_read_page,
            UserBookAssociation.last_read_percent,
            UserBookAssociation.custom_image_link,
            UserBookAssociation.cover_color,
            ReadingSession,
        )
        .join(UserBookAssociation, Book.id == UserBookAssociation.book_id)
        .join(User, UserBookAssociation.user_id == User.id)
        .outerjoin(
            ReadingSession,
            and_(
                ReadingSession.book_id == Book.id,
                ReadingSession.user_id == UserBookAssociation.user_id,
                ReadingSession.ended_at.is_(None),
            ),
        )
        .where(User.username == username)
        .options(
            selectinload(Book.authors).selectinload(BookAuthors.country),
            selectinload(Book.genres),
        )
        .order_by(Book.title)
    )

    result = await session.execute(statement)

    user_books = []
    for (
        book,
        status_val,
        tracking_type,
        last_read_page,
        last_read_percent,
        custom_image_link,
        cover_color,
        active_session,
    ) in result.all():
        base_book_schema = BookSchema.model_validate(book)

        book_dict = base_book_schema.model_dump()

        book_dict["status"] = (
            status_val.value if hasattr(status_val, "value") else str(status_val)
        )
        book_dict["tracking_type"] = tracking_type or TrackingType.PAGES
        book_dict["last_read_page"] = last_read_page or 0
        book_dict["last_read_percent"] = last_read_percent or 0.0
        book_dict["custom_image_link"] = custom_image_link
        book_dict["cover_color"] = cover_color

        book_dict["active_session"] = (
            ActiveReadingSessionSchema.model_validate(active_session)
            if active_session
            else None
        )
        book_dict["active_session_id"] = active_session.id if active_session else None

        user_books.append(UserBookSchema(**book_dict))

    return user_books


async def delete_book(session: AsyncSession, book_id: int) -> bool:
    statement = select(Book).where(Book.id == book_id)

    book_res = await session.execute(statement)
    book = book_res.scalar_one_or_none()

    if not book:
        return False

    await session.delete(book)
    await session.commit()
    return True


async def seed_books(session: AsyncSession):
    for book in books:
        book["publish_date"] = str(book["publish_date"])
        book_create = BookCreate(**book)
        await create_book(session, book_create)
    print("Successfully")


async def main():
    async with db_helper.session_factory() as session:
        await seed_books(session)
    pass


if __name__ == "__main__":
    asyncio.run(main())
