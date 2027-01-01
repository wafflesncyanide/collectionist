"""Opens SQLite and brings its tables up to date."""
import sqlite3
from pathlib import Path
from typing import Annotated

from fastapi import Depends

from app import config

MIGRATIONS = sorted((Path(__file__).parent / "migrations").glob("*.sql"))


def fold(text):
    """Makes text comparable whatever its capitals, including accented letters."""
    return text.casefold() if isinstance(text, str) else text


def shade(color):
    """A color's position in the rainbow. Grays and near-blacks go to the end."""
    if not color:
        return None
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    high, spread = max(r, g, b), max(r, g, b) - min(r, g, b)
    if spread < 40:
        return 1000 + high
    if high == r:
        hue = (g - b) / spread % 6
    elif high == g:
        hue = (b - r) / spread + 2
    else:
        hue = (r - g) / spread + 4
    return (hue * 60 + 15) % 360


def connect(path=None):
    db = sqlite3.connect(path or config.DB_FILE, timeout=10, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.create_function("fold", 1, fold, deterministic=True)
    db.create_function("shade", 1, shade, deterministic=True)
    return db


def migrate():
    """Runs any numbered .sql files this database hasn't seen yet."""
    config.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    db = connect()
    db.execute("PRAGMA journal_mode = WAL")
    done = db.execute("PRAGMA user_version").fetchone()[0]
    if done > len(MIGRATIONS):
        raise RuntimeError("This database was made by a newer version of the app.")
    for number, file in enumerate(MIGRATIONS[done:], start=done + 1):
        try:
            db.executescript(f"BEGIN; {file.read_text("utf-8")}; PRAGMA user_version = {number}; COMMIT;")
        except sqlite3.Error:
            db.rollback()
            raise
    db.close()


def get_db():
    """One connection per request: saved if the request works, undone if it fails."""
    db = connect()
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


# scope="function" saves before the reply is sent, so the next page always sees the change.
DB = Annotated[sqlite3.Connection, Depends(get_db, scope="function")]
