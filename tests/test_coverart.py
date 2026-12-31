import io
import json
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlsplit

import fake_discogs
import pytest
from PIL import Image

from app import config, coverart, discogs
from conftest import add, new_collection, rows

LINKED, BY_BARCODE = "release/11111111-1111-1111-1111-111111111111", "release/22222222-2222-2222-2222-222222222222"
ALBUM, SINGLE, WRONG = (f"release-group/{n * 8}-{n * 4}-{n * 4}-{n * 4}-{n * 12}" for n in "345")
CREDIT = [{"name": "Coin Return", "joinphrase": " and "}, {"name": "Lola"}]
GROUPS = [{"id": WRONG[14:], "title": "Neon Laundromat Live", "primary-type": "Album", "artist-credit": CREDIT},
          {"id": WRONG[14:], "title": "Neon Laundromat", "primary-type": "Album", "artist-credit": [{"name": "Someone Else"}]},
          {"id": SINGLE[14:], "title": "Neon Laundromat", "primary-type": "Single", "artist-credit": CREDIT},
          {"id": ALBUM[14:], "title": "The Neon Laundromat!", "primary-type": "Album", "artist-credit": CREDIT}]


def record(barcode="", artist="Coin Return & Lola", title="Neon Laundromat"):
    return {"title": title, "facts": {"barcode": barcode, "artist": artist}}


def jpeg():
    file = io.BytesIO()
    Image.new("RGB", (600, 600), "purple").save(file, "JPEG")
    return file.getvalue()


class Archive:
    """Stands in for both sites, and records what was asked."""
    def __init__(self):
        self.asked, self.covers, self.error = [], {LINKED, BY_BARCODE}, None

    def open(self, url, user_agent, limit):
        self.asked.append((url, user_agent))
        if self.error:
            raise self.error
        if "/ws/2/url" in url:
            return json.dumps({"relations": [{"release": {"id": LINKED[8:]}}, {"release": {"id": "../odd"}}, {}]}).encode()
        if "/ws/2/release-group" in url:
            return json.dumps({"release-groups": GROUPS}).encode()
        if "/ws/2/release" in url:
            return json.dumps({"releases": [{"id": BY_BARCODE[8:]}]}).encode()
        return jpeg() if urlsplit(url).path[1:].rpartition("/")[0] in self.covers else None


@pytest.fixture(autouse=True)
def archive(monkeypatch):
    fake = Archive()
    monkeypatch.setattr(config, "MUSICBRAINZ_CONTACT", "me@example.com")
    monkeypatch.setattr(config, "DISCOGS_TOKEN", "secret-token")
    monkeypatch.setattr(discogs, "_fetch", fake_discogs.fetch)
    monkeypatch.setattr(coverart, "_open", fake.open)
    monkeypatch.setattr(coverart, "SECONDS_APART", 0)
    monkeypatch.setattr(coverart.time, "sleep", lambda seconds: None)
    coverart._answers.clear()
    discogs._cache.clear()
    discogs._calls.clear()
    return fake


def test_find_then_save(ann, archive):
    collection, _ = new_collection(ann, "2-records")
    assert "Looking for a cover" in ann.get(f"/collections/{collection}/items/new?release=101").text
    assert archive.asked == []   # the form itself never waits for the archive
    found = ann.get(f"/collections/{collection}/cover?release=101").json()
    assert found["place"] == LINKED and not found["other_edition"] and found["picture"].startswith("data:image/jpeg;base64,")
    assert rows("SELECT * FROM images") == []

    reply = ann.post(f"/collections/{collection}/items", files={"photos": ("mine.jpg", jpeg())},
                     data={"title": "Both", "source_id": "101", "cover": LINKED, "kind": "photo"})
    item = int(reply.headers["location"].split("/")[-1])
    assert rows("SELECT kind, source FROM images ORDER BY position") == [
        {"kind": "photo", "source": None}, {"kind": "cover", "source": "Cover Art Archive"}]   # your own goes first
    page = ann.get(f"/items/{item}").text
    assert "Cover, from Cover Art Archive" in page and "Look for a cover" not in page


def test_barcode_is_the_second_choice(archive):
    archive.covers = {BY_BARCODE}
    assert coverart.find(101, record("0 12345 67890 5"))[0] == BY_BARCODE
    query = next(parse_qs(urlsplit(url).query)["query"][0] for url, _ in archive.asked if "/ws/2/release" in url)
    assert query == "barcode:(012345678905 OR 12345678905 OR 0012345678905)"
    archive.covers = set()
    with pytest.raises(coverart.NoCover, match="No cover found"):
        coverart.find(101, record())


def test_another_edition_is_the_last_choice(archive):
    archive.covers = {ALBUM, SINGLE, WRONG}
    assert coverart.find(101, record("012345678905"))[0] == ALBUM   # never the wrong title or artist
    archive.covers = {SINGLE}
    assert coverart.find(101, record())[0] == SINGLE
    archive.covers = {WRONG}
    for nothing in (record(), record(artist=""), record(title="Another")):
        with pytest.raises(coverart.NoCover):
            coverart.find(101, nothing)
    archive.asked.clear()
    with pytest.raises(coverart.NoCover):
        coverart.find(101, record(artist="Various", title='7" \\ mixes'))
    query = next(parse_qs(urlsplit(url).query)["query"][0] for url, _ in archive.asked if "release-group" in url)
    assert query == r'releasegroup:"7\" \\ mixes" AND artist:"Various Artists"'


def test_another_edition_needs_an_ok(ann, archive):
    archive.covers = {ALBUM}
    collection, _ = new_collection(ann, "2-records")
    found = ann.get(f"/collections/{collection}/cover?release=101").json()
    assert found["place"] == ALBUM and found["other_edition"] is True
    item = add(ann, collection, title="Later", source_id="101")
    offer = ann.post(f"/items/{item}/find-cover")
    assert offer.status_code == 200 and f'name="cover" value="{ALBUM}"' in offer.text and rows("SELECT * FROM images") == []
    assert ann.post(f"/items/{item}/find-cover", data={"cover": ALBUM}).status_code == 303
    assert rows("SELECT source FROM images") == [{"source": "Cover Art Archive (another edition)"}]


@pytest.mark.parametrize("a, b, same", [("The Velvet Ferries", "velvet ferries", True), ("Sigur Rós", "Sigur Ros", True), ("A & B", "A and B", True),
                                        ("÷", "÷", True), ("÷", "=", False), ("The The", "the the", True), ("Blue", "Blue Train", False)])
def test_what_counts_as_the_same_name(a, b, same):
    assert (coverart._plain(a) == coverart._plain(b)) is same


def test_contact_goes_only_to_musicbrainz(archive):
    archive.covers = {BY_BARCODE}
    coverart.find(101, record("012345678905"))
    assert len(archive.asked) == 4
    for url, user_agent in archive.asked:
        assert ("me@example.com" in user_agent) == url.startswith("https://musicbrainz.org/")


def test_records_without_a_cover_can_get_one_later(ann):
    collection, _ = new_collection(ann, "2-records")
    item = add(ann, collection, title="Later", source_id="101")
    assert "Look for a cover" in ann.get(f"/items/{item}").text
    for _ in range(2):
        assert ann.post(f"/items/{item}/find-cover").status_code == 303
    assert len(rows("SELECT * FROM images")) == 1
    assert ann.post(f"/items/{add(ann, collection, title='By hand')}/find-cover").status_code == 404


@pytest.mark.parametrize("error", [TimeoutError(), urllib.error.HTTPError("u", 503, "", {}, None), json.JSONDecodeError("", "", 0)])
def test_trouble_never_loses_the_record(ann, archive, error):
    archive.error = error
    collection, _ = new_collection(ann, "2-records")
    assert "message" in ann.get(f"/collections/{collection}/cover?release=101").json()
    for cover in (LINKED, "../../etc/passwd", "other/" + LINKED[8:]):
        reply = ann.post(f"/collections/{collection}/items", data={"title": "Kept", "source_id": "101", "cover": cover})
        assert "Saved, but without a cover" in reply.text
    assert len(rows("SELECT * FROM items")) == 3 and rows("SELECT * FROM images") == []


def test_off_without_a_contact(ann, archive, monkeypatch):
    monkeypatch.setattr(config, "MUSICBRAINZ_CONTACT", "")
    collection, _ = new_collection(ann, "2-records")
    assert "Looking for a cover" not in ann.get(f"/collections/{collection}/items/new?release=101").text
    assert ann.get(f"/collections/{collection}/cover?release=101").json() == {}
    assert "Look for a cover" not in ann.get(f"/items/{add(ann, collection, title='A', source_id='101')}").text
    assert archive.asked == []


@pytest.mark.parametrize("url, allowed", [
    ("https://archive.org/download/a.jpg", "https://archive.org/download/a.jpg"), ("http://ia800.us.archive.org/a.jpg", "https://ia800.us.archive.org/a.jpg"),
    ("https://evil-archive.org/a.jpg", None), ("https://archive.org.evil.example/a", None), ("http://10.20.0.1/", None), ("file:///etc/passwd", None)])
def test_only_follows_the_archive(url, allowed):
    follow = lambda: coverart._ArchiveOnly().redirect_request(
        urllib.request.Request("https://coverartarchive.org/x"), None, 307, "", {}, url)
    if allowed:
        assert follow().full_url == allowed
    else:
        with pytest.raises(urllib.error.URLError):
            follow()


def test_requests_are_spaced_out(monkeypatch):
    waits = []
    monkeypatch.setattr(coverart, "SECONDS_APART", 1.1)
    monkeypatch.setattr(coverart.time, "sleep", waits.append)
    coverart._musicbrainz("url")
    coverart._musicbrainz("release")
    assert waits[1] > 1


def busy(after, code=503):
    return urllib.error.HTTPError("https://musicbrainz.org/ws/2/url", code, "", {"Retry-After": after}, None)


def test_a_busy_reply_is_tried_again(monkeypatch):
    replies, waits = [busy("1"), busy("60"), busy("soon"), b'{"ok": 1}'], []

    def reply(*args):
        answer = replies.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(coverart, "_open", reply)
    monkeypatch.setattr(coverart.time, "sleep", waits.append)
    assert coverart._musicbrainz("url") == {"ok": 1}
    assert [w for w in waits if w] == [1, 5, 1]      # as long as it asks, up to 5 seconds
    assert coverart._musicbrainz("url") == {"ok": 1}   # remembered, so nothing more is sent


@pytest.mark.parametrize("code, tries, words", [(503, 6, "MusicBrainz.* is busy"), (400, 1, "MusicBrainz.*error 400")])
def test_it_gives_up_eventually(archive, caplog, code, tries, words):
    archive.error = busy("1", code)
    with pytest.raises(coverart.NoCover, match=words):
        coverart.find(101, record())
    assert len(archive.asked) == tries
    assert f"musicbrainz.org answered with error {code}" in caplog.text and "me@example.com" not in caplog.text
