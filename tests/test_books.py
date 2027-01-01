import io
import json
import sqlite3
import urllib.error
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from app import config, coverart, db, discogs, openlibrary
from conftest import add, new_collection, rows

# Laid out like real replies seen on 2026-12-27, with made-up books.
ISBN = "9780306406157"
EDITION = {"key": "/books/OL11M", "title": "The Salt Orbit", "subtitle": "A Novel", "publishers": ["Tidewake Press"], "publish_date": "June 4, 2012",
           "covers": [-1, 777], "isbn_10": ["0306406152"], "isbn_13": [ISBN], "physical_format": "Mass Market Paperback",
           "number_of_pages": 300, "series": ["Tidewake"], "works": [{"key": "/works/OL1W"}]}
WORK = {"key": "/works/OL1W", "author_name": ["Imra Vell", "Lo Marsh"], "subject": ["Arkenstone", "Fiction", "Fantasy fiction", "Horror"], "cover_i": 888}
FOUND = {**WORK, "editions": {"docs": [{"key": "/books/OL11M", "title": "The Salt Orbit", "publisher": ["Tidewake Press"], "publish_date": ["2012"],
                                        "format": ["paperback"], "cover_i": 777}]}}


class Library:
    def __init__(self):
        self.asked, self.error, self.edition = [], None, dict(EDITION)

    def open(self, url, limit):
        self.asked.append(url)
        if self.error:
            raise self.error
        parts = urlsplit(url)
        if parts.hostname == "covers.openlibrary.org":
            file = io.BytesIO()
            Image.new("RGB", (300, 450), "teal").save(file, "JPEG")
            return file.getvalue()
        if parts.path == "/search.json":
            asked = parse_qs(parts.query)
            odd = [{"key": "/works/OL2W"}, {"editions": {"docs": [{"key": "/books/../x", "title": "Odd"}]}}]
            return json.dumps({"docs": [WORK] if asked.get("q", [""])[0].startswith("edition_key:") else [FOUND, *odd]}).encode()
        if parts.path in (f"/isbn/{ISBN}.json", "/books/OL11M.json"):
            return json.dumps(self.edition).encode()
        return None


@pytest.fixture(autouse=True)
def library(monkeypatch):
    fake = Library()
    monkeypatch.setattr(openlibrary, "_open", fake.open)
    monkeypatch.setattr(openlibrary, "SECONDS_APART", 0)
    openlibrary._answers.clear()
    return fake


@pytest.mark.parametrize("words", [ISBN, "978-0-306-40615-7", "0-306-40615-2"])
def test_find_review_and_add(ann, library, words):
    collection, f = new_collection(ann)
    page = ann.get(f"/collections/{collection}/lookup?q={words}").text
    assert "Imra Vell, Lo Marsh, 2012, Tidewake Press" in page and "1 match." in page
    form = ann.get(f"/collections/{collection}/items/new?release=OL11M").text
    for value in ("The Salt Orbit", "Imra Vell, Lo Marsh", "Tidewake", "Fantasy", ISBN):
        assert f'value="{value}"' in form
    assert "<option selected>Mass market</option>" in form and 'name="cover" value="book/777" checked' in form
    assert len(library.asked) == 2 and rows("SELECT * FROM items") == []   # the form reuses the answers

    item = add(ann, collection, title="The Salt Orbit", source_id="OL11M", cover="book/777", **{f["Author"]: "My spelling"})
    page = ann.get(f"/items/{item}").text
    assert "https://openlibrary.org/books/OL11M" in page and "Cover, from Open Library<" in page and "trademark" not in page
    assert library.asked[-1] == "https://covers.openlibrary.org/b/id/777-L.jpg?default=false"
    assert "You have this one" in ann.get(f"/collections/{collection}/lookup?q={ISBN}").text


def test_searching_by_words(ann, library):
    collection, _ = new_collection(ann)
    page = ann.get(f"/collections/{collection}/lookup?q=salt: orbit&by=title").text
    assert "The Salt Orbit" in page and "Odd" not in page and "covers.openlibrary.org/b/id/777-M.jpg" in page
    assert parse_qs(urlsplit(library.asked[-1]).query)["title"] == ["salt orbit"]
    openlibrary.search("vell", "author")
    assert parse_qs(urlsplit(library.asked[-1]).query)["author"] == ["vell"]
    assert openlibrary.search("::") == []


def test_wrong_isbns(ann, library):
    collection, _ = new_collection(ann)
    for bad in ("9780306406158", "0306406153"):
        assert "valid ISBN" in ann.get(f"/collections/{collection}/lookup?q={bad}").text
    assert library.asked == []
    assert openlibrary.isbn13("080442957X") == "9780804429573"
    assert openlibrary.search("9780804429573") == []          # not there
    library.edition["isbn_13"] = library.edition["isbn_10"] = []
    assert openlibrary.search(ISBN) == []                     # it answered with some other book


def test_another_editions_cover_needs_an_ok(ann, library):
    library.edition["covers"] = None
    collection, _ = new_collection(ann)
    form = ann.get(f"/collections/{collection}/items/new?release=OL11M").text
    assert 'name="cover" value="book-other/888">' in form and "another edition" in form
    item = add(ann, collection, title="Later", source_id="OL11M")
    offer = ann.post(f"/items/{item}/find-cover")
    assert 'value="book-other/888"' in offer.text and rows("SELECT * FROM images") == []
    assert ann.post(f"/items/{item}/find-cover", data={"cover": "book-other/888"}).status_code == 303
    assert rows("SELECT source FROM images") == [{"source": "Open Library (another edition)"}]


@pytest.mark.parametrize("error", [TimeoutError(), urllib.error.HTTPError("u", 429, "", {}, None), json.JSONDecodeError("", "", 0)])
def test_typing_it_in_works_when_open_library_does_not(ann, library, error):
    library.error = error
    collection, _ = new_collection(ann)
    assert "type it in" in ann.get(f"/collections/{collection}/lookup?q=salt").text
    assert "type the details in" in ann.get(f"/collections/{collection}/items/new?release=OL11M").text
    reply = ann.post(f"/collections/{collection}/items", data={"title": "Kept", "source_id": "OL11M", "cover": "book/777"})
    assert "Saved, but without a cover" in reply.text and len(rows("SELECT * FROM items")) == 1


def test_a_mistake_in_the_form_keeps_the_cover(ann):
    collection, _ = new_collection(ann)
    reply = ann.post(f"/collections/{collection}/items", data={"title": "A", "price": "x", "source_id": "OL11M", "cover": "book/777"})
    assert reply.status_code == 422 and 'name="cover" value="book/777" checked' in reply.text


def test_books_and_records_stay_apart(ann, monkeypatch):
    monkeypatch.setattr(discogs, "_fetch", lambda *a: pytest.fail("asked Discogs about a book"))
    books, _ = new_collection(ann)
    assert ann.get(f"/collections/{books}/wants").status_code == 404
    assert ann.get(f"/collections/{books}/cover?release=101").json() == {}
    assert ann.get(f"/collections/{books}/items/new?release=101").status_code == 200
    assert rows("SELECT source_id FROM items WHERE id = ?", add(ann, books, title="A", source_id="101"))[0]["source_id"] is None
    settings = ann.get(f"/collections/{books}/settings").text
    assert "Fill in from Open Library" in settings and "Catalog number" not in settings


@pytest.mark.parametrize("typed, choice", [("Hardcover", "Hardcover"), ("hardback", "Hardcover"), ("Paperback", "Paperback"), ("Mass Market Paperback", "Mass market"),
                                           ("Kindle Edition", "E-book"), ("Audio CD", "Audiobook"), ("Board book", "Board book"), (None, "")])
def test_formats(typed, choice):
    assert openlibrary._format(typed) == choice


def test_empty_editions(library):
    library.edition = {"title": "Bare"}
    assert openlibrary.details("OL11M")["facts"]["isbn"] == ""


def test_open_library_redirects_are_allowed():
    import urllib.request
    for url in ("https://openlibrary.org/books/OL11M.json", "https://ia800100.us.archive.org/view_archive.php"):
        assert coverart._ArchiveOnly().redirect_request(urllib.request.Request("https://openlibrary.org/x"), None, 302, "", {}, url).full_url == url


def test_upgrading_turns_it_on_and_keeps_records(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "old.db")
    old = sqlite3.connect(config.DB_FILE)
    old.executescript(";".join(m.read_text("utf-8") for m in db.MIGRATIONS[:3]) + """;
        INSERT INTO users (username, display_name, password_hash, role) VALUES ('a', 'A', 'x', 'admin');
        INSERT INTO collections (owner_id, name, title_label, lookup) VALUES (1, 'Vinyl', 'Album', 'discogs'), (1, 'Books', 'Title', NULL), (1, 'Pens', 'Name', NULL);
        INSERT INTO fields (collection_id, label, type, position, lookup_key) VALUES (1, 'Genre', 'text', 1, 'style'), (2, 'Author', 'text', 1, NULL),
            (2, 'ISBN', 'text', 2, NULL), (2, 'Mine', 'text', 3, NULL), (3, 'Genre', 'text', 1, NULL);
        INSERT INTO items (collection_id, title) VALUES (1, 'Kept');
        PRAGMA user_version = 3;""")
    old.close()
    db.migrate()
    assert [r["lookup"] for r in rows("SELECT lookup FROM collections ORDER BY id")] == ["discogs", "openlibrary", None]
    assert [r["lookup_key"] for r in rows("SELECT lookup_key FROM fields ORDER BY id")] == ["style", "author", "isbn", None, None]
    assert len(rows("SELECT * FROM items")) == 1 and rows("PRAGMA foreign_key_check") == []


def test_an_isbn_it_does_not_have_is_kept(ann, library):
    mine = "9781335534637"
    collection, f = new_collection(ann)
    page = ann.get(f"/collections/{collection}/lookup?q={mine}").text
    assert "have ISBN 9781335534637" in page and f'name="isbn" value="{mine}"' in page and "No matches" not in page
    page = ann.get(f"/collections/{collection}/lookup?q=salt+orbit&isbn={mine}").text
    assert f"items/new?release=OL11M&amp;isbn={mine}" in page
    form = ann.get(f"/collections/{collection}/items/new?release=OL11M&isbn={mine}").text
    assert f'value="{mine}"' in form and ISBN not in form and "Imra Vell" in form
    assert "<option selected>" not in form                       # the format may differ
    assert 'name="cover" value="book-other/777">' in form        # and so may the cover
    assert f'value="{mine}"' in ann.get(f"/collections/{collection}/items/new?isbn={mine}").text   # typing it in
    same = ann.get(f"/collections/{collection}/items/new?release=OL11M&isbn=0306406152").text
    assert "<option selected>Mass market</option>" in same and 'value="book/777" checked' in same
    assert "Keeping" not in ann.get(f"/collections/{collection}/lookup?q={ISBN}&isbn={mine}").text
    assert "<script>" not in ann.get(f"/collections/{collection}/lookup?q=a&isbn=<script>").text.replace('<script src', '')
