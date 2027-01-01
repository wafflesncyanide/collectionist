"""Settings, read from environment variables. The app's Settings page fills in some of the ones left empty."""
import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "data")).resolve()
DB_FILE = DATA_DIR / "collections.db"
IMAGE_DIR = DATA_DIR / "images"
BACKUP_DIR = DATA_DIR / "backups"

# Browsers only send a "secure" cookie over HTTPS (or to localhost).
# Set COOKIE_SECURE=0 only to test over plain http from another machine.
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "1") != "0"

VERSION = "1.1.0"   # CHANGELOG.md says what's in each one
# This app's public address. MusicBrainz asks for a way to contact whoever maintains an app.
WEBSITE = "https://github.com/wafflesncyanide/collectionist"
USER_AGENT = f"Collectionist/{VERSION}" + (f" (+{WEBSITE})" if WEBSITE else "")   # how it introduces itself to lookup sites

# Set by the desktop app. It can connect to a server, and nothing can connect to it.
DESKTOP = os.environ.get("DESKTOP", "") == "1"
# Filled in by the desktop app each time it opens (see desktop/service.py). Only its own window knows it, so other programs on the
# computer can't get in. While it's set there's one person, no signing in, and none of the pages for running a server.
WINDOW_KEY = ""

# From discogs.com, Settings, Developers. Lookups are off without it.
DISCOGS_TOKEN = os.environ.get("DISCOGS_TOKEN", "").strip()
# A long random text that locks saved Discogs tokens. The app makes its own if this is empty (see vault.py).
TOKEN_KEY = os.environ.get("TOKEN_KEY", "").strip()
# An email or web address MusicBrainz can use to contact you, if you'd rather it wasn't the app's own.
MUSICBRAINZ_CONTACT = " ".join(os.environ.get("MUSICBRAINZ_CONTACT", "").split()) or WEBSITE

# The hour, 0 to 23, to back up at each night. Off without it.
_hour = os.environ.get("BACKUP_HOUR", "").strip()
BACKUP_HOUR = int(_hour) if _hour.isdecimal() and int(_hour) < 24 else None
_keep = os.environ.get("BACKUP_KEEP", "").strip()
BACKUP_KEEP = max(1, int(_keep)) if _keep.isdecimal() else 14

# Which of these came from the server, so the Settings page leaves them alone.
SET_ON_SERVER = {name for name, found in (("DISCOGS_TOKEN", DISCOGS_TOKEN), ("BACKUP_HOUR", BACKUP_HOUR is not None), ("BACKUP_KEEP", _keep.isdecimal())) if found}

SESSION_DAYS = 30
MAX_UPLOAD_MB = 25      # for each photo
MAX_REQUEST_MB = 300    # for everything sent at once, such as several photos
MAX_SYNC_MB = 100        # of text, when a computer syncs
MAX_SIGNED_OUT_KB = 100 # for the few forms that work without signing in
PAGE_SIZE = 120
