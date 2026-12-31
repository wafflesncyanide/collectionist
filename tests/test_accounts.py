import io

import pytest
from PIL import Image

from app.routes import collections, inking, items, lookup, pick, sharing, shelves, transfer, wishlist
from conftest import PASSWORD, add, browser, new_collection, rows, sign_in


def test_pages_need_sign_in():
    reply = browser().get("/collections/1?q=x")
    assert reply.status_code == 303
    assert reply.headers["location"].startswith("/login?next=")


def test_wrong_password_and_lockout():
    client = browser()
    for _ in range(10):
        assert client.post("/login", data={"username": "ann", "password": "nope"}).status_code == 401
    reply = client.post("/login", data={"username": "ann", "password": PASSWORD})
    assert reply.status_code == 401 and "Too many" in reply.text


@pytest.mark.parametrize("next", ["https://evil.example", "//evil.example", "/\\evil.example"])
def test_sign_in_never_leaves_the_site(next):
    reply = browser().post("/login", data={"username": "ann", "password": PASSWORD, "next": next})
    assert reply.headers["location"] == "/"


def test_changes_from_other_sites_are_refused(ann):
    for origin in ("https://evil.example", ""):
        assert ann.post("/collections", data={"starter": "1-books"}, headers={"origin": origin}).status_code == 403
    assert rows("SELECT * FROM collections") == []


def test_cookie_is_protected_and_not_stored():
    reply = browser().post("/login", data={"username": "ann", "password": PASSWORD})
    cookie = reply.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie
    assert reply.cookies["session"] not in str(rows("SELECT * FROM sessions"))


def test_only_admins_manage_people(ann, ben):
    assert ben.get("/users").status_code == 403
    assert ben.post("/users", data={"username": "x1", "display_name": "X", "password": PASSWORD, "role": "admin"}).status_code == 403
    assert ann.get("/users").status_code == 200
    assert ann.post("/users", data={"username": "cat", "display_name": "Cat", "password": PASSWORD}).status_code == 303
    assert ann.post("/users", data={"username": "CAT", "display_name": "Cat", "password": PASSWORD}).status_code == 422
    assert sign_in("cat").get("/").headers["location"] == "/collections/new"


def test_turning_off_an_account_signs_them_out(ann, ben):
    ben_id = rows("SELECT id FROM users WHERE username = 'ben'")[0]["id"]
    assert ann.post(f"/users/{ben_id}/active", data={"active": "0"}).status_code == 303
    assert ben.get("/").headers["location"] == "/login"
    assert browser().post("/login", data={"username": "ben", "password": PASSWORD}).status_code == 401


def test_changing_password_signs_out_other_devices(ann):
    other = sign_in("ann")
    assert ann.post("/account", data={"current": "wrong", "new": "a new long one", "again": "a new long one"}).status_code == 422
    assert ann.post("/account", data={"current": PASSWORD, "new": "a new long one", "again": "a new long one"}).status_code == 200
    assert ann.get("/account").status_code == 200
    assert other.get("/account").status_code == 303


def test_people_cannot_reach_each_others_things(ann, ben):
    """Every address that takes an ID must say "not found" to anyone but the owner, admins included."""
    collection, fields = new_collection(ben, "2-records")
    item = add(ben, collection, title="Private book")
    photo = io.BytesIO()
    Image.new("RGB", (9, 9)).save(photo, "PNG")
    assert ben.post(f"/items/{item}/photos", files={"photos": ("a.png", photo.getvalue())}).status_code == 303
    image, field = rows("SELECT id FROM images")[0]["id"], fields["Genre"][1:]
    activity = ben.post(f"/items/{item}/pick").json()["activity"]

    assert ben.post(f"/collections/{collection}/shelves", data={"name": "Mine"}).status_code == 303
    assert ben.post(f"/items/{item}/shelves", data={"shelf": "1"}).status_code == 303
    anns, _ = new_collection(ann)
    for theirs in (f"/collections/{anns}?shelf=1", f"/collections/{anns}?change=1", f"/collections/{anns}/pick?shelf=1"):
        assert ann.get(theirs).status_code == 404

    file = {"file": ("a.csv", "Album\nOne")}
    assert ben.post(f"/collections/{collection}/import", files=file).headers["location"] == "/imports/1"
    assert ann.post(f"/collections/{collection}/import", files=file).status_code == 404

    pens, _ = new_collection(ben, "3-pens")
    inks, _ = new_collection(ben, "4-inks")
    pen, ink = add(ben, pens, title="Pen"), add(ben, inks, title="Ink")
    assert ben.post(f"/items/{pen}/ink", data={"ink": ink}).status_code == 303

    c, i, s = f"/collections/{collection}", f"/items/{item}", "/shelves/1"
    pages = [c, f"{c}/settings", f"{c}/items/new", f"{c}/pick", f"{c}/lookup", f"{c}/scan", f"{c}/cover", f"{c}/wants", f"{c}/wishlist", f"{c}/shelves", f"{c}/csv", f"{c}/export", "/imports/1", s, i, f"{i}/edit", f"/images/{image}", f"/images/{image}?size=small"]
    changes = [f"{c}/settings", f"{c}/delete", f"{c}/fields", f"{c}/items", f"{c}/scan", i, f"{i}/delete", f"{i}/photos", f"{i}/pick", f"{i}/find-cover", f"{i}/shelves",
               f"{c}/shelves", s, f"{s}/items", f"{s}/order", f"{s}/delete", f"{c}/import", "/imports/1", "/imports/1/undo",
               f"/images/{image}/first", f"/images/{image}/delete", f"/activity/{activity}/undo",
               f"/fields/{field}", f"/fields/{field}/move", f"/fields/{field}/hidden", f"/fields/{field}/delete",
               f"/items/{pen}/ink", f"/items/{pen}/ink/{ink}", "/links/1/clean", "/links/1/reopen", "/links/1/undo", "/links/1/delete",
               f"{c}/shares", f"{c}/shares/1/remove", f"{c}/leave", f"{c}/wants-link",
               f"{i}/got", f"{i}/want", f"{i}/gift", f"{i}/gift/undo"]
    tables = ["collections", "fields", "items", "images", "activity", "shelves", "shelf_items", "imports", "item_links", "shares"]
    before = [rows(f"SELECT * FROM {t}") for t in tables]
    data = {"title": "Stolen", "name": "Stolen", "label": "Stolen", "confirm": "Records", "hidden": "1", "type": "text"}
    for address in pages:
        assert ann.get(address).status_code == 404, address
        assert ben.get(address).status_code == 200, address
        assert browser().get(address).status_code == 303, address
    for address in changes:
        assert ann.post(address, data=data).status_code == 404, address
    assert [rows(f"SELECT * FROM {t}") for t in tables] == before

    # A route added later must be added to the lists above too.
    routes = [r for part in (collections, items, lookup, pick, shelves, transfer, inking, sharing, wishlist) for r in part.router.routes if "{" in r.path]
    assert len(routes) == len(pages) - 1 + len(changes)   # -1 because /images is listed twice


def test_the_name_is_on_every_page(ann):
    assert "<title>Sign in · Collectionist</title>" in browser().get("/login").text
    page = ann.get("/account").text
    assert " · Collectionist</title>" in page and '<a class="brand" href="/">Collectionist</a>' in page
