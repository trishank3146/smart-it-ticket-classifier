"""Time helpers. All times are stored in the database as UTC."""

from datetime import datetime, timezone


def utc_now() -> datetime:
    """Current UTC time without timezone info (how it is stored in the database)."""
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def to_datetime(value):
    """MySQL returns datetime objects, SQLite returns text. Normalise both."""
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def db_time(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S")
