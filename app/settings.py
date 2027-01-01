"""Settings an admin can change in the app. One that's set on the server (see config.py) always wins."""
from app import config, vault

BACKUP_HOUR, BACKUP_KEEP, MOST_KEPT = 1, 14, 365   # what a new install starts with, and the most it can keep


def _saved(db, name):
    row = db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
    return row["value"] if row else ""


def _save(db, name, value):
    db.execute("INSERT OR REPLACE INTO settings (name, value) VALUES (?, ?)", (name, value))
    load(db)


def load(db):
    """Puts the saved settings into use. Run when the app starts, and after a change."""
    if "DISCOGS_TOKEN" not in config.SET_ON_SERVER:
        config.DISCOGS_TOKEN = vault.unlock(_saved(db, "discogs_token")) or "" if vault.ready() else ""
    if "BACKUP_HOUR" not in config.SET_ON_SERVER:
        hour = _saved(db, "backup_hour")
        config.BACKUP_HOUR = int(hour) if hour else None
    if "BACKUP_KEEP" not in config.SET_ON_SERVER:
        config.BACKUP_KEEP = int(_saved(db, "backup_keep") or BACKUP_KEEP)


def syncs_itself(db):
    """In the desktop app, whether it syncs without anyone pressing the button."""
    return _saved(db, "auto_sync") != "off"


def set_syncs_itself(db, on):
    _save(db, "auto_sync", "" if on else "off")


def set_discogs_token(db, token):
    """Saved encrypted, like people's own."""
    _save(db, "discogs_token", vault.lock(token) if token else "")


def set_backups(db, hour, keep):
    """`hour` is None for no nightly backups."""
    _save(db, "backup_hour", "" if hour is None else str(hour))
    _save(db, "backup_keep", str(keep))
