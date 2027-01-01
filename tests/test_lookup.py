import json
import sqlite3
import urllib.error
from urllib.parse import parse_qs, urlsplit

import fake_discogs
import pytest

from app import config, db, discogs
from conftest import add, new_collection, rows


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    """Replaces the network, and records each address asked for."""
    asked = []
    monkeypatch.setattr(config, "DISCOGS_TOKEN", "secret-token")
    monkeypatch.setattr(discogs, "_fetch", lambda url, token: asked.append(url) or fake_discogs.fetch(url))
    discogs._cache.clear()
    discogs._calls.clear()
    return asked


def test_find_review_and_add(ann):
    collection, f = new_collection(ann, "2-records")
    page = ann.get(f"/collections/{collection}/lookup?q=neon").text
    assert "Coin Return - Neon Laundromat" in page and "1983, US, Static Tape, ST-12" in page
    assert "<b>Neon</b>" not in page and "evil.example" not in page

    form = ann.get(f"/collections/{collection}/items/new?release=101").text
    for value in ("Neon Laundromat", "Coin Return &amp; Lola", "ST-12", "1983", "Electronic, Pop"):
        assert f'value="{value}"' in form
    assert "<option selected>33 rpm</option>" in form and 'value="Static Tape"' in form
    assert rows("SELECT * FROM items") == []   # looking never saves
    for page_text in (page, form):             # both notices are required by Discogs
        assert "Data provided by Discogs." in page_text and "trademark of Zink Media, LLC" in page_text

    item = add(ann, collection, title="Neon Laundromat", source_id="101", **{f["Artist"]: "My own spelling"})
    assert "https://www.discogs.com/release/101" in ann.get(f"/items/{item}").text
    assert "You have this one" in ann.get(f"/collections/{collection}/lookup?q=neon").text
    ann.post(f"/items/{item}", data={"title": "Edited"})
    assert rows("SELECT source_id FROM items")[0]["source_id"] == "101"


def test_a_mistake_in_the_form_keeps_the_link(ann):
    collection, _ = new_collection(ann, "2-records")
    reply = ann.post(f"/collections/{collection}/items", data={"title": "A", "price": "x", "source_id": "101"})
    assert reply.status_code == 422 and 'name="source_id" value="101"' in reply.text
    assert rows("SELECT source_id FROM items WHERE id = ?", add(ann, collection, title="A", source_id="1 OR 1"))[0]["source_id"] is None


def test_search_choices(fake):
    asked = lambda: {k: v[0] for k, v in parse_qs(urlsplit(fake[-1]).query).items()}
    discogs.search("0 12345-67890 5")
    assert asked()["barcode"] == "012345678905" and asked()["format"] == "Vinyl"
    discogs.search("ST-12", "catno", everything=True)
    assert asked()["catno"] == "ST-12" and "format" not in asked()
    discogs.search("coin return")
    assert asked()["q"] == "coin return" and asked()["type"] == "release"


def test_repeat_searches_are_remembered_and_limited(fake, monkeypatch):
    discogs.search("a")
    discogs.search("a")
    assert len(fake) == 1
    monkeypatch.setattr(discogs, "PER_MINUTE", 2)
    discogs.search("b")
    with pytest.raises(discogs.LookupFailed, match="minute"):
        discogs.search("c")
    assert len(fake) == 2


@pytest.mark.parametrize("error", [urllib.error.HTTPError("u", 401, "", {}, None), urllib.error.HTTPError("u", 302, "", {}, None),
                                   urllib.error.HTTPError("u", 429, "", {}, None), TimeoutError(), json.JSONDecodeError("", "", 0)])
def test_typing_it_in_works_when_discogs_does_not(ann, monkeypatch, error):
    def fail(url, token):
        raise error
    monkeypatch.setattr(discogs, "_fetch", fail)
    collection, _ = new_collection(ann, "2-records")
    search = ann.get(f"/collections/{collection}/lookup?q=neon")
    form = ann.get(f"/collections/{collection}/items/new?release=101")
    assert search.status_code == form.status_code == 200
    assert "type it in" in search.text and "type the details in" in form.text and "secret-token" not in search.text + form.text
    add(ann, collection, title="By hand")


def test_without_a_token_nothing_is_sent(ann, fake, monkeypatch):
    monkeypatch.setattr(config, "DISCOGS_TOKEN", "")
    collection, _ = new_collection(ann, "2-records")
    assert "set up yet" in ann.get(f"/collections/{collection}/lookup").text
    assert "set up yet" in ann.get(f"/collections/{collection}/lookup?q=neon").text
    assert fake == []


def test_odd_or_empty_releases(monkeypatch):
    for reply in ({}, {"artists": None, "labels": [], "formats": [{}], "images": [], "year": 0}):
        discogs._cache.clear()
        monkeypatch.setattr(discogs, "_fetch", lambda url, token: reply)
        assert set(discogs.details(1)["facts"].values()) == {""}


def test_mapping_can_be_changed_and_turned_off(ann):
    collection, f = new_collection(ann, "2-records")
    genre = f["Genre"][1:]
    ann.post(f"/fields/{genre}", data={"label": "Style", "lookup_key": "style"})
    assert f'name="f{genre}" value="Synth-pop"' in ann.get(f"/collections/{collection}/items/new?release=101").text
    settings = {"name": "Records", "title_label": "Album", "lookup": ""}
    ann.post(f"/collections/{collection}/settings", data=settings)
    assert ann.get(f"/collections/{collection}/lookup").status_code == 404
    pens, _ = new_collection(ann, "3-pens")
    assert ann.get(f"/collections/{pens}/lookup").status_code == 404


def test_upgrading_the_first_version_keeps_data_and_turns_lookup_on(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "old.db")
    old = sqlite3.connect(config.DB_FILE)
    old.executescript(db.MIGRATIONS[0].read_text("utf-8") + """;
        INSERT INTO users (username, display_name, password_hash, role) VALUES ('a', 'A', 'x', 'admin');
        INSERT INTO collections (owner_id, name, title_label) VALUES (1, 'Vinyl', 'Album'), (1, 'Books', 'Title');
        INSERT INTO fields (collection_id, label, type, position) VALUES (1, 'Artist', 'text', 1), (1, 'My notes', 'text', 2), (2, 'Genre', 'text', 1);
        INSERT INTO items (collection_id, title, custom) VALUES (1, 'Kept', '{"1": "Someone"}');
        PRAGMA user_version = 1;""")
    old.close()
    db.migrate()
    assert [r["lookup"] for r in rows("SELECT lookup FROM collections ORDER BY id")] == ["discogs", None]
    assert [r["lookup_key"] for r in rows("SELECT lookup_key FROM fields ORDER BY id")] == ["artist", None, None]
    assert rows("SELECT title, custom, source_id FROM items") == [{"title": "Kept", "custom": '{"1": "Someone"}', "source_id": None}]
