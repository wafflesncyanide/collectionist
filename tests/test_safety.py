"""Things someone might send to slow the app down, fill its disk or crash it."""
import io
import struct
import threading
import time
import zlib

import pytest
from PIL import Image

from app import auth, checklists, config, csvfile, images
from app.routes import transfer
from conftest import PASSWORD, add, browser, new_collection, rows


def tiny_but_huge(side):
    """A PNG of a few KB that unpacks into side x side pixels."""
    row, squeeze = b"\0" + b"\0" * (side // 8), zlib.compressobj(9)
    body = b"".join(squeeze.compress(row) for _ in range(side)) + squeeze.flush()
    part = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", side, side, 1, 0, 0, 0, 0)) + part(b"IDAT", body) + part(b"IEND", b"")


@pytest.mark.parametrize("side", [8008, 14000, 40000])
def test_small_files_that_unpack_into_huge_pictures(ann, side):
    collection, _ = new_collection(ann)
    item, picture = add(ann, collection, title="x"), tiny_but_huge(side)
    assert len(picture) < 300_000
    reply = ann.post(f"/items/{item}/photos", files={"photos": ("a.png", picture)})
    assert reply.status_code == 422 and rows("SELECT * FROM images") == []


def test_big_photos_from_real_cameras_still_work():
    for size, kind in (((16320, 12240), "JPEG"), ((8000, 6000), "PNG")):   # 200 and 48 million pixels
        data = io.BytesIO()
        Image.new("RGB", size, "#336699").save(data, kind, quality=60)
        with Image.open(images.path(images.save(data.getvalue()))) as saved:
            assert max(saved.size) == 2000 and abs(saved.getpixel((5, 5))[2] - 0x99) < 4


@pytest.mark.parametrize("mode", ["1", "L", "LA", "P", "RGB", "RGBA", "CMYK", "I;16"])
def test_every_kind_of_picture(mode):
    data = io.BytesIO()
    Image.new(mode, (300, 200)).save(data, "JPEG" if mode == "CMYK" else "PNG")
    with Image.open(images.path(images.save(data.getvalue()))) as saved:
        assert saved.mode == "RGB" and saved.size == (300, 200)


def test_see_through_parts_become_white_and_photos_are_turned_upright():
    clear, turned = io.BytesIO(), io.BytesIO()
    Image.new("RGBA", (50, 50), (255, 0, 0, 0)).save(clear, "PNG")
    exif = Image.Exif()
    exif[0x0112] = 6
    Image.new("RGB", (60, 30), "red").save(turned, "JPEG", exif=exif)
    with Image.open(images.path(images.save(clear.getvalue()))) as saved:
        assert saved.getpixel((9, 9)) == (255, 255, 255)
    with Image.open(images.path(images.save(turned.getvalue()))) as saved:
        assert saved.size == (30, 60) and not saved.getexif()


def test_damaged_pictures_are_refused():
    whole = io.BytesIO()
    Image.effect_noise((400, 300), 50).save(whole, "JPEG")
    for kind in ("PNG", "GIF", "WEBP", "HEIF"):
        data = io.BytesIO()
        Image.effect_noise((400, 300), 50).convert("RGB").save(data, kind)
        for cut in (10, 60, len(data.getvalue()) // 2):
            with pytest.raises(images.BadImage):
                images.save(data.getvalue()[:cut])
    with pytest.raises(images.BadImage):
        images.save(whole.getvalue()[:200])


def test_photos_stop_before_the_disk_is_full(monkeypatch):
    monkeypatch.setattr(images, "SPARE_BYTES", 10 ** 18)
    with pytest.raises(images.BadImage, match="almost out of space"):
        images.save(b"")


# ---------- Sending too much ----------

@pytest.mark.parametrize("path", ["/login", "/setup", "/join/anything"])
def test_strangers_cannot_send_much(path):
    big = b"x" * (config.MAX_SIGNED_OUT_KB * 1024 + 1)
    assert browser().post(path, files={"password": ("a", big)}).status_code == 413
    pieces = (b"username=" + b"x" * 60_000 for _ in range(5))   # sent without saying how much is coming
    assert browser().post(path, content=pieces, headers={"content-type": "application/x-www-form-urlencoded"}).status_code == 413


def test_signed_in_people_can_send_more_but_not_everything(ann, monkeypatch):
    collection, _ = new_collection(ann)
    send = lambda: ann.post(f"/collections/{collection}/items", data={"title": "x"}, files={"photos": ("a.jpg", b"x" * 1_500_000)})
    assert "Saved, but without this photo" in send().text
    monkeypatch.setattr(config, "MAX_REQUEST_MB", 1)
    assert send().status_code == 413 and len(rows("SELECT * FROM items")) == 1


def test_many_sign_ins_take_turns(monkeypatch):
    now, most, lock = [0], [0], threading.Lock()

    class Slow:
        def verify(self, *_):
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
            time.sleep(.02)
            with lock:
                now[0] -= 1
            return True
    monkeypatch.setattr(auth, "hasher", Slow())
    crowd = [threading.Thread(target=auth.password_matches, args=("", "")) for _ in range(20)]
    [t.start() for t in crowd], [t.join() for t in crowd]
    assert most[0] == 2


# ---------- Text that is slow to read ----------

N = 100_000
HOSTILE = ["1" + "a" * N + "1", "5" + " " * N + "x", "1" * N, "(" * N, "1 " + "-" * N, "1 x" + " " * N + "y", "T1:11" * (N // 5), ".0" * (N // 2) + "x"]


@pytest.mark.parametrize("text", HOSTILE, ids=range(len(HOSTILE)))
def test_hostile_text_is_read_quickly(text):
    start = time.monotonic()
    for kind in ("date", "number", "price", "quantity", "rating", "checkbox", "color", "tags"):
        csvfile.tidy(kind, text)
    transfer.match_choice(text, ["Paperback"])
    checklists.read(text)
    checklists.read("\n".join([text[:checklists.LONGEST_LINE]] * 600))   # the longest lines allowed, and as many as fit
    assert time.monotonic() - start < 5


def test_numbers_too_big_for_the_database(ann):
    for path in ("/items/", "/collections/", "/images/", "/shelves/"):
        assert ann.get(path + "9" * 30).status_code == 404


def test_the_longest_password_is_refused_before_it_is_checked():
    assert browser().post("/login", data={"username": "ann", "password": PASSWORD + "x" * 5000}).status_code == 401


def test_scripts_say_they_are_scripts():
    """Windows can have its own idea of what a .js file is, and browsers refuse one that says it's anything else."""
    import subprocess
    import sys
    code = """if True:
        import mimetypes
        for ending in ('.js', '.css', '.svg'):
            mimetypes.add_type('text/plain', ending)
        from app import main
        print(*(mimetypes.guess_type('a' + ending)[0] for ending in ('.js', '.css', '.svg')))"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.stdout.split() == ["text/javascript", "text/css", "image/svg+xml"], done.stderr
