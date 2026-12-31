"""Makes and checks backups: one .tar file each, with the database and photos. They can be made while the app is in use.

The app makes one every night by itself, at an hour set on the server or on the Settings page. manage.py has the commands, including restore.
"""
import fcntl
import logging
import shutil
import sqlite3
import tarfile
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from app import config, db

SPARE_BYTES = 1_000_000_000   # a backup must never fill the disk, which other apps share
CHECK_SECONDS, RETRY_SECONDS = 60, 3600
LATE = timedelta(hours=36)

_log = logging.getLogger("uvicorn.error")
last_failure = ""   # why the latest nightly backup failed, until one works


class BackupFailed(Exception):
    """Carries a message to show."""


@contextmanager
def _only_one():
    """The nightly backup, the button and the command can't run at the same time, even from different programs."""
    with open(config.DATA_DIR / "backup.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BackupFailed("Another backup is already running.") from None
        yield


def finished():
    """Every finished backup, newest first."""
    return sorted(config.BACKUP_DIR.glob("collections-*.tar"), reverse=True)


def made_at(file):
    try:
        return datetime.strptime(file.name, "collections-%Y%m%d-%H%M%S.tar")
    except ValueError:
        return datetime.fromtimestamp(file.stat().st_mtime)


def make(keep=None):
    """Makes a backup, checks it, then removes the oldest ones. Returns (file, how many photo files were missing)."""
    keep = max(1, keep or config.BACKUP_KEEP)
    config.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    try:
        with _only_one():
            for left in config.BACKUP_DIR.glob("unfinished-*"):   # from a backup that was cut off
                shutil.rmtree(left, ignore_errors=True)
            return _make(keep)
    except (OSError, sqlite3.Error, tarfile.TarError) as error:
        raise BackupFailed(f"The backup couldn't be made: {error}") from error


def _make(keep):
    needed = config.DB_FILE.stat().st_size * 2 + sum(f.stat().st_size for f in config.IMAGE_DIR.glob("*.jpg"))
    if shutil.disk_usage(config.BACKUP_DIR).free < needed + SPARE_BYTES:
        raise BackupFailed("There isn't enough free disk space for a backup.")
    target = config.BACKUP_DIR / f"collections-{datetime.now():%Y%m%d-%H%M%S}.tar"
    with tempfile.TemporaryDirectory(dir=config.BACKUP_DIR, prefix="unfinished-") as folder:
        copied, unfinished = Path(folder) / "collections.db", Path(folder) / "backup.tar"
        # Copying a live SQLite file can catch it mid-change. SQLite's own backup can't.
        source, copy = db.connect(), sqlite3.connect(copied)
        source.backup(copy)
        source.close()
        copy.execute("DELETE FROM sessions")   # a backup shouldn't keep anyone signed in
        copy.execute("DELETE FROM invites")    # or bring back links that have been used
        copy.commit()
        copy.execute("PRAGMA journal_mode = DELETE")
        names = [row[0] for row in copy.execute("SELECT name FROM images")]
        copy.close()
        missing = 0
        with tarfile.open(unfinished, "w") as tar:
            tar.add(copied, "collections.db")
            for name in names:
                for file in (config.IMAGE_DIR / f"{name}.jpg", config.IMAGE_DIR / f"{name}_small.jpg"):
                    try:
                        tar.add(file, f"images/{file.name}")
                    except FileNotFoundError:   # deleted since the backup began, or already lost
                        missing += 1
        copied.unlink()
        if check(unfinished)["files"] != len(names) * 2 - missing:
            raise BackupFailed("The backup was missing some photos when it was checked.")
        unfinished.rename(target)
    for old in finished()[keep:]:   # only once the new one is known to be good
        old.unlink()
    return target, missing


def check(file):
    """Reads a whole backup without changing anything. Returns what's in it, or raises BackupFailed if it's damaged."""
    try:
        with tempfile.TemporaryDirectory(dir=config.DATA_DIR, prefix="checking-") as folder:
            with tarfile.open(file) as tar:
                tar.extract("collections.db", folder, filter="data")
                photos = set()
                for member in tar:
                    if member.name.startswith("images/") and member.isfile():
                        content = tar.extractfile(member)
                        while content.read(1_000_000):
                            pass
                        photos.add(member.name)
            copy = sqlite3.connect(Path(folder) / "collections.db")
            try:
                if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise BackupFailed("That backup's database is damaged.")
                version = copy.execute("PRAGMA user_version").fetchone()[0]
                if not 1 <= version <= len(db.MIGRATIONS):
                    raise BackupFailed("That backup is from a newer version of the app.")
                count = lambda table: copy.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                wanted = [row[0] for row in copy.execute("SELECT name FROM images")]
                return {"people": count("users"), "collections": count("collections"), "items": count("items"),
                        "photos": sum(f"images/{n}.jpg" in photos for n in wanted), "photos_listed": len(wanted), "files": len(photos)}
            finally:
                copy.close()
    except (OSError, EOFError, KeyError, sqlite3.Error, tarfile.TarError) as error:
        raise BackupFailed(f"That backup can't be read: {error}") from error


# ---------- Every night ----------

def is_due(now):
    """True if there's been no backup since the last time the clock passed BACKUP_HOUR."""
    planned = now.replace(hour=config.BACKUP_HOUR, minute=0, second=0, microsecond=0)
    if planned > now:
        planned -= timedelta(days=1)
    newest = next(iter(finished()), None)
    return newest is None or made_at(newest) < planned


def nightly(stop):
    """Runs for as long as the app does. A night missed because the server was off is made up when it's back."""
    global last_failure
    while not stop.is_set():
        wait = CHECK_SECONDS
        try:
            if config.BACKUP_HOUR is not None and is_due(datetime.now()):
                file, _ = make()
                last_failure = ""
                _log.info("Nightly backup saved: %s", file.name)
        except Exception as error:   # whatever goes wrong, keep trying on later nights
            last_failure, wait = str(error), RETRY_SECONDS
            _log.error("Nightly backup failed: %s", error)
        stop.wait(wait)


@contextmanager
def schedule():
    stop = threading.Event()
    # It runs even while backups are off, because an admin can turn them on at any time.
    threading.Thread(target=nightly, args=(stop,), daemon=True, name="nightly-backup").start()
    try:
        yield
    finally:
        stop.set()


def problem():
    """What an admin should know, or "" if backups are fine or aren't scheduled."""
    if config.BACKUP_HOUR is None:
        return ""
    if last_failure:
        return f"Last night's backup failed. {last_failure}"
    newest = next(iter(finished()), None)
    if newest and datetime.now() - made_at(newest) > LATE:
        return "There hasn't been a backup for over a day."
    return ""
