"""Reading barcodes from pictures, and what happens next. The pictures are drawn here, then spoiled the way a phone's might be."""
import io
import random

import pytest
import zxingcpp
from PIL import Image, ImageFilter

from app import barcodes, config
from conftest import new_collection, rows

ISBN, RECORD, SHOP = "9780306406157", "075678164217", "071234567899"


def check(digits):
    """Adds a correct last digit to a US barcode."""
    return digits + str(-sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(digits)) % 10)


RECORD, SHOP = check(RECORD[:11]), check(SHOP[:11])


def photo(code, spoil=lambda p: p, kind="JPEG", **save):
    bars = zxingcpp.create_barcode(code, zxingcpp.BarcodeFormat.EAN13 if len(code) == 13 else zxingcpp.BarcodeFormat.UPCA)
    page = Image.new("L", (1280, 720), 200)
    bars = Image.fromarray(bars.to_image(scale=4))
    page.paste(bars, ((1280 - bars.width) // 2, (720 - bars.height) // 2))
    data = io.BytesIO()
    spoil(page).convert("RGB").save(data, kind, **save)
    return data.getvalue()


def speckled(page):
    noise = random.Random(3)
    return Image.frombytes("L", page.size, bytes(max(0, min(255, p + noise.randint(-35, 35))) for p in page.tobytes()))


@pytest.mark.parametrize("spoil", [lambda p: p, lambda p: p.rotate(12, fillcolor=200), lambda p: p.rotate(90, expand=True), lambda p: p.rotate(180),
                                   lambda p: p.filter(ImageFilter.GaussianBlur(1.6)), speckled, lambda p: p.point(lambda v: 70 + v // 5), lambda p: p.resize((640, 360))],
                         ids=["plain", "tilted", "sideways", "upside down", "blurred", "speckled", "dim", "small"])
@pytest.mark.parametrize("code", [ISBN, RECORD])
def test_reading_a_picture(code, spoil):
    assert barcodes.read(photo(code, spoil, quality=60)) == [code]


def test_pictures_without_one():
    data = io.BytesIO()
    Image.new("RGB", (900, 600), "white").save(data, "PNG")
    assert barcodes.read(data.getvalue()) == []


def scan(client, collection, data, **more):
    return client.post(f"/collections/{collection}/scan", data=more, files={"photo": ("a.jpg", data)})


def test_a_photo_leads_to_the_lookup(ann):
    books, _ = new_collection(ann)
    records, _ = new_collection(ann, "2-records")
    assert scan(ann, books, photo(ISBN)).headers["location"] == f"/collections/{books}/lookup?q={ISBN}&by=isbn&wanted=0"
    assert scan(ann, records, photo(RECORD), wanted="1").headers["location"] == f"/collections/{records}/lookup?q={RECORD}&by=barcode&wanted=1"
    assert rows("SELECT * FROM images") == [] and list(config.IMAGE_DIR.iterdir()) == []   # nothing is kept


def test_the_live_camera_gets_short_answers(ann):
    books, _ = new_collection(ann)
    assert scan(ann, books, photo(ISBN), live="1").json() == {"go": f"/collections/{books}/lookup?q={ISBN}&by=isbn&wanted=0", "problem": ""}
    blank = io.BytesIO()
    Image.new("L", (640, 360)).save(blank, "JPEG")
    assert scan(ann, books, blank.getvalue(), live="1").json() == {"go": "", "problem": ""}
    assert "starts with 978" in scan(ann, books, photo(SHOP), live="1").json()["problem"]


def test_problems_are_explained(ann, monkeypatch):
    books, _ = new_collection(ann)
    assert "starts with 978" in scan(ann, books, photo(SHOP)).text
    assert "a photo this app can read" in scan(ann, books, b"not a photo").text
    assert "find a barcode" in ann.post(f"/collections/{books}/scan").text
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 0)
    assert "over 0 MB" in scan(ann, books, photo(ISBN)).text


def test_only_where_there_is_a_lookup(ann):
    pens, _ = new_collection(ann, "3-pens")
    assert ann.get(f"/collections/{pens}/scan").status_code == scan(ann, pens, photo(ISBN)).status_code == 404
    books, _ = new_collection(ann)
    assert f"/collections/{books}/scan" in ann.get(f"/collections/{books}/lookup").text and ann.get(f"/collections/{books}/scan").status_code == 200
