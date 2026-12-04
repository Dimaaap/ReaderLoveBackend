from typing import TYPE_CHECKING

from sqlalchemy import Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base

if TYPE_CHECKING:
    from .books import Book


class BookSeries(Base):
    __tablename__ = "book_series"

    title: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    slug: Mapped[str] = mapped_column(
        String(255), nullable=False, unique=True, index=True
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    total_books: Mapped[int | None] = mapped_column(Integer, nullable=True)

    books: Mapped[list["Book"]] = relationship(
        "Book", back_populates="series", order_by="book.series_order"
    )

    def __str__(self) -> str:
        return f"{self.__class__.__name__}(title={self.title}, slug={self.slug})"
