from pydantic import BaseModel, ConfigDict, Field

from core.models.user_book_association import BookReadStatus
from entities.book_authors.schema import BookAuthorsSchema


class BookSeriesBase(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    slug: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    total_books: int | None = Field(default=None, ge=1)


class BookSeriesCreate(BookSeriesBase): ...


class BookSeriesUpdate(BookSeriesBase): ...


class BookSeriesUpdatePartial(BookSeriesUpdate):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    slug: str | None = Field(default=None, min_length=1, max_length=255)


class BookInSeriesItemSchema(BaseModel):
    id: int
    title: str
    slug: str
    image_link: str | None = None
    pages_count: int
    series_order: float | None = None
    authors: list[BookAuthorsSchema] = []

    status: BookReadStatus | None = None
    last_read_page: int = 0
    progress_percent: float = 0.0
    is_read: bool = False
    is_reading: bool = False

    model_config = ConfigDict(from_attributes=True)


class BookSeriesSchema(BookSeriesBase):
    id: int

    model_config = ConfigDict(from_attributes=True)


class BookSeriesDetailsSchema(BookSeriesSchema):
    books: list[BookInSeriesItemSchema] = []

    model_config = ConfigDict(from_attributes=True)


class BookSeriesShelfSchema(BookSeriesSchema):
    books: list[BookInSeriesItemSchema] = []
    read_books_count: int = 0
    total_series_books_count: int = 0
    completion_percent: float = 0.0

    model_config = ConfigDict(from_attributes=True)
