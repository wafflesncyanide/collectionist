"""The part of the desktop app you don't see: the same app a server runs, but only on this computer and for one person.

It has no window in it, so it can be tested without one. window.py is the part you do see.
"""
import getpass
import logging
import logging.handlers
import os
import secrets
import socket
import sqlite3
import sys
import threading
import time
from pathlib import Path

START_SECONDS = 60   # a big database can take a moment to update
log = logging.getLogger("uvicorn.error")   # the one the rest of the app writes to


class CannotStart(Exception):
    """Carries a message to show."""


def data_folder():
    """Each system's usual place for an app's data, which updating or uninstalling leaves alone."""
    if chosen := os.environ.get("COLLECTIONIST_DATA"):
        return Path(chosen).resolve()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Collectionist"
    if sys.platform == "darwin":   # a Mac
        return Path.home() / "Library" / "Application Support" / "Collectionist"
    shared = os.environ.get("XDG_DATA_HOME", "")
    return (Path(shared) if os.path.isabs(shared) else Path.home() / ".local" / "share") / "collectionist"


def prepare(folder):
    """Has to run before anything from `app` is loaded, because app/config.py reads these once."""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.environ.update(DATA_DIR=str(folder), DESKTOP="1")


def _write_log(folder):
    """A small file to look at if something goes wrong. It doesn't say what's in anyone's collections."""
    lines = logging.handlers.RotatingFileHandler(folder / "collectionist.log", maxBytes=500_000, backupCount=1, encoding="utf-8")
    lines.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.handlers, log.propagate = [lines], False
    log.setLevel(logging.INFO)


def _listen(folder):
    """A free port that only this computer can reach. It's the same one each time if possible, as pages remember things like dark mode by it."""
    remembered = folder / "port"
    try:
        usual = int(remembered.read_text("utf-8"))
    except (OSError, ValueError):
        usual = 0
    for port in (usual, 0) if 1024 <= usual < 65536 else (0,):
        listener = socket.socket()
        if sys.platform != "win32":   # or Linux and Macs keep it reserved for a minute after closing. On Windows this would let others share it
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind(("127.0.0.1", port))
        except OSError:   # something else is using it
            listener.close()
            continue
        remembered.write_text(str(listener.getsockname()[1]))
        return listener
    raise CannotStart("Collectionist couldn't open a connection to itself.")


def _back_up_before_update():
    from app import backups, config, db
    if not config.DB_FILE.exists():
        return
    connection = sqlite3.connect(config.DB_FILE)
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    connection.close()
    if version > len(db.MIGRATIONS):
        raise CannotStart("Your collections were last opened with a newer version of Collectionist. Install that one, or a later one.")
    if 0 < version < len(db.MIGRATIONS):
        try:
            backups.make(config.BACKUP_KEEP + 1)
        except backups.BackupFailed as error:
            raise CannotStart(f"Collectionist makes a backup before it updates your collections, and that didn't work. Nothing was changed. {error}") from error


def _make_owner():
    """The one person here. Nobody ever signs in as them, so the password is random and never shown."""
    from app import db, settings
    from app.routes.users import create
    connection = db.connect()
    if not connection.execute("SELECT 1 FROM users WHERE role = 'admin' AND active").fetchone():
        try:
            name = getpass.getuser()[:80]
        except (OSError, KeyError, ImportError):
            name = ""
        if problem := create(connection, "owner", name or "Me", secrets.token_urlsafe(32), "admin"):
            raise CannotStart(problem)
        settings.set_backups(connection, settings.BACKUP_HOUR, 5)
        connection.commit()
    connection.close()


class Service:
    """The running app. `address` is where its pages are, and `key` has to come with every request."""
    def __init__(self, folder):
        import uvicorn
        from app import config, db, vault
        _write_log(folder)
        self.key = config.WINDOW_KEY = secrets.token_urlsafe(32)
        try:
            _back_up_before_update()
            db.migrate()
            vault.prepare()
            _make_owner()
        except (OSError, sqlite3.Error) as error:
            log.exception("Couldn't open the collections")
            raise CannotStart(f"Your collections couldn't be opened. They're in {folder}. {error}") from error
        from app.main import app
        listener = _listen(folder)
        self.address = f"http://127.0.0.1:{listener.getsockname()[1]}"
        self._server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False, server_header=False, timeout_graceful_shutdown=5))
        self._thread = threading.Thread(target=self._server.run, args=([listener],), daemon=True, name="service")
        self._thread.start()
        started = time.monotonic()
        while not self._server.started:
            if not self._thread.is_alive() or time.monotonic() - started > START_SECONDS:
                raise CannotStart(f"Collectionist couldn't start. The reason is in {folder / 'collectionist.log'}.")
            time.sleep(.02)

    def stop(self):
        """Lets anything being saved finish first."""
        self._server.should_exit = True
        self._thread.join(15)
