"""Who can see and change what. Ann owns the things here, and Ben is given access to them."""
import io
import re

import pytest
from PIL import Image

from app import db, people
from app.routes import bookcovers, collections, inking, items, lookup, pick, sharing, shelves, stacks, transfer, wishlist
from app.routes.users import create
from conftest import PASSWORD, add, new_collection, rows, sign_in, titles

TABLES = ["collections", "fields", "items", "images", "activity", "shelves", "shelf_items", "imports", "item_links", "shares", "tags", "item_tags", "gifts"]


def connect(one, other):
    connection = db.connect()
    people.connect(connection, one, other)
    connection.commit()
    connection.close()


def share(owner, collection, permission, person=2):
    connect(rows("SELECT owner_id FROM collections WHERE id = ?", collection)[0]["owner_id"], person)
    reply = owner.post(f"/collections/{collection}/shares", data={"person": person, "permission": permission})
    assert reply.status_code == 303, reply.text


@pytest.fixture
def things(ann):
    """Records with a photo, a shelf, an import and a pick, and a pen with an ink in it."""
    records, f = new_collection(ann, "2-records")
    record = add(ann, records, title="Harbor Lights", price="123.45", tags="gift", notes="From the market")
    photo = io.BytesIO()
    Image.new("RGB", (9, 9)).save(photo, "PNG")
    ann.post(f"/items/{record}/photos", files={"photos": ("a.png", photo.getvalue())})
    ann.post(f"/items/{record}/pick")
    ann.post(f"/collections/{records}/shelves", data={"name": "Best"})
    ann.post(f"/items/{record}/shelves", data={"shelf": "1"})
    ann.post(f"/collections/{records}/import", files={"file": ("a.csv", "Album\nOne")})
    pens, _ = new_collection(ann, "3-pens")
    inks, i = new_collection(ann, "4-inks")
    pen, ink = add(ann, pens, title="Heron"), add(ann, inks, title="Dusk", **{i["Color"]: "#1f4e79"})
    ann.post(f"/items/{pen}/ink", data={"ink": ink})
    ann.post(f"/collections/{records}/items", data={"title": "Not yet", "wanted": "1"})
    cards, _ = new_collection(ann, "5-trading-cards")
    ann.post("/checklists", data={"name": "Hoops", "year": "1990", "cards": "1 Someone, Somewhere", "save": "1"})
    wanted = rows("SELECT id FROM items WHERE wanted")[0]["id"]
    return {"cards": cards, "wanted": wanted, "records": records, "record": record, "genre": f["Genre"][1:], "pens": pens, "inks": inks, "pen": pen, "ink": ink}


def addresses(t):
    """Every address about a collection or something in it, by what it needs."""
    c, i, w, s, f = f"/collections/{t['records']}", f"/items/{t['record']}", f"/items/{t['wanted']}", "/shelves/1", f"/fields/{t['genre']}"
    return {
        ("GET", "view"): [c, f"{c}/wishlist", f"{c}/pick", i, "/images/1", f"/collections/{t['cards']}/sets", f"/collections/{t['cards']}/sets/1"],
        ("GET", "edit"): [f"{c}/items/new", f"{c}/lookup", f"{c}/scan", f"{c}/cover", f"{c}/shelves", s, f"{i}/edit", f"/collections/{t['cards']}/stack"],
        ("GET", "owner"): [f"{c}/settings", f"{c}/wants", f"{c}/csv", f"{c}/export", "/imports/1"],
        ("POST", "view"): [f"{w}/gift", f"{w}/gift/undo", f"{c}/leave"],
        ("POST", "edit"): [f"{c}/items", i, f"{i}/photos", f"{i}/pick", f"{i}/find-cover", f"{i}/shelves", f"{c}/shelves", s, f"{s}/items", f"{s}/order",
                           f"/items/{t['pen']}/ink", "/links/1/clean", "/links/1/reopen", "/links/1/delete", f"/items/{t['pen']}/ink/{t['ink']}", "/links/1/undo",
                           "/images/1/first", "/images/1/delete", "/activity/1/undo", f"{w}/got", f"{w}/want", f"/collections/{t['cards']}/stack?", f"/collections/{t['cards']}/sets/1/want", f"{c}/scan", f"{s}/delete", f"{i}/delete"],
        ("POST", "owner"): [f"{c}/settings", f"{c}/delete", f"{c}/fields", f, f"{f}/move", f"{f}/hidden", f"{f}/delete", f"{c}/import", "/imports/1", "/imports/1/undo",
                            f"{c}/book-covers", f"{c}/shares", f"{c}/shares/2/remove", f"{c}/wants-link"]}


def test_every_address_is_checked(things):
    """A new one must be added to the list above."""
    parts = (collections, items, lookup, pick, shelves, transfer, bookcovers, inking, sharing, wishlist, stacks)
    assert sum("{" in route.path for part in parts for route in part.router.routes) == sum(map(len, addresses(things).values()))


@pytest.mark.parametrize("access, allowed", [(None, ()), ("view", ("view",)), ("edit", ("view", "edit"))])
def test_what_each_person_can_do(ann, ben, things, access, allowed):
    if access:
        for collection in ("records", "pens", "inks", "cards"):
            share(ann, things[collection], access)
    before = [rows(f"SELECT * FROM {t}") for t in TABLES]
    everything = addresses(things)
    # Refusals first, while nothing has been changed yet.
    data = {"title": "Changed", "name": "Changed", "label": "Changed", "confirm": "Records", "hidden": "1", "type": "text", "person": "2", "permission": "edit", "set": "Hoops", "number": "1", "player": "Someone"}
    for (method, need), paths in everything.items():
        if need not in allowed:
            for path in paths:
                assert ben.request(method, path, data=data if method == "POST" else None).status_code == (403 if access else 404), (method, path)
    assert [rows(f"SELECT * FROM {t}") for t in TABLES] == before
    for method in ("GET", "POST"):
        for need in reversed(allowed):   # leaving comes last
            for path in everything[method, need]:
                assert ben.request(method, path, data=data if method == "POST" else None).status_code not in (403, 404) or path.endswith("/find-cover"), (method, path)


def test_a_viewer_never_sees_prices(ann, ben, things):
    records, record = things["records"], things["record"]
    add(ann, records, title="Cheap one", price="1")
    shelf = ann.post(f"/collections/{records}/shelves", data={"name": "Special", "query": "price_min=100"}).headers["location"]
    share(ann, records, "view")
    for page in (f"/items/{record}", f"/collections/{records}?view=list", f"/collections/{records}", shelf + "&view=list"):
        assert "123.45" not in ben.get(page).text and "Price" not in ben.get(page).text, page
        assert ben.get(page).status_code == 200
    # Nor can they work one out by filtering or sorting.
    assert len(titles(ben, records, "price_min=100")) == 2
    assert titles(ben, records, "sort=price&dir=up") == titles(ben, records, "sort=price&dir=down") == titles(ben, records)
    assert ben.get(f"/collections/{records}/pick?price_min=100").json()["total"] == 2
    assert titles(ben, records, shelf.split("?")[1]) == ["Harbor Lights"]   # the shelf still works
    share(ann, records, "edit")
    assert "123.45" in ben.get(f"/items/{record}").text
    assert titles(ben, records, "price_min=100") == ["Harbor Lights"]


def test_a_viewer_is_offered_nothing_they_cannot_do(ann, ben, things):
    for collection in ("records", "pens", "inks"):
        share(ann, things[collection], "view")
    pages = [f"/collections/{things[c]}{q}" for c in ("records", "pens", "inks") for q in ("", "?q=zzz", "?shelf=1" if c == "records" else "?view=list")]
    for page in [*pages, f"/items/{things['record']}", f"/items/{things['pen']}", f"/items/{things['ink']}"]:
        text = ben.get(page).text
        for method, need in (("GET", "edit"), ("GET", "owner"), ("POST", "edit"), ("POST", "owner")):
            for path in addresses(things)[method, need]:
                if path != f"/items/{things['record']}":   # the same address shows it
                    assert f'href="{path}"' not in text and f'action="{path}"' not in text, (page, path)
    assert re.search(r'id="go"[^>]* hidden', ben.get(pages[0]).text)
    assert "Shared by Ann" in ben.get(pages[0]).text


def test_sharing_changing_and_stopping(ann, ben, things):
    records, page = things["records"], f"/collections/{things['records']}"
    assert ben.get("/").headers["location"] == "/collections/new"
    share(ann, records, "view")
    assert ben.get("/").headers["location"] == page
    bar = ben.get("/account").text
    assert "Shared with me" in bar and "Records <small>Ann</small>" in bar and "Pens" not in bar
    assert "Shared with me" not in ann.get("/account").text
    assert "<b>Ben</b>" in ann.get(f"{page}/settings").text

    share(ann, records, "edit")
    assert rows("SELECT * FROM shares") == [{"collection_id": records, "user_id": 2, "permission": "edit"}]
    ann.post(f"{page}/shares/2/remove")
    assert ben.get(page).status_code == ben.get("/images/1").status_code == 404

    share(ann, records, "view")
    assert ben.post(f"{page}/leave").status_code == 303
    assert ben.get(page).status_code == 404 and ann.get(page).status_code == 200
    ann.post(f"{page}/leave")
    assert ann.get(page).status_code == 200   # leaving your own does nothing


def test_who_it_can_be_shared_with(ann, ben, things):
    path = f"/collections/{things['records']}/shares"
    assert ann.post(path, data={"person": "2", "permission": "view"}).status_code == 422   # not connected
    assert "Ben" not in ann.get(f"/collections/{things['records']}/settings").text
    connect(1, 2)
    assert "Ben (ben)" in ann.get(f"/collections/{things['records']}/settings").text
    for person, permission in (("1", "view"), ("99", "view"), ("", "view"), ("2", "owner"), ("2", "")):
        assert ann.post(path, data={"person": person, "permission": permission}).status_code == 422
    ann.post("/users/2/active", data={"active": "0"})
    assert ann.post(path, data={"person": "2", "permission": "view"}).status_code == 422
    assert rows("SELECT * FROM shares") == []


def test_photos_are_checked_again_every_time(ann, ben, things):
    """Otherwise a photo could still show after sharing stops."""
    share(ann, things["records"], "view")
    reply = ben.get("/images/1?size=small")
    assert reply.headers["cache-control"] == "private, no-cache"
    known = {"if-none-match": reply.headers["etag"]}
    assert ben.get("/images/1?size=small", headers=known).status_code == 304
    assert ben.get("/images/1", headers=known).status_code == 200   # the full size is a different picture
    ann.post(f"/collections/{things['records']}/shares/2/remove")
    assert ben.get("/images/1?size=small", headers=known).status_code == 404
    assert "max-age" in ann.get("/images/1").headers["cache-control"]


def test_an_editors_tags_belong_to_the_owner(ann, ben, things):
    share(ann, things["records"], "edit")
    mine, _ = new_collection(ben)
    add(ben, mine, title="Book", tags="mine")
    add(ben, things["records"], title="New one", tags="gift, loud")
    assert {(t["owner_id"], t["name"]) for t in rows("SELECT * FROM tags")} == {(1, "gift"), (1, "loud"), (2, "mine")}
    ben.post(f"/items/{things['record']}/delete")
    ben.post(f"/items/{rows('SELECT max(id) AS id FROM items')[0]['id']}", data={"title": "x"})
    assert "mine" in {t["name"] for t in rows("SELECT * FROM tags")}


def test_pens_shared_without_their_inks(ann, ben, things):
    share(ann, things["pens"], "edit")
    for page in (f"/collections/{things['pens']}", f"/items/{things['pen']}"):
        text = ben.get(page).text
        assert "Dusk" in text and "#1f4e79" in text and f"/items/{things['ink']}" not in text
    assert ben.get(f"/items/{things['ink']}").status_code == 404
    ben.post("/links/1/clean")
    assert ben.post(f"/items/{things['pen']}/ink", data={"ink": things["ink"]}).status_code == 404
    share(ann, things["inks"], "view")
    assert ben.post(f"/items/{things['pen']}/ink", data={"ink": things["ink"]}).status_code == 403
    assert "partner" not in ben.get(f"/collections/{things['pens']}/pick").json()   # they couldn't go with it
    share(ann, things["inks"], "edit")
    assert ben.get(f"/collections/{things['pens']}/pick").json()["partner"]["title"] == "Dusk"
    assert ben.post(f"/items/{things['pen']}/ink", data={"ink": things["ink"]}).status_code == 303


def test_inks_shared_without_the_pens(ann, ben, things):
    share(ann, things["inks"], "edit")
    text = ben.get(f"/items/{things['ink']}").text
    assert "Heron" not in text and "a pen that isn't shared with you" in text and "/links/1" not in text.replace("&#39;", "'")
    assert ben.post("/links/1/clean").status_code == 404


def test_pairs_and_the_inked_page_keep_people_apart(ann, ben, things):
    """Someone else's pens don't turn up among your own."""
    for collection in ("pens", "inks"):
        share(ann, things[collection], "edit")
    inks, _ = new_collection(ben, "4-inks")
    add(ben, inks, title="Bens ink")
    ann.post("/links/1/clean")
    pairs = {ben.get(f"/collections/{things['pens']}/pick").json()["partner"]["title"] for _ in range(20)}
    assert pairs == {"Dusk"}
    ann.post(f"/items/{things['pen']}/ink", data={"ink": things["ink"]})
    assert "Heron" in ann.get("/inked").text and "Heron" not in ben.get("/inked").text


def test_the_want_list_link(ann, ben, things):
    page = f"/collections/{things['records']}"
    share(ann, things["records"], "view")
    assert "wantlist" not in ben.get(page).text
    for bad in ("https://www.discogs.com/user/ann", "ann@example.com", "a b", "<b>"):
        assert ann.post(f"{page}/wants-link", data={"name": bad}).status_code == 422
    assert ann.post(f"{page}/wants-link", data={"name": "ann.spins"}).status_code == 303
    assert 'href="https://www.discogs.com/wantlist?user=ann.spins"' in ben.get(page).text
    assert ann.post(f"/collections/{things['pens']}/wants-link", data={"name": "ann"}).status_code == 404
    ann.post(f"{page}/wants-link", data={"name": ""})
    assert "wantlist" not in ben.get(page).text


def test_an_admin_gets_nothing_extra(ann, ben):
    collection, _ = new_collection(ben)
    connection = db.connect()
    create(connection, "cat", "Cat", PASSWORD, "member")
    connection.commit()
    share(ben, collection, "view", person=3)
    assert sign_in("cat").get(f"/collections/{collection}").status_code == 200
    assert ann.get(f"/collections/{collection}").status_code == 404
