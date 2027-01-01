"""SQLAlchemy declarative base for Social DX SQLite ORM models."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Shared declarative base for database ORM entities."""
