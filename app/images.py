"""Saves uploaded photos: checks them, turns them upright, and removes hidden details such as GPS."""
import io
import logging
import os
import re
import secrets
import shutil
import threading
import time

import pillow_heif
from PIL import Image, ImageOps

from app import config

pillow_heif.register_heif_opener()   # iPhone photos
Image.MAX_IMAGE_PIXELS = 100_000_000   # it refuses anything over twice this
MOST_PIXELS = 64_000_000               # once a JPEG has been read at a smaller size. Phones' other photos are up to 50 million
SPARE_BYTES = 200_000_000
_one = threading.Lock()
_log = logging.getLogger("uvicorn.error")
FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "HEIF")
KINDS = {"cover": "Cover", "front": "Front", "back": "Back", "photo": "Photo"}


class BadImage(Exception):
    pass


def path(name, small=False, folder=None):
    return (folder or config.IMAGE_DIR) / f"{name}{'_small' if small else ''}.jpg"


def opened(data, kind="RGB"):
    """A photo, checked, upright and at most 2,400 pixels a side.

    A tiny file can unpack into an enormous picture, so there's a limit on that too, and only one is unpacked at a time.
    """
    if len(data) > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise BadImage(f"That photo is over {config.MAX_UPLOAD_MB} MB.")
    try:
        with _one:
            picture = Image.open(io.BytesIO(data), formats=FORMATS)
            picture.draft(None, (2400, 2400))   # reads a big JPEG at a smaller size, which is all that's needed
            if picture.width * picture.height > MOST_PIXELS:
                raise BadImage("That photo has too many pixels. Make it smaller and try again.")
            see_through = picture.has_transparency_data
            picture = picture.convert("RGBA" if see_through else kind)
            picture.thumbnail((2400, 2400))
        if see_through:
            flat = Image.new("RGB", picture.size, "white")
            flat.paste(picture, mask=picture.getchannel("A"))
            flat.info = picture.info
            picture = flat.convert(kind)
        return ImageOps.exif_transpose(picture)
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
        raise BadImage("That file isn't a photo this app can read. Use JPEG, PNG, WebP, GIF or HEIC.")


def save(data):
    """Stores a large and a small JPEG and returns their name."""
    if shutil.disk_usage(config.IMAGE_DIR).free < SPARE_BYTES:   # a full disk could damage the database
        raise BadImage("The server is almost out of space, so photos can't be added.")
    picture = opened(data)
    profile = picture.info.get("icc_profile")   # keeps iPhone colors right
    flat = Image.new("RGB", picture.size)       # a fresh image carries no metadata
    flat.paste(picture)
    name = secrets.token_hex(16)
    flat.thumbnail((2000, 2000))
    flat.save(path(name), quality=88, icc_profile=profile)
    flat.thumbnail((480, 480))
    flat.save(path(name, small=True), quality=82, icc_profile=profile)
    return name


# ---------- Photos that come from another computer, which already have a name ----------

NAME = re.compile(r"[0-9a-f]{32}")
KEEP_SECONDS = 24 * 3600


def incoming(user_id):
    """Where someone's photos wait until the rest of the sync is saved. If it's cut off, they're still there next time."""
    return config.DATA_DIR / "incoming" / str(int(user_id))


def receive(name, data, folder):
    """Checks a photo made by `save` on another computer and keeps it just as it is, so both sides have the same one."""
    if shutil.disk_usage(config.DATA_DIR).free < SPARE_BYTES:
        raise BadImage("There's almost no space left, so photos can't be added.")
    if not NAME.fullmatch(name) or len(data) > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise BadImage("One of the photos can't be synced.")
    try:
        with _one:
            picture = Image.open(io.BytesIO(data), formats=("JPEG",))
            if max(picture.size) > 2000 or len(picture.getexif()):   # `save` never makes one like that
                raise BadImage("One of the photos can't be synced.")
            picture.load()
            profile = picture.info.get("icc_profile")
            picture = picture.convert("RGB")
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
        raise BadImage("One of the photos is damaged, so it can't be synced.") from None
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():   # left by a sync that never finished
        if time.time() - old.stat().st_mtime > KEEP_SECONDS:
            old.unlink(missing_ok=True)
    picture.thumbnail((480, 480))
    picture.save(path(name, True, folder), quality=82, icc_profile=profile)
    unfinished = folder / f"{name}.unfinished"
    unfinished.write_bytes(data)
    unfinished.replace(path(name, folder=folder))   # last, so if it's there, it's complete


def is_here(name, folder):
    """Whether a photo is already saved, or waiting. One that's waiting counts as new again, so it isn't cleared away before it's used."""
    if path(name, folder=folder).exists():
        for small in (True, False):
            path(name, small, folder).touch()
        return True
    return path(name).exists()


def place(names, folder):
    """Moves photos from waiting to where they're shown from."""
    for name in names:
        for small in (True, False):
            if path(name, small, folder).exists() and not path(name, small).exists():   # never replaces a photo
                path(name, small, folder).rename(path(name, small))


def delete(names):
    for name in names:
        for small in (False, True):
            _remove(path(name, small))


def _remove(file):
    for _ in range(20):
        try:
            return file.unlink(missing_ok=True)
        except PermissionError:
            if os.name != "nt":
                raise
            time.sleep(.1)   # Windows won't delete a file while it's being read, such as by a page that's still loading
    _log.warning("A deleted photo is still in use, so its file was left behind: %s", file.name)


def add(db, item_id, data, kind, source=None):
    """New photos go last, but a front goes ahead if there are only backs, because the first one stands for the item."""
    name = save(data)
    only_backs = kind == "front" and not db.execute("SELECT 1 FROM images WHERE item_id = ? AND kind != 'back'", (item_id,)).fetchone()
    db.execute(f"""INSERT INTO images (item_id, name, kind, source, position)
                   VALUES (?, ?, ?, ?, (SELECT coalesce({"min(position) - 1" if only_backs else "max(position) + 1"}, 1) FROM images WHERE item_id = ?))""",
               (item_id, name, kind if kind in KINDS else "photo", source, item_id))
