"""Saves uploaded photos: checks them, turns them upright, and removes hidden details such as GPS."""
import io
import secrets
import shutil
import threading

import pillow_heif
from PIL import Image, ImageOps

from app import config

pillow_heif.register_heif_opener()   # iPhone photos
Image.MAX_IMAGE_PIXELS = 100_000_000   # it refuses anything over twice this
MOST_PIXELS = 64_000_000               # once a JPEG has been read at a smaller size. Phones' other photos are up to 50 million
SPARE_BYTES = 200_000_000
_one = threading.Lock()
FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "HEIF")
KINDS = {"cover": "Cover", "front": "Front", "back": "Back", "photo": "Photo"}


class BadImage(Exception):
    pass


def path(name, small=False):
    return config.IMAGE_DIR / f"{name}{'_small' if small else ''}.jpg"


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


def delete(names):
    for name in names:
        path(name).unlink(missing_ok=True)
        path(name, small=True).unlink(missing_ok=True)


def add(db, item_id, data, kind, source=None):
    """New photos go last, but a front goes ahead if there are only backs, because the first one stands for the item."""
    name = save(data)
    only_backs = kind == "front" and not db.execute("SELECT 1 FROM images WHERE item_id = ? AND kind != 'back'", (item_id,)).fetchone()
    db.execute(f"""INSERT INTO images (item_id, name, kind, source, position)
                   VALUES (?, ?, ?, ?, (SELECT coalesce({"min(position) - 1" if only_backs else "max(position) + 1"}, 1) FROM images WHERE item_id = ?))""",
               (item_id, name, kind if kind in KINDS else "photo", source, item_id))
