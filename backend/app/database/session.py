import atexit
import os
from pathlib import Path
import sys

from dotenv import load_dotenv
from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker


ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")
DEFAULT_DB = ROOT / "data" / "care_formulation_wms.db"
DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    DEFAULT_DB.parent.mkdir(parents=True, exist_ok=True)
    DATABASE_URL = f"sqlite:///{DEFAULT_DB.as_posix()}"

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
)
if DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
_database_lock_handle = None


def acquire_database_lock() -> Path | None:
    global _database_lock_handle
    if engine.dialect.name != "sqlite":
        return None
    raw_path = engine.url.database
    if not raw_path or raw_path == ":memory:" or raw_path.startswith("file::memory:"):
        return None
    database_path = Path(raw_path).expanduser().resolve()
    lock_path = database_path.with_name(database_path.name + ".wms.lock")
    if lock_path.is_symlink():
        raise RuntimeError("The WMS database lock path cannot be a symbolic link.")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+b")
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        handle.write(b"\0")
        handle.flush()
    handle.seek(0)
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise RuntimeError(
            "Another WMS process is using this SQLite database. Stop it before starting this process."
        ) from exc
    _database_lock_handle = handle
    atexit.register(release_database_lock)
    return lock_path


def release_database_lock() -> None:
    global _database_lock_handle
    handle = _database_lock_handle
    _database_lock_handle = None
    if handle is None:
        return
    try:
        handle.seek(0)
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
