"""Finds books in Open Library. Only this file talks to it.

Its rules (read 2026-12-27): no key, one request a second, remember answers, ask about many books in
one request rather than many, and no bulk copying.
It claims no rights over the facts. Covers belong to their publishers and carry no license, so
the app saves one, only for a book someone adds, and for the owner's private use.
"""
import json
import re
import threading
import time
import urllib.error
import urllib.parse

from app import config, coverart
from app.facts import LookupFailed

NAME = "Open Library"
ID = re.compile(r"OL[0-9]{1,12}M")   # an edition, not the book in general
SECONDS_APART = 1.1
REMEMBER_SECONDS = 3600

# What a field can be filled in from.
FACTS = {"author": "Author", "series": "Series", "genre": "Genre", "format": "Format", "isbn": "ISBN",
         "publisher": "Publisher", "year": "Year of this edition", "pages": "Pages", "subtitle": "Subtitle"}

# Subjects there are a jumble of topics, places and awards, so only these are used as a genre.
GENRES = {"fantasy": "Fantasy", "fantasy fiction": "Fantasy", "science fiction": "Sci-fi", "mystery": "Mystery",
          "mystery fiction": "Mystery", "detective and mystery stories": "Mystery", "horror": "Horror", "horror tales": "Horror",
          "horror fiction": "Horror", "thriller": "Thriller", "thrillers": "Thriller", "suspense fiction": "Thriller",
          "romance": "Romance", "love stories": "Romance", "romance fiction": "Romance", "historical fiction": "Historical fiction",
          "graphic novels": "Graphic novel", "comic books, strips, etc": "Comics", "poetry": "Poetry", "biography": "Biography",
          "biography & autobiography": "Biography", "autobiography": "Biography", "cooking": "Food", "cookbooks": "Food",
          "travel": "Travel", "history": "History", "philosophy": "Philosophy", "science": "Science", "nature": "Nature",
          "fiction": "Fiction"}

_turn = threading.Lock()
_last = 0.0
_answers: dict[str, tuple[float, dict]] = {}


def ready():
    return True


def _open(url, limit):
    return coverart._open(url, config.USER_AGENT, limit)   # the same people run both, and the same redirects are allowed


def _explained(work):
    try:
        return work()
    except urllib.error.HTTPError as error:
        raise LookupFailed("Open Library is busy. Try again in a minute." if error.code in (403, 429, 503)
                           else f"Open Library had a problem (error {error.code}). Try again later.") from None
    except (OSError, ValueError):
        raise LookupFailed("Couldn't reach Open Library. Try again later.") from None


def _remember(path, answer):
    while len(_answers) >= 200:
        _answers.pop(next(iter(_answers)), None)   # the oldest
    _answers[path] = (time.monotonic(), answer)


def _wait_for_turn():
    global _last
    with _turn:   # one at a time, a second apart
        time.sleep(max(0, _last + SECONDS_APART - time.monotonic()))
        _last = time.monotonic()


def _get(path, **params):
    """Returns the answer, or {} if there's nothing there."""
    path += f"?{urllib.parse.urlencode(params)}" if params else ""
    if path in _answers and time.monotonic() - _answers[path][0] < REMEMBER_SECONDS:
        return _answers[path][1]
    _wait_for_turn()

    def work():
        reply = _open(f"https://openlibrary.org{path}", 5_000_000)
        answer = json.loads(reply) if reply else {}
        if not isinstance(answer, dict):
            raise ValueError
        return answer
    answer = _explained(work)
    _remember(path, answer)
    return answer


def _text(value):
    """The text itself, or the first of a list of them."""
    if isinstance(value, list):
        value = value[0] if value else ""
    return value.strip() if isinstance(value, str) else ""


def _names(value):
    return ", ".join(v for v in value or [] if isinstance(v, str))


def _year(value):
    found = re.search(r"\b(1[4-9]|20)\d\d\b", _text(value))
    return found[0] if found else ""


def _format(value):
    """Everyone types this differently, so sort it into the choices the Books collection starts with."""
    text = _text(value).casefold()
    for word, name in (("mass market", "Mass market"), ("audio", "Audiobook"), ("mp3", "Audiobook"), ("ebook", "E-book"),
                       ("e-book", "E-book"), ("electronic", "E-book"), ("kindle", "E-book"), ("hard", "Hardcover"), ("paper", "Paperback")):
        if word in text:
            return name
    return _text(value)


def isbn13(text):
    """The 13-digit form of an ISBN. "" if it isn't one, or if a digit is wrong."""
    text = re.sub(r"[\s-]", "", text).upper()
    if re.fullmatch(r"[0-9]{9}[0-9X]", text):
        if sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(text)) % 11:
            return ""
        text = "978" + text[:9]
        return text + str(-sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(text)) % 10)
    if re.fullmatch(r"97[89][0-9]{10}", text) and not sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(text)) % 10:
        return text
    return ""


def _thumb(cover_id):
    return f"https://covers.openlibrary.org/b/id/{cover_id}-M.jpg" if isinstance(cover_id, int) and cover_id > 0 else ""


def search(words, by="", everything=False):
    digits = re.sub(r"[\s-]", "", words)
    if by == "isbn" or re.fullmatch(r"97[89][0-9]{10}|[0-9]{9}[0-9Xx]", digits):
        isbn = isbn13(digits)
        if not isbn:   # it would answer anyway, with some other book
            raise LookupFailed("That isn't a valid ISBN. Check for a wrong or missing digit.")
        return _by_isbn(isbn)
    words = " ".join(re.sub(r'[:"\\/\[\]{}()^~*?!]', " ", words).split())   # these mean something in its searches
    if not words:
        return []
    found = _get("/search.json", **{by if by in ("title", "author") else "q": words}, limit=20,
                 fields="key,author_name,cover_i,editions,editions.key,editions.title,editions.publish_date,"
                        "editions.publisher,editions.format,editions.cover_i").get("docs") or []
    results = []
    for book in found:
        edition = ((book.get("editions") or {}).get("docs") or [{}])[0]
        edition_id = _text(edition.get("key")).removeprefix("/books/")
        if ID.fullmatch(edition_id):
            results.append({"id": edition_id, "title": _text(edition.get("title")), "artist": _names(book.get("author_name")),
                            "year": _year(edition.get("publish_date")), "label": _text(edition.get("publisher")),
                            "format": _format(edition.get("format")), "picture": _thumb(edition.get("cover_i") or book.get("cover_i"))})
    return results


def _by_isbn(isbn):
    edition = _get(f"/isbn/{isbn}.json")
    edition_id = _text(edition.get("key")).removeprefix("/books/")
    listed = [isbn13(i) for i in (edition.get("isbn_13") or []) + (edition.get("isbn_10") or []) if isinstance(i, str)]
    if not ID.fullmatch(edition_id) or isbn not in listed:
        return []
    _remember(f"/books/{edition_id}.json", edition)
    book = details(edition_id)
    facts = book["facts"]
    return [{"id": edition_id, "title": book["title"], "artist": facts["author"], "year": facts["year"], "label": facts["publisher"],
             "format": facts["format"], "picture": book["picture"]}]


def editions(isbns):
    """Looks up many ISBNs in one request, as {ISBN: {"id", "cover"}}, or {ISBN: {}} if it isn't there.

    "cover" is what `picture` needs, or "". It's only ever that edition's own.
    """
    known = {i: _answers[f"isbn:{i}"][1] for i in isbns
             if f"isbn:{i}" in _answers and time.monotonic() - _answers[f"isbn:{i}"][0] < REMEMBER_SECONDS}
    if isbns[0] in known:   # the rest can wait until they're needed
        return known
    found = _get("/api/books", bibkeys=",".join(f"ISBN:{i}" for i in isbns), jscmd="details", format="json")
    for isbn in isbns:
        edition = (found.get(f"ISBN:{isbn}") or {}).get("details") or {}
        edition_id = _text(edition.get("key")).removeprefix("/books/")
        listed = [isbn13(i) for i in (edition.get("isbn_13") or []) + (edition.get("isbn_10") or []) if isinstance(i, str)]
        own = next((c for c in edition.get("covers") or [] if _thumb(c)), None)
        known[isbn] = {"id": edition_id, "cover": f"book/{own}" if own else ""} if ID.fullmatch(edition_id) and isbn in listed else {}
        _remember(f"isbn:{isbn}", known[isbn])
    return known


def details(edition_id):
    """One edition, as {"title", "picture", "cover", "facts"}. "cover" is what `cover` below needs."""
    e = _get(f"/books/{edition_id}.json")
    if not e.get("title"):
        raise LookupFailed("Open Library doesn't have that book.")
    # Names and subjects belong to the book in general, which a search gives in one go.
    book = (_get("/search.json", q=f"edition_key:{edition_id}", limit=1, fields="author_name,subject,cover_i").get("docs") or [{}])[0]
    genres = [GENRES[s.casefold()] for s in book.get("subject") or [] if isinstance(s, str) and s.casefold() in GENRES]
    genre = next((g for g in genres if g != "Fiction"), genres[0] if genres else "")   # the vague one only if there's no other
    isbn = next((i for i in (e.get("isbn_13") or []) + (e.get("isbn_10") or []) if isinstance(i, str)), "")
    own = next((c for c in e.get("covers") or [] if _thumb(c)), None)   # it uses -1 for "removed"
    other = book.get("cover_i") if _thumb(book.get("cover_i")) else None
    return {
        "title": _text(e["title"]),
        "picture": _thumb(own or other),
        "cover": f"book/{own}" if own else f"book-other/{other}" if other else "",
        "facts": {"author": _names(book.get("author_name")), "series": _text(e.get("series")), "genre": genre,
                  "format": _format(e.get("physical_format")), "isbn": isbn, "publisher": _text(e.get("publishers")),
                  "year": _year(e.get("publish_date")), "pages": str(e.get("number_of_pages") or ""), "subtitle": _text(e.get("subtitle"))}}


def as_edition(book, isbn):
    """Changes what `details` gave to suit your own edition, when only a different one could be found."""
    if isbn == isbn13(book["facts"]["isbn"]):
        return book
    unknown = dict.fromkeys(("format", "publisher", "year", "pages"), "")
    return {**book, "cover": book["cover"].replace("book/", "book-other/"), "facts": {**book["facts"], **unknown, "isbn": isbn}}


def is_place(place):
    return bool(re.fullmatch(r"book(-other)?/[0-9]{1,12}", place))


def other_edition(place):
    return place.startswith("book-other/")


def picture(place):
    """The cover as the bytes of an image file, or None if it's gone."""
    number = place.rpartition("/")[2]
    url = f"https://covers.openlibrary.org/b/id/{number}-L.jpg?default=false"
    _wait_for_turn()
    return _explained(lambda: _open(url, config.MAX_UPLOAD_MB * 1024 * 1024 + 1))


def cover(place):
    if data := picture(place):
        return data
    raise LookupFailed("Open Library doesn't have that cover any more.")
