import io
import json
import urllib.error
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from app import openlibrary
from conftest import add, new_collection, rows

HAS, BARE, ABSENT = "9780306406157", "9780804429573", "9781335534637"


class Library:
    def __init__(self):
        self.asked, self.error, self.gone, self.data = [], None, False, None
        self.books = {HAS: {"key": "/books/OL11M", "covers": [-1, 777], "isbn_13": [HAS]},
                      BARE: {"key": "/books/OL12M", "isbn_10": ["080442957X"]}}

    def open(self, url, limit):
        self.asked.append(url)
        if self.error:
            raise self.error
        parts = urlsplit(url)
        if parts.hostname == "covers.openlibrary.org":
            file = io.BytesIO()
            Image.new("RGB", (300, 450), "teal").save(file, "JPEG")
            return None if self.gone else self.data or file.getvalue()
        assert parts.path == "/api/books"
        keys = parse_qs(parts.query)["bibkeys"][0].split(",")
        return json.dumps({k: {"details": self.books[k[5:]]} for k in keys if k[5:] in self.books}).encode()


@pytest.fixture(autouse=True)
def library(monkeypatch):
    fake = Library()
    monkeypatch.setattr(openlibrary, "_open", fake.open)
    monkeypatch.setattr(openlibrary, "SECONDS_APART", 0)
    openlibrary._answers.clear()
    return fake


def ask(client, collection, after=0):
    return client.post(f"/collections/{collection}/book-covers", data={"after": after}).json()


def test_the_whole_run(ann, library):
    collection, f = new_collection(ann)
    isbn = f["ISBN"]
    first = add(ann, collection, title="Has", **{isbn: "0-306-40615-2"})
    bare = add(ann, collection, title="Bare", **{isbn: BARE})
    absent = add(ann, collection, title="Absent", **{isbn: ABSENT})
    add(ann, collection, title="Wrong", **{isbn: "9780306406158"})
    add(ann, collection, title="None")
    add(ann, collection, title="Linked", source_id="OL99M", **{isbn: HAS})   # added by lookup, where the cover was a choice
    page = ann.get(f"/collections/{collection}/csv").text
    assert "3 books have an ISBN but no picture" in page and "covers.js" in page

    assert ask(ann, collection) == {"item": first, "title": "Has", "left": 2, "added": True}
    assert "no picture of your edition" in ask(ann, collection, first)["message"]
    assert "doesn't have this ISBN" in ask(ann, collection, bare)["message"]
    assert ask(ann, collection, absent) == {"finished": True}
    assert len(library.asked) == 2   # one question for all three, and one picture
    assert rows("SELECT item_id, kind, source FROM images") == [{"item_id": first, "kind": "cover", "source": "Open Library"}]
    assert [r["source_id"] for r in rows("SELECT source_id FROM items ORDER BY id LIMIT 3")] == ["OL11M", "OL12M", None]
    assert "Look for a cover" in ann.get(f"/items/{bare}").text
    assert "1 book has an ISBN" in ann.get(f"/collections/{collection}/csv").text


def test_your_own_photo_is_left_alone(ann, library):
    collection, f = new_collection(ann)
    item = add(ann, collection, title="Mine", **{f["ISBN"]: HAS})
    file = io.BytesIO()
    Image.new("RGB", (30, 45)).save(file, "PNG")
    ann.post(f"/items/{item}/photos", files={"photos": ("a.png", file.getvalue())}, data={"kind": "photo"})
    assert ask(ann, collection) == {"finished": True} and library.asked == []
    assert "Get covers" not in ann.get(f"/collections/{collection}/csv").text


@pytest.mark.parametrize("error", [TimeoutError(), urllib.error.HTTPError("u", 403, "", {}, None)])
def test_a_busy_library_can_be_tried_again(ann, library, error):
    collection, f = new_collection(ann)
    add(ann, collection, title="Has", **{f["ISBN"]: HAS})
    library.error = error
    assert "Open Library" in ask(ann, collection)["problem"]
    library.error = None
    assert openlibrary.editions([HAS])[HAS]["cover"] == "book/777"
    library.error = error   # this time at the picture
    assert "problem" in ask(ann, collection) and rows("SELECT source_id FROM items") == [{"source_id": None}]
    library.error = None
    assert ask(ann, collection)["added"]


@pytest.mark.parametrize("gone, data", [(True, None), (False, b"not a picture")])
def test_a_picture_that_cannot_be_used(ann, library, gone, data):
    library.gone, library.data = gone, data
    collection, f = new_collection(ann)
    add(ann, collection, title="Has", **{f["ISBN"]: HAS})
    assert "no picture" in ask(ann, collection)["message"] and rows("SELECT * FROM images") == []
    assert ask(ann, collection) == {"finished": True}


def test_an_answer_about_another_book_is_ignored(ann, library):
    library.books[HAS]["isbn_13"] = [ABSENT]
    collection, f = new_collection(ann)
    add(ann, collection, title="Has", **{f["ISBN"]: HAS})
    assert "doesn't have" in ask(ann, collection)["message"] and rows("SELECT * FROM images") == []


def test_only_the_owner_and_only_books(ann, ben, library):
    collection, f = new_collection(ann)
    add(ann, collection, title="Has", **{f["ISBN"]: HAS})
    assert ben.post(f"/collections/{collection}/book-covers", data={"after": 0}).status_code == 404
    assert ann.post(f"/collections/{collection}/book-covers", data={"after": "x"}).status_code == 400
    pens, _ = new_collection(ann, "4-inks")
    assert ask(ann, pens) == {"finished": True} and library.asked == []


def test_long_lists_are_asked_about_fifty_at_a_time(ann, library):
    collection, f = new_collection(ann)
    isbns = [openlibrary.isbn13(f"{n:09d}{c}") for n in range(60) for c in "0123456789X" if openlibrary.isbn13(f"{n:09d}{c}")]
    for isbn in isbns:
        add(ann, collection, title=isbn, **{f["ISBN"]: isbn})
    after = 0
    while not (reply := ask(ann, collection, after)).get("finished"):
        after = reply["item"]
    assert len(isbns) == 60 and len(library.asked) == 2
