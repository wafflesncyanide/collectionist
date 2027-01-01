"""Looking up inks. Nothing here uses the network."""
import urllib.error

import pytest

from app import config, pencompanion, vault
from conftest import add, new_collection, rows

ANNS, BENS = "12." + "A" * 36, "34." + "B" * 36


def ink(name, brand="Quillmere", line="", color="#1F4E79"):
    return {"id": "1", "type": "macro_cluster", "attributes": {"ink_name": name, "brand_name": brand, "line_name": line, "color": color}}


INKS = {"data": [ink("Dusk", line="Harbor"), ink("<i>Odd</i>", color="red;x:url(//evil.example)"), ink("Mist", line=None, color=None), ink(""), {"id": "9"}, None]}


@pytest.fixture(autouse=True)
def asked(monkeypatch):
    calls = []
    monkeypatch.setattr(config, "TOKEN_KEY", "k" * 40)
    monkeypatch.setattr(pencompanion, "_fetch", lambda url, token: calls.append((url, token)) or INKS)
    pencompanion._cache.clear()
    pencompanion._calls.clear()
    return calls


def save(client, collection, token, **more):
    return client.post(f"/collections/{collection}/find-ink/token", data={"token": token, **more})


def test_from_token_to_ink(ann, asked):
    collection, fields = new_collection(ann, "4-inks")
    here = f"/collections/{collection}"
    assert f'{here}/items/new">Add' in ann.get(here).text                # nothing changes until there's a token
    assert f"{here}/find-ink" in ann.get(f"{here}/items/new").text
    assert "free website" in ann.get(f"{here}/find-ink?name=dusk").text and asked == []

    assert save(ann, collection, f" {ANNS} ").headers["location"] == f"{here}/find-ink?wanted=0"
    assert ANNS not in str(rows("SELECT * FROM ink_tokens")) + ann.get(f"{here}/find-ink").text
    assert f'{here}/find-ink">Add' in ann.get(here).text and f"{here}/find-ink?wanted=1" in ann.get(f"{here}/wishlist").text

    page = ann.get(f"{here}/find-ink?name=dusk&brand=Quillmere").text
    assert asked[-1][1] == ANNS and "filter%5Bink_name%5D=dusk" in asked[-1][0] and "filter%5Bbrand_name%5D=Quillmere" in asked[-1][0]
    assert "3 matches" in page and "Harbor Dusk" in page and "No color given" in page
    assert "<i>Odd" not in page and "evil.example" not in page
    assert "ink=Harbor+Dusk&amp;brand=Quillmere&amp;color=%231f4e79&amp;wanted=0" in page

    form = ann.get(f"{here}/items/new?ink=Harbor+Dusk&brand=Quillmere&color=%231f4e79").text
    assert 'value="Harbor Dusk"' in form and 'value="Quillmere"' in form and 'value="#1f4e79"' in form and "Filled in from Fountain Pen" in form
    assert rows("SELECT * FROM items") == []                             # nothing is saved until the form is sent
    data = {"title": "Harbor Dusk", fields["Brand"]: "quillmere", "found_ink": "1"}
    assert ann.post(f"{here}/items", data={**data, "another": "1"}).headers["location"] == f"{here}/find-ink?wanted=0"
    assert "You have this one" in ann.get(f"{here}/find-ink?name=dusk").text

    ann.post(f"{here}/find-ink/forget")
    assert rows("SELECT * FROM ink_tokens") == [] and f'{here}/items/new">Add' in ann.get(here).text


def test_filling_in_changed_fields(ann):
    collection, fields = new_collection(ann, "4-inks")
    page = lambda query: ann.get(f"/collections/{collection}/items/new?{query}").text
    assert "evil" not in page("ink=Dusk&color=red;evil") and 'value="Dusk"' in page("ink=Dusk")
    assert "<b>x" not in page("ink=<b>x&brand=<b>x")
    ann.post(f"/fields/{fields['Brand'][1:]}", data={"label": "Brand", "role": ""})
    assert "Quillmere" not in page("ink=Dusk&brand=Quillmere")           # no field to put it in


def test_answers_are_kept_and_searches_limited(ann, ben, asked):
    for client, token in ((ann, ANNS), (ben, BENS)):
        collection, _ = new_collection(client, "4-inks")
        save(client, collection, token)
        client.get(f"/collections/{collection}/find-ink?name=dusk")
    assert [token for _, token in asked] == [ANNS, ANNS, BENS]           # each token is checked, and the search is asked once
    for n in range(20):
        page = ben.get(f"/collections/{collection}/find-ink?name=ink{n}").text
    assert len(asked) == pencompanion.PER_MINUTE and "a lot of searches" in page and "type it in" in page


def test_who_can_use_it(ann, ben, asked):
    collection, _ = new_collection(ann, "4-inks")
    books, _ = new_collection(ann, "1-books")
    assert ben.get(f"/collections/{collection}/find-ink").status_code == 404 and save(ben, collection, BENS).status_code == 404
    assert ann.get(f"/collections/{books}/find-ink").status_code == 404 and save(ann, books, ANNS).status_code == 404
    save(ann, collection, ANNS)
    asked.clear()
    bens, _ = new_collection(ben, "4-inks")
    assert "free website" in ben.get(f"/collections/{bens}/find-ink?name=dusk").text and asked == []   # never Ann's token


@pytest.mark.parametrize("token", ["", "12", "12.short", "x." + "A" * 36, ANNS + "\r\nHost: evil", "12." + "A" * 500])
def test_odd_tokens_are_never_sent(ann, asked, token):
    collection, _ = new_collection(ann, "4-inks")
    assert save(ann, collection, token).status_code == 422
    assert asked == [] and rows("SELECT * FROM ink_tokens") == []


def refuse(code):
    return urllib.error.HTTPError("u", code, "", {}, None)


@pytest.mark.parametrize("trouble, words", [(refuse(401), "accept your token"), (refuse(429), "limiting searches"), (refuse(500), "error 500"),
                                            (TimeoutError(), "reach Fountain"), ([], "reach Fountain"), ({"data": {}}, "reach Fountain")])
def test_trouble_there(ann, monkeypatch, trouble, words):
    collection, _ = new_collection(ann, "4-inks")
    save(ann, collection, ANNS)

    def fetch(url, token):
        if isinstance(trouble, Exception):
            raise trouble
        return trouble
    monkeypatch.setattr(pencompanion, "_fetch", fetch)
    page = ann.get(f"/collections/{collection}/find-ink?name=dusk")
    assert page.status_code == 200 and words in page.text and "type it in" in page.text
    kept = rows("SELECT * FROM ink_tokens")
    assert "Not saved." in save(ann, collection, BENS).text and rows("SELECT * FROM ink_tokens") == kept


def test_a_changed_key(ann, monkeypatch, asked):
    collection, _ = new_collection(ann, "4-inks")
    save(ann, collection, ANNS)
    asked.clear()
    monkeypatch.setattr(config, "TOKEN_KEY", "z" * 40)
    assert "Save it again" in ann.get(f"/collections/{collection}/find-ink?name=dusk").text
    monkeypatch.setattr(config, "TOKEN_KEY", "short")
    assert "too short" in ann.get(f"/collections/{collection}/find-ink?name=dusk").text
    assert asked == [] and save(ann, collection, ANNS).status_code == 422


def test_the_credit_matches_the_source(ann):
    collection, _ = new_collection(ann, "1-books")
    page = ann.post(f"/collections/{collection}/items", data={"title": "", "source_id": "OL1M"})
    assert page.status_code == 422 and "Data provided by Discogs" not in page.text
