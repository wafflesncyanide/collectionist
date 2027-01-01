import io
import json
import time
from types import SimpleNamespace

import pytest
from PIL import Image

from conftest import add, new_collection, rows, titles
from app import config, images


def test_values_are_checked_and_kept(ann):
    collection, fields = new_collection(ann, "4-inks")
    good = {"title": "Tide", "price": "$1,012.50", "quantity": "2", "acquired": "2026-01-31", "tags": "Blue, blue, wet",
            fields["Brand"]: "Quillmere", fields["Color"]: "#1f4e79", fields["Percent left"]: "80", fields["Shimmer"]: "1"}
    item = rows("SELECT * FROM items WHERE id = ?", add(ann, collection, **good))[0]
    assert (item["price_cents"], item["quantity"], item["acquired"]) == (101250, 2, "2026-01-31")
    assert set(json.loads(item["custom"]).values()) == {"Quillmere", "#1f4e79", 80, True, False}
    assert len(rows("SELECT * FROM tags")) == 2
    assert ann.get(f"/items/{item['id']}/edit").text.count('value="1012.50"') == 1

    for name, value in {"title": "", "price": "lots", "quantity": "-1", "acquired": "soon", fields["Color"]: "red;}",
                        fields["Percent left"]: "nan", fields["Rating"]: "6", fields["Bottle or sample"]: "Bucket"}.items():
        reply = ann.post(f"/collections/{collection}/items", data={**good, name: value})
        assert reply.status_code == 422 and "aria-invalid" in reply.text, name
    assert len(rows("SELECT * FROM items")) == 1


def test_links_must_be_web_addresses(ann):
    collection, _ = new_collection(ann, "6-blank")
    ann.post(f"/collections/{collection}/fields", data={"label": "Site", "type": "link"})
    name = f"f{rows('SELECT id FROM fields')[0]['id']}"
    assert ann.post(f"/collections/{collection}/items", data={"title": "A", name: "javascript:alert(1)"}).status_code == 422
    add(ann, collection, title="A", **{name: "https://example.com/a"})


def test_typed_html_is_shown_as_text(ann):
    collection, fields = new_collection(ann)
    bad = "<script>alert(1)</script>"
    item = add(ann, collection, title=bad, notes=bad, tags=bad, **{fields["Author"]: bad})
    for address in (f"/items/{item}", f"/items/{item}/edit", f"/collections/{collection}", f"/collections/{collection}?view=list&q={bad}"):
        assert "<script>alert" not in ann.get(address).text
    assert "<script>alert" not in ann.get(f"/collections/{collection}/pick").json()["pick"]["cover"]


def test_search_sort_and_filter(ann):
    collection, f = new_collection(ann)
    status, rating, author, genre = f["Read status"], f["Rating"], f["Author"], f["Genre"]
    add(ann, collection, title="Éclair", price="5", tags="food", **{author: "Zed", status: "Finished", rating: "3", genre: "Food"})
    add(ann, collection, title="apple", price="20", notes="Signed copy", **{author: "Amy", status: "Unread", rating: "5"})
    add(ann, collection, title="Beta", acquired="2026-05-01", **{author: "Moe", status: "Reading", genre: "Sci-fi"})
    show = lambda query="": titles(ann, collection, query)

    assert show() == ["apple", "Beta", "Éclair"]                       # by author
    assert show("sort=title&dir=down") == ["Éclair", "Beta", "apple"]
    assert show(f"sort={status}") == ["apple", "Beta", "Éclair"]       # Unread, Reading, Finished
    assert show(f"sort={rating}") == ["apple", "Éclair", "Beta"]       # best first, blank last
    assert show(f"sort={rating}&dir=up") == ["Éclair", "apple", "Beta"]
    assert show("sort=price") == ["Éclair", "apple", "Beta"]
    assert show("sort=f999;DROP TABLE items") == show()
    assert show("q=éCLAIR") == show("q=zed") == show("q=food") == ["Éclair"]
    assert show("q=signed") == ["apple"]
    assert show("q=%25") == []                                         # % isn't a wildcard
    assert show(f"{status}=Unread&{status}=Reading") == ["apple", "Beta"]
    assert show(f"{rating}=__blank") == ["Beta"]
    assert show("price_min=6") == ["apple"]
    assert show("price_min=junk") == show()
    assert show("acquired_min=2026-01-01&acquired_max=2026-12-31") == ["Beta"]
    assert show(f"tag={rows('SELECT id FROM tags')[0]['id']}") == ["Éclair"]
    assert show(f"{genre}=sci&{status}=Reading") == ["Beta"]


def test_shade_and_checkbox(ann):
    collection, f = new_collection(ann, "4-inks")
    for title, color, shimmer in [("Gray", "#808080", ""), ("Blue", "#2457c5", "1"), ("Red", "#b3202e", ""), ("Green", "#3f7d3a", "")]:
        add(ann, collection, title=title, **{f["Color"]: color, f["Shimmer"]: shimmer})
    assert titles(ann, collection, f"sort={f['Color']}") == ["Red", "Green", "Blue", "Gray"]
    assert titles(ann, collection, f"{f['Shimmer']}=yes") == ["Blue"]
    assert len(titles(ann, collection, f"{f['Shimmer']}=no")) == 3


def test_pages(ann, monkeypatch):
    monkeypatch.setattr(config, "PAGE_SIZE", 2)
    collection, _ = new_collection(ann)
    for n in range(5):
        add(ann, collection, title=f"Book {n}")
    assert titles(ann, collection, "page=3") == titles(ann, collection, "page=99") == ["Book 4"]
    assert titles(ann, collection, "page=x") == ["Book 0", "Book 1"]


def photo(kind="JPEG", **extra):
    file = io.BytesIO()
    Image.new("RGB", (3000, 1000), "red").save(file, kind, **extra)
    return file.getvalue()


def test_photos_lose_their_location(ann):
    collection, _ = new_collection(ann)
    item = add(ann, collection, title="A")
    exif = Image.Exif()
    exif[0x0112] = 6                                     # "turn me upright"
    exif[0x8825] = {1: "N", 2: (41.0, 24.0, 12.2)}       # GPS position
    data = photo(exif=exif, comment=b"secret note")
    assert Image.open(io.BytesIO(data)).getexif().get_ifd(0x8825)
    heic = io.BytesIO()
    Image.new("RGB", (64, 64), "blue").save(heic, "HEIF")
    files = [("photos", ("a.jpg", data)), ("photos", ("b.heic", heic.getvalue()))]
    assert ann.post(f"/items/{item}/photos", files=files, data={"kind": "front"}).status_code == 303
    saved = sorted(config.IMAGE_DIR.iterdir())
    assert len(saved) == 4
    for file in saved:
        with Image.open(file) as image:
            assert not image.getexif() and "comment" not in image.info and image.format == "JPEG"
    first, second = [r["id"] for r in rows("SELECT id FROM images ORDER BY position")]
    size = Image.open(io.BytesIO(ann.get(f"/images/{first}").content)).size
    assert size[1] == 2000 and size[0] < size[1]         # shrunk and turned upright

    assert f"/images/{first}?size=small" in ann.get(f"/collections/{collection}").text
    ann.post(f"/images/{second}/first")
    assert f"/images/{second}?size=small" in ann.get(f"/collections/{collection}").text
    ann.post(f"/images/{first}/delete")
    assert len(list(config.IMAGE_DIR.iterdir())) == 2
    ann.post(f"/items/{item}/delete")
    assert list(config.IMAGE_DIR.iterdir()) == [] and rows("SELECT * FROM images") == []


def test_files_that_are_not_photos(ann, monkeypatch):
    collection, _ = new_collection(ann)
    reply = ann.post(f"/collections/{collection}/items", data={"title": "Kept"}, files={"photos": ("x.jpg", b"<svg onload=x>")})
    assert "Saved, but without this photo" in reply.text
    assert [r["title"] for r in rows("SELECT title FROM items")] == ["Kept"]
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 0)
    item = rows("SELECT id FROM items")[0]["id"]
    assert "over 0 MB" in ann.post(f"/items/{item}/photos", files={"photos": ("x.jpg", photo())}).text
    assert list(config.IMAGE_DIR.iterdir()) == []


def test_pick_uses_the_filter_and_can_be_undone(ann):
    collection, f = new_collection(ann)
    status = f["Read status"]
    for n in range(4):
        add(ann, collection, title=f"Unread {n}", **{status: "Unread"})
    add(ann, collection, title="Done", **{status: "Finished"})
    last = 0
    for _ in range(25):
        answer = ann.get(f"/collections/{collection}/pick?{status}=Unread&skip={last}").json()
        assert answer["total"] == 4 and answer["pick"]["title"] != "Done" and answer["pick"]["id"] != last
        last = answer["pick"]["id"]
    done = ann.post(f"/items/{last}/pick").json()
    assert "Reading" in done["message"] and "Started on" in ann.get(f"/items/{last}").text
    assert ann.get(f"/collections/{collection}/pick?{status}=Unread").json()["total"] == 3
    ann.post(f"/activity/{done['activity']}/undo")
    assert ann.get(f"/collections/{collection}/pick?{status}=Unread").json()["total"] == 4
    assert rows("SELECT * FROM activity") == []
    assert ann.get(f"/collections/{collection}/pick?q=nothing").status_code == 404


def test_deleting_a_photo_that_is_being_shown(ann, monkeypatch):
    """Windows refuses at first."""
    item = add(ann, new_collection(ann)[0], title="A")
    for _ in range(2):
        ann.post(f"/items/{item}/photos", files=[("photos", ("a.jpg", photo()))], data={"kind": "front"})
    real, tries = config.Path.unlink, []

    def busy(file, missing_ok=False):
        tries.append(file)
        if len(tries) < 4 or stuck:
            raise PermissionError("in use")
        real(file, missing_ok=missing_ok)
    monkeypatch.setattr(config.Path, "unlink", busy)
    monkeypatch.setattr(images, "time", SimpleNamespace(sleep=lambda seconds: None))
    monkeypatch.setattr(images, "os", SimpleNamespace(name="nt"))
    stuck = False
    assert ann.post("/images/1/delete").status_code == 303 and len(list(config.IMAGE_DIR.iterdir())) == 2
    stuck = True
    assert ann.post("/images/2/delete").status_code == 303 and rows("SELECT * FROM images") == []


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="Windows can't change its time zone for one program")
def test_moments_show_the_local_day(monkeypatch):
    from app.pages import nice_date
    monkeypatch.setenv("TZ", "America/Chicago")
    time.tzset()
    assert nice_date("2026-12-27 03:00:00") == "26 Dec 2026"   # 9 pm the evening before
    assert nice_date("2026-12-27") == "27 Dec 2026"            # a plain date never shifts
    monkeypatch.undo()
    time.tzset()
