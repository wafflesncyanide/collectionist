import urllib.error

import fake_discogs
import pytest

from app import config, discogs, vault
from conftest import add, new_collection, rows

ANNS, BENS = "AnnsOwnTokenAnnsOwnToken", "BensOwnTokenBensOwnToken"


@pytest.fixture(autouse=True)
def asked(monkeypatch):
    calls = []
    monkeypatch.setattr(config, "TOKEN_KEY", "k" * 40)
    monkeypatch.setattr(config, "DISCOGS_TOKEN", "server-token")
    monkeypatch.setattr(discogs, "_fetch", lambda url, token: calls.append((url, token)) or fake_discogs.fetch(url))
    discogs._cache.clear()
    discogs._calls.clear()
    return calls


def save(client, token):
    return client.post("/account/discogs", data={"token": token})


def test_save_a_token_and_see_the_list(ann, asked):
    collection, _ = new_collection(ann, "2-records")
    assert "save your own Discogs token" in ann.get(f"/collections/{collection}/wants").text and asked == []
    reply = save(ann, f" {ANNS} ")
    assert "Connected to crate digger" in reply.text and ANNS not in reply.text + ann.get("/account").text
    assert ANNS not in str(rows("SELECT * FROM discogs_accounts"))   # only ever stored encrypted

    add(ann, collection, title="Had it", source_id="101")
    page = ann.get(f"/collections/{collection}/wants").text
    assert "Coin Return &amp; Lola, 1983, Static Tape, ST-12" in page and "You have this one" in page
    assert "<i>Odd</i>" not in page and "evil.example" not in page
    assert "Page 1 of 2" in page and "51 records" in page
    assert "Data provided by Discogs." in page and "discogs.com/wantlist?user=crate%20digger" in page
    assert asked[-1] == ("https://api.discogs.com/users/crate%20digger/wants?page=1&per_page=50", ANNS)

    assert "has been removed" in ann.post("/account/discogs/remove").text
    assert rows("SELECT * FROM discogs_accounts") == []


def test_each_person_uses_only_their_own_token(ann, ben, asked):
    save(ann, ANNS)
    bens, _ = new_collection(ben, "2-records")
    assert "save your own Discogs token" in ben.get(f"/collections/{bens}/wants").text
    save(ben, BENS)
    anns, _ = new_collection(ann, "2-records")
    asked.clear()
    ann.get(f"/collections/{anns}/wants")
    ben.get(f"/collections/{bens}/wants")   # the same address, so a shared cache would skip this one
    assert [token for _, token in asked] == [ANNS, BENS]
    ben.get(f"/collections/{bens}/lookup?q=neon")
    assert asked[-1][1] == "server-token"


@pytest.mark.parametrize("token", ["", "short", "x" * 30 + "\r\nHost: evil", "x" * 500])
def test_odd_tokens_are_never_sent(ann, asked, token):
    assert save(ann, token).status_code == 422
    assert asked == [] and rows("SELECT * FROM discogs_accounts") == []


@pytest.mark.parametrize("error, words", [(urllib.error.HTTPError("u", 401, "", {}, None), "accept your token"),
                                          (TimeoutError(), "reach Discogs")])
def test_trouble_with_discogs(ann, monkeypatch, error, words):
    collection, _ = new_collection(ann, "2-records")
    save(ann, ANNS)
    discogs._cache.clear()

    def fail(url, token):
        raise error
    monkeypatch.setattr(discogs, "_fetch", fail)
    page = ann.get(f"/collections/{collection}/wants")
    assert page.status_code == 200 and words in page.text.replace("&#39;", "'") and ANNS not in page.text
    before = rows("SELECT * FROM discogs_accounts")
    assert save(ann, BENS).status_code == 422
    assert rows("SELECT * FROM discogs_accounts") == before   # a failed replacement keeps the old one


def test_key_missing_or_changed(ann, asked, monkeypatch):
    collection, _ = new_collection(ann, "2-records")
    save(ann, ANNS)
    asked.clear()
    monkeypatch.setattr(config, "TOKEN_KEY", "z" * 40)
    assert "Save it again" in ann.get(f"/collections/{collection}/wants").text
    monkeypatch.setattr(config, "TOKEN_KEY", "too short")
    assert not vault.ready() and "TOKEN_KEY" in ann.get(f"/collections/{collection}/wants").text
    assert save(ann, ANNS).status_code == 422 and "want list" not in ann.get("/account").text
    assert asked == []


def test_a_want_list_needs_a_records_collection(ann):
    books, _ = new_collection(ann)
    assert ann.get(f"/collections/{books}/wants").status_code == 404
    assert "Want list" not in ann.get(f"/collections/{books}").text
