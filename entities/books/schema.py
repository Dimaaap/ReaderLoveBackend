from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.models.user_book_association import BookReadStatus, TrackingType
from entities.book_authors.schema import BookAuthorsSchema
from entities.book_genres.schema import BookGenreSchema
from entities.book_reviews.schema import BookReviewSchema
from entities.reading_cycle.schema import ReadingCycleHistorySchema


class BookBase(BaseModel):
    isbn: str | None = None
    title: str
    slug: str
    image_link: str | None = None
    pages_count: int
    description: str | None = None
    publish_date: str | int | None = None
    language: str | None = None

    min_price: int | None = None
    megogo_book_link: str | None = None

    rating: float = Field(default=0.0, ge=0.0, le=5.0)
    reviews_count: int = Field(default=0, ge=0)

    series_id: int | None = None
    series_order: float | None = None


class AuthorInsideBook(BaseModel):
    first_name: str
    last_name: str


class BookCreate(BookBase):
    authors: list[AuthorInsideBook]
    genres: list[str]
    publisher: str


class BookUpdate(BookCreate): ...


class BookUpdatePartial(BookUpdate):
    title: str | None
    slug: str | None
    pages_count: int | None
    authors: list[BookAuthorsSchema] | None
    genres: list[BookGenreSchema] | None
    reviews: list[BookReviewSchema] | None
    publisher: str | None


class BookSchema(BookBase):
    id: int

    genres: list[BookGenreSchema] = []
    authors: list[BookAuthorsSchema] = []

    model_config = ConfigDict(from_attributes=True)


class MiniReadingSessionSchema(BaseModel):
    id: int
    start_page: int
    end_page: int | None
    started_at: datetime
    ended_at: datetime | None
    is_tracked: bool = True

    model_config = ConfigDict(from_attributes=True)


class PublisherSchema(BaseModel):
    id: int
    title: str

    model_config = ConfigDict(from_attributes=True)


class ActiveReadingSessionSchema(BaseModel):
    id: int
    started_at: datetime
    paused_at: datetime | None = None
    net_duration_seconds: int = 0
    is_paused: bool = False

    model_config = ConfigDict(from_attributes=True)


class SeriesInfoSchema(BaseModel):
    id: int
    title: str
    slug: str

    model_config = ConfigDict(from_attributes=True)


class BookDetailSchema(BookSchema):
    publishers: PublisherSchema | None = None
    reviews: list[BookReviewSchema] = []
    reading_sessions_count: int = 0
    rating: float | None = None
    user_rating: int | None = None
    read_pages: int = Field(default=0, alias="last_read_page")

    tracking_type: TrackingType = TrackingType.PAGES
    last_read_percent: float = Field(default=0.0, ge=0.0, le=100.0)

    active_session: ActiveReadingSessionSchema | None = None
    active_session_id: int | None = None
    status: BookReadStatus | None = None

    custom_image_link: str | None = None
    cover_color: str | None = None

    series: SeriesInfoSchema | None = None

    reading_cycle_history: ReadingCycleHistorySchema | None = None

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class UserBookStatusUpdate(BaseModel):
    status: BookReadStatus | None = None
    tracking_type: TrackingType | None = TrackingType.PAGES
    last_read_page: int | None = 0
    last_read_percent: float | None = Field(default=0.0, ge=0.0, le=100.0)
    custom_image_link: str | None = None
    cover_color: str | None = None

    @model_validator(mode="after")
    def validate_tracking_type(self):
        if (
            self.tracking_type == TrackingType.PERCENT
            and self.last_read_percent is not None
        ):
            if not (0.0 <= self.last_read_percent <= 100.0):
                raise ValueError("last_read_percent must be between 0.0 and 100.0")
        return self


class UserBookCoverUpdate(BaseModel):
    custom_image_link: str | None = None
    cover_color: str | None = None


class BookSchemaWithSessions(BookDetailSchema):
    weekly_read_pages: int = 0
    recent_sessions: list[MiniReadingSessionSchema] = []
    current_streak: int = 0

    reading_cycle_history: ReadingCycleHistorySchema | None = None

    model_config = ConfigDict(from_attributes=True)


class ExportLibraryOptions(BaseModel):
    format: Literal["csv", "json", "pdf"] = Field(default="csv")
    filter_status: Literal[
        "all", "want_to_read", "reading", "finished", "paused", "abandoned"
    ] = Field(default="all")
    include_notes: bool = Field(default=True)


class UserBookItemSchema(BaseModel):
    status: BookReadStatus
    last_read_page: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None
    book: BookSchema

    model_config = ConfigDict(from_attributes=True)


class UserBookSchema(BookSchema):
    status: BookReadStatus | None = None
    tracking_type: TrackingType = TrackingType.PAGES
    last_read_page: int = 0
    last_read_percent: float = 0.0
    custom_image_link: str | None = None
    cover_color: str | None = None

    active_session: ActiveReadingSessionSchema | None = None
    active_session_id: int | None = None

    model_config = ConfigDict(from_attributes=True)
