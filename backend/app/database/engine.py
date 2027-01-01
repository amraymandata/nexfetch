"""SQLite engine initialization and session factory configuration."""

from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.database.base import Base


def create_sqlite_engine(database_path: Path) -> Engine:
    """Create a thread-safe SQLite SQLAlchemy engine configured for local durability."""
    resolved = database_path.expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{resolved.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _configure_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


def check_db_connection(engine: Engine) -> bool:
    """Verify the SQLite database responds to a lightweight SELECT 1 probe."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a configured sessionmaker bound to the SQLite engine."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


_APP_SETTINGS_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("instagram_auth_mode", "VARCHAR(24) NOT NULL DEFAULT 'none'"),
    ("instagram_cookies_file", "TEXT"),
    ("instagram_browser", "VARCHAR(24)"),
    ("instagram_session_id", "TEXT"),
)


def init_db(engine: Engine) -> None:
    """Create database tables if they do not exist and apply idempotent column migrations."""
    import app.database.orm_models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        existing_cols = {
            row[1] for row in conn.execute(text("PRAGMA table_info(app_settings)")).fetchall()
        }
        if existing_cols:
            for col_name, col_ddl in _APP_SETTINGS_MIGRATIONS:
                if col_name not in existing_cols:
                    conn.execute(
                        text(f"ALTER TABLE app_settings ADD COLUMN {col_name} {col_ddl}")
                    )
