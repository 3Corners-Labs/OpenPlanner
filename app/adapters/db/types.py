"""Column types that keep the domain's invariants at the database boundary."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, Dialect, text
from sqlalchemy.types import TypeDecorator


class UTCDateTime(TypeDecorator[datetime]):
    """Store aware datetimes as UTC; always return aware UTC datetimes.

    SQLite has no time zone type and SQLAlchemy would silently drop the offset. This type
    refuses naive values on the way in and attaches UTC on the way out (CLAUDE.md: all time
    stored as UTC with tzinfo).
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        """Convert to naive UTC for storage; reject naive input."""
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("datetime values must be timezone-aware")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: Any, dialect: Dialect) -> datetime | None:
        """Attach UTC to the stored value."""
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if isinstance(value, datetime) else value


def plain(value: object) -> object:
    """Return an enum member as its value, anything else as it is (for typed cut columns)."""
    return getattr(value, "value", value)


def partial_where(predicate: str) -> dict[str, Any]:
    """Return the keyword arguments that make an index partial on every supported database.

    SQLite and PostgreSQL both build a partial index from a ``WHERE`` predicate, under a
    different keyword (ADR 0143). Writing the predicate once, through this function, keeps the
    two from drifting apart.

    Args:
        predicate: A ``WHERE`` condition both databases read the same way: column names,
            ``IS [NOT] NULL``, ``IS TRUE`` for a boolean, string literals and ``IN (...)``.
            No ``= 1`` for a boolean: PostgreSQL compares booleans with booleans only.

    Returns:
        ``{"sqlite_where": ..., "postgresql_where": ...}``, to splat into ``Index(...)``.
    """
    return {"sqlite_where": text(predicate), "postgresql_where": text(predicate)}
