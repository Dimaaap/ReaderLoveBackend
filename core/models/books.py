from typing import TYPE_CHECKING

from .base import Base

from sqlalchemy import String, Text, Integer, ForeignKey, Float
from sqlalchemy.orm import Mapped, mapped_column, relationship

if TYPE_CHECKING:
    from .book_authors import BookAuthors
    from .book_genres import BookGenres
    from .users import User
    from .reading_sessions import ReadingSession
    from .book_notes import BookNotes
    from .user_book_association import UserBookAssociation
    from .book_reviews import BookReview
    from .challenge_book import ChallengeBook
    from .book_selection import BookSelection
    from .book_collection import BookCollection
    from .book_series import BookSeries


class Book(Base):
    isbn: Mapped[int] = mapped_column(String(12), nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    image_link: Mapped[str] = mapped_column(String(255), nullable=True)
    pages_count: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[Text] = mapped_column(Text, nullable=True)
    publish_date: Mapped[str] = mapped_column(String(100), nullable=True)
    language: Mapped[str] = mapped_column(String(50), nullable=True)

    min_price: Mapped[int] = mapped_column(Integer, default=None, nullable=True)
    megogo_book_link: Mapped[str] = mapped_column(
        String(255), default="", server_default="", nullable=True
    )

    rating: Mapped[float] = mapped_column(
        Float, default=0.0, server_default="0.0", nullable=False
    )
    reviews_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )

    publisher_id: Mapped[int | None] = mapped_column(
        ForeignKey("book_publishers.id"), nullable=True
    )

    publisher: Mapped["BookPublisher | None"] = relationship(
        "BookPublisher", back_populates="books"
    )

    authors: Mapped[list["BookAuthors"]] = relationship(
        secondary="author_book_association", back_populates="books"
    )
    genres: Mapped[list["BookGenres"]] = relationship(
        secondary="genre_book_association", back_populates="books"
    )
    users: Mapped[list["User"]] = relationship(
        secondary="user_book_association", back_populates="books"
    )

    reviews: Mapped[list["BookReview"]] = relationship(
        "BookReview", back_populates="book", cascade="all, delete-orphan"
    )
    reading_sessions: Mapped[list["ReadingSession"]] = relationship(
        "ReadingSession", back_populates="book", cascade="all, delete-orphan"
    )

    notes: Mapped[list["BookNotes"]] = relationship(
        "BookNotes", back_populates="book", cascade="all, delete-orphan"
    )

    user_associations: Mapped[list["UserBookAssociation"]] = relationship(
        "UserBookAssociation", back_populates="book"
    )

    challenge_books: Mapped[list["ChallengeBook"]] = relationship(
        "ChallengeBook", back_populates="book", cascade="all, delete-orphan"
    )

    selections: Mapped[list["BookSelection"]] = relationship(
        secondary="book_selection_association", back_populates="books"
    )

    book_collections: Mapped[list["BookCollection"]] = relationship(
        secondary="book_collection_association", back_populates="books"
    )

    series_id: Mapped[int | None] = mapped_column(
        ForeignKey("book_series.id", ondelete="SET NULL"), nullable=True, index=True
    )

    series_order: Mapped[float | None] = mapped_column(Float, nullable=True)
    series: Mapped["BookSeries | None"] = relationship(
        "BookSeries", back_populates="books"
    )

    def __str__(self):
        return f"{self.__class__.__name__}(title={self.title}, slug={self.slug})"
