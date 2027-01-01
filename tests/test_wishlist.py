"""Wanted items, sharing only the wishlist, and gift marks the owner must never see."""
import io
import re
from datetime import date

import pytest
from PIL import Image

from app import db
from app.routes.users import create
from conftest import PASSWORD, add, new_collection, rows, sign_in, titles
from test_sharing import share


@pytest.fixture
def cat():
    connection = db.connect()
    create(connection, "cat", "Cat", PASSWORD, "member")
    connection.commit()
    connection.close()
    return sign_in("cat")


def want(client, collection, **data):
    reply = client.post(f"/collections/{collection}/items", data={"wanted": "1", **data})
    assert reply.status_code == 303, reply.text
    assert reply.headers["location"] == f"/collections/{collection}/wishlist"
    return rows("SELECT max(id) AS id FROM items")[0]["id"]


@pytest.fixture
def books(ann):
    collection, f = new_collection(ann)
    owned = add(ann, collection, title="Owned book", tags="old")
    photo = io.BytesIO()
    Image.new("RGB", (9, 9)).save(photo, "PNG")
    wanted = want(ann, collection, title="Wanted book", tags="new", notes="Any edition", price="55.55")
    for item in (owned, wanted):
        ann.post(f"/items/{item}/photos", files={"photos": ("a.png", photo.getvalue())})
    return {"id": collection, "fields": f, "owned": owned, "wanted": wanted, "page": f"/collections/{collection}", "list": f"/collections/{collection}/wishlist"}


def test_wanted_things_stay_out_of_the_collection(ann, books):
    page = books["page"]
    assert titles(ann, books["id"]) == titles(ann, books["id"], "q=book") == ["Owned book"]
    assert "1 item" in ann.get(page).text and ">new<" not in ann.get(page).text
    assert {ann.get(f"{page}/pick").json()["pick"]["title"] for _ in range(10)} == {"Owned book"}
    assert "Wanted" not in ann.get(f"{page}/export").text
    ann.post(f"{page}/shelves", data={"name": "All"})
    ann.post("/shelves/1/items", data={"item": [books["owned"], books["wanted"]]})
    assert "Wanted" not in ann.get("/shelves/1").text
    assert [r["item_id"] for r in rows("SELECT * FROM shelf_items")] == [books["owned"]]
    assert ann.post(f"/items/{books['wanted']}/pick").status_code == 409
    text = ann.get(books["list"]).text
    assert "Wanted book" in text and "Any edition" in text and "Owned book" not in text


def test_only_the_title_is_needed(ann, books):
    ann.post(f"/fields/{books['fields']['Author'][1:]}", data={"label": "Author", "required": "1"})
    assert ann.post(f"{books['page']}/items", data={"title": "x"}).status_code == 422
    item = want(ann, books["id"], title="Just a title")
    assert ann.post(f"/items/{item}", data={"title": "Still wanted"}).status_code == 303
    reply = ann.post(f"{books['page']}/items", data={"wanted": "1", "title": ""})
    assert reply.status_code == 422 and '<input type="hidden" name="wanted" value="1">' in reply.text


def test_got_it_and_undo(ann, books):
    item = books["wanted"]
    assert ann.post(f"/items/{item}/got").headers["location"] == f"/items/{item}?got=1"
    assert "Undo" in ann.get(f"/items/{item}?got=1").text
    assert rows("SELECT wanted, acquired FROM items WHERE id = ?", item) == [{"wanted": 0, "acquired": date.today().isoformat()}]
    assert len(titles(ann, books["id"])) == 2
    assert ann.post(f"/items/{item}/got").status_code == 409
    ann.post(f"/items/{item}/want")
    assert rows("SELECT wanted, acquired FROM items WHERE id = ?", item) == [{"wanted": 1, "acquired": None}]
    ann.post(f"/items/{books['owned']}/pick")
    assert ann.post(f"/items/{books['owned']}/want").status_code == 409   # it has a history


def test_wanted_ink_cannot_go_in_a_pen(ann):
    pens, _ = new_collection(ann, "3-pens")
    inks, _ = new_collection(ann, "4-inks")
    pen, ink = add(ann, pens, title="Pen"), want(ann, inks, title="Ink")
    assert ann.post(f"/items/{pen}/ink", data={"ink": ink}).status_code == 422
    assert "partner" not in ann.get(f"/collections/{pens}/pick").json()
    assert f'value="{ink}"' not in ann.get(f"/items/{pen}").text


def test_wishlist_only(ann, ben, books):
    share(ann, books["id"], "wishlist")
    assert ben.get(books["page"]).headers["location"] == books["list"]
    assert "Ann&#39;s wishlist" in ben.get("/account").text
    photos = {r["item_id"]: r["id"] for r in rows("SELECT * FROM images")}
    for path in (books["list"], f"/items/{books['wanted']}", f"/images/{photos[books['wanted']]}"):
        assert ben.get(path).status_code == 200, path
    for path in (books["list"], f"/items/{books['wanted']}"):
        text = ben.get(path).text
        assert "Owned" not in text and "55.55" not in text and "/edit" not in text and "/got" not in text
    ann.post(f"{books['page']}/shelves", data={"name": "Secret"})
    for path in (f"/items/{books['owned']}", f"/images/{photos[books['owned']]}", "/items/999", "/shelves/1"):
        assert ben.get(path).status_code == 404, path   # as if it didn't exist
    for path in ("pick", "items/new", "lookup", "settings", "export", "csv"):
        assert ben.get(f"{books['page']}/{path}").status_code == 403, path
    before = rows("SELECT * FROM items")
    for path in ("", "/delete", "/got", "/want", "/photos", "/pick"):
        assert ben.post(f"/items/{books['wanted']}{path}", data={"title": "x"}).status_code == 404, path
    assert rows("SELECT * FROM items") == before
    # Once it's owned, they can't see it any more.
    ann.post(f"/items/{books['wanted']}/got")
    assert ben.get(f"/items/{books['wanted']}").status_code == ben.get(f"/images/{photos[books['wanted']]}").status_code == 404
    assert ben.post(f"{books['page']}/leave").status_code == 303
    assert ben.get(books["list"]).status_code == 404


def test_the_owner_never_sees_a_gift_mark(ann, ben, books):
    item = books["wanted"]
    share(ann, books["id"], "edit")
    pages = ["/", books["page"], books["page"] + "?view=list", books["list"], f"{books['page']}/settings", f"/items/{item}", f"/items/{item}/edit",
             f"{books['page']}/csv", f"{books['page']}/export", "/users", "/account", "/inked"]
    before = {page: ann.get(page).text for page in pages}
    refused = ann.post(f"/items/{item}/gift"), ann.post(f"/items/{item}/gift/undo")
    assert ben.post(f"/items/{item}/gift").status_code == 303
    assert len(rows("SELECT * FROM gifts")) == 1
    assert {page: ann.get(page).text for page in pages} == before
    again = ann.post(f"/items/{item}/gift"), ann.post(f"/items/{item}/gift/undo")
    assert [(r.status_code, r.text) for r in again] == [(r.status_code, r.text) for r in refused]
    assert refused[0].status_code == 403 and len(rows("SELECT * FROM gifts")) == 1
    # Pressing Got it by mistake and undoing it gives nothing away, and keeps the mark.
    ann.post(f"/items/{item}/got")
    assert "getting" not in ann.get(f"/items/{item}?got=1").text
    ann.post(f"/items/{item}/want")
    assert "You&#39;re getting this" in ben.get(books["list"]).text or "You're getting this" in ben.get(books["list"]).text


def test_a_gift_is_only_taken_once(ann, ben, cat, books):
    gift = f"/items/{books['wanted']}/gift"
    share(ann, books["id"], "wishlist")
    share(ann, books["id"], "view", person=3)
    assert ben.post(gift).status_code == cat.post(gift).status_code == 303
    assert rows("SELECT * FROM gifts") == [{"item_id": books["wanted"], "user_id": 2}]
    assert "You're getting this" in ben.get(books["list"]).text
    for page in (books["list"], f"/items/{books['wanted']}"):
        text = cat.get(page).text
        assert "Someone's getting this" in text and "Ben" not in text and f'action="{gift}' not in text
    cat.post(f"{gift}/undo")
    assert len(rows("SELECT * FROM gifts")) == 1   # not theirs to undo
    ben.post(f"{gift}/undo")
    assert rows("SELECT * FROM gifts") == []
    assert ben.post(f"/items/{books['owned']}/gift").status_code == 404
    assert cat.post(f"/items/{books['owned']}/gift").status_code == 409


@pytest.mark.parametrize("how", ["stop", "leave", "turn off"])
def test_losing_access_frees_a_gift(ann, ben, books, how):
    share(ann, books["id"], "wishlist")
    ben.post(f"/items/{books['wanted']}/gift")
    if how == "stop":
        ann.post(f"{books['page']}/shares/2/remove")
    elif how == "leave":
        ben.post(f"{books['page']}/leave")
    else:
        ann.post("/users/2/active", data={"active": "0"})
    assert rows("SELECT * FROM gifts") == []


def test_the_wishlist_choice_is_kept_while_adding(ann):
    records, _ = new_collection(ann, "2-records")
    page = ann.get(f"/collections/{records}/lookup?wanted=1").text
    assert '<input type="hidden" name="wanted" value="1">' in page and re.search(r'items/new\?[^"]*wanted=1', page)
    assert "Add to wishlist</button>" in ann.get(f"/collections/{records}/items/new?wanted=1").text
    assert "Add to wishlist instead" in ann.get(f"/collections/{records}/items/new").text


def test_older_shares_survive_the_update(tmp_path):
    connection = db.connect(tmp_path / "old.db")
    for file in db.MIGRATIONS[:11]:
        connection.executescript(file.read_text("utf-8"))
    connection.executescript("""INSERT INTO users (id, username, display_name, password_hash, role) VALUES (1, 'a', 'A', '', 'member'), (2, 'b', 'B', '', 'member');
        INSERT INTO collections (id, owner_id, name) VALUES (5, 1, 'Books'); INSERT INTO items (collection_id, title) VALUES (5, 'One');
        INSERT INTO shares VALUES (5, 2, 'edit');""")
    connection.executescript(db.MIGRATIONS[11].read_text("utf-8"))
    assert [tuple(r) for r in connection.execute("SELECT * FROM shares")] == [(5, 2, "edit")]
    assert connection.execute("SELECT wanted FROM items").fetchone()[0] == 0
