"""Connecting with one-time links, and what ends when people disconnect."""
import re

from app import db, manage, people
from conftest import PASSWORD, browser, new_collection, rows
from test_sharing import share


def link(client):
    reply = client.post("/people")
    assert reply.status_code == 200
    return re.search(r'value="https://test(/connect/[\w-]+)"', reply.text)[1]


def pairs():
    return {(r["user_id"], r["other_id"]) for r in rows("SELECT * FROM connections")}


def test_connecting(ann, ben):
    path = link(ann)
    assert "Connect with Ann?" in ben.get(path).text and pairs() == set()   # opening it isn't enough
    assert ben.post(path).status_code == 303
    assert pairs() == {(1, 2), (2, 1)}
    assert "<b>Ben</b>" in ann.get("/people").text and "<b>Ann</b>" in ben.get("/people").text
    # It worked once, and isn't kept anywhere.
    assert ben.get(path).status_code == ben.post(path).status_code == 410
    assert "/connect/" not in ann.get("/people").text


def test_links_that_do_not_work(ann, ben):
    path = link(ann)
    assert "This is your own link" in ann.get(path).text
    assert ann.post(path).status_code == 409
    ben.post("/people/links/1/cancel")   # someone else's
    assert ben.get(path).status_code == 200
    ann.post("/people/links/1/cancel")
    assert ben.post(path).status_code == 410

    old = link(ann)
    connection = db.connect()
    connection.execute("UPDATE invites SET expires_at = datetime('now', '-1 minute')")
    connection.commit()
    assert ben.post(old).status_code == 410 and "Cancel link" not in ann.get("/people").text
    assert ben.get("/connect/nonsense").status_code == 410
    assert pairs() == set()


def test_a_link_from_an_account_that_was_turned_off(ann, ben):
    path = link(ben)
    ann.post("/users/2/active", data={"active": "0"})
    assert ann.post(path).status_code == 410


def test_signing_in_comes_back_to_the_link(ann, ben):
    path, visitor = link(ann), browser()
    where = visitor.get(path).headers["location"]
    assert where.startswith("/login?next=") and visitor.post(path).status_code == 303 and pairs() == set()
    assert "Ann" not in visitor.get(where).text   # nothing is given away before signing in
    assert visitor.post("/login", data={"username": "ben", "password": PASSWORD, "next": path}).headers["location"] == path


def test_only_so_many_links(ann):
    for _ in range(people.MOST_LINKS):
        link(ann)
    assert ann.post("/people").status_code == 409


def test_the_link_itself_is_not_stored(ann):
    token = link(ann).split("/")[-1]
    assert token not in str(rows("SELECT * FROM invites"))


def test_a_backup_does_not_bring_back_links(ann, ben):
    path = link(ann)
    file = manage.backup(keep=14)
    ben.post(path)
    manage.restore(file)
    assert rows("SELECT * FROM invites") == []


def test_strangers_stay_strangers(ann, ben):
    """Nobody but an admin can find out who else has an account."""
    mine, _ = new_collection(ben)
    for page in ("/people", f"/collections/{mine}/settings", "/account"):
        assert "Ann" not in ben.get(page).text
    known = ben.post(f"/collections/{mine}/shares", data={"person": "1", "permission": "view"})
    unknown = ben.post(f"/collections/{mine}/shares", data={"person": "99", "permission": "view"})
    assert known.status_code == unknown.status_code == 422 and known.text == unknown.text


def test_disconnecting_ends_sharing_both_ways(ann, ben):
    anns, _ = new_collection(ann)
    bens, _ = new_collection(ben)
    share(ann, anns, "view")
    share(ben, bens, "edit", person=1)
    ann.post(f"/collections/{anns}/items", data={"title": "Wanted", "wanted": "1"})
    ben.post("/items/1/gift")
    assert len(rows("SELECT * FROM shares")) == 2 and len(rows("SELECT * FROM gifts")) == 1
    ben.post("/people/1/disconnect")
    assert pairs() == set() and rows("SELECT * FROM shares") == rows("SELECT * FROM gifts") == []
    assert ben.get(f"/collections/{anns}").status_code == ann.get(f"/collections/{bens}").status_code == 404
    assert len(rows("SELECT * FROM collections")) == 2


def test_a_new_account_can_start_connected(ann):
    ann.post("/users", data={"username": "cat", "display_name": "Cat", "password": PASSWORD, "connect": "1"})
    ann.post("/users", data={"username": "dan", "display_name": "Dan", "password": PASSWORD})
    assert pairs() == {(1, 3), (3, 1)}


def test_people_who_already_share_stay_connected(tmp_path):
    connection = db.connect(tmp_path / "old.db")
    for file in db.MIGRATIONS[:12]:
        connection.executescript(file.read_text("utf-8"))
    connection.executescript("""INSERT INTO users (id, username, display_name, password_hash, role) VALUES (1, 'a', 'A', '', 'member'), (2, 'b', 'B', '', 'member'), (3, 'c', 'C', '', 'member');
        INSERT INTO collections (id, owner_id, name) VALUES (5, 1, 'Books'), (6, 1, 'Pens'), (7, 2, 'Inks');
        INSERT INTO shares VALUES (5, 2, 'edit'), (6, 2, 'view'), (7, 1, 'view');""")
    connection.executescript(db.MIGRATIONS[12].read_text("utf-8"))
    assert {tuple(r) for r in connection.execute("SELECT * FROM connections")} == {(1, 2), (2, 1)}


def test_an_admin_can_open_sharing_to_everyone(ann, ben):
    anns, _ = new_collection(ann)
    bens, _ = new_collection(ben)
    shares = f"/collections/{bens}/shares"
    assert ben.post("/users/sharing", data={"who": "everyone"}).status_code == 403
    assert ben.post(shares, data={"person": "1", "permission": "view"}).status_code == 422

    ann.post("/users/sharing", data={"who": "everyone"})
    assert "Ann (ann)" in ben.get(f"/collections/{bens}/settings").text and "<b>Ann</b>" in ben.get("/people").text
    assert "Disconnect" not in ben.get("/people").text and "Make a link" not in ben.get("/people").text
    assert rows("SELECT * FROM shares") == []   # turning it on shares nothing
    assert ben.post(shares, data={"person": "1", "permission": "view"}).status_code == 303
    assert ben.post(shares, data={"person": "2", "permission": "view"}).status_code == 422   # still not with yourself

    ann.post("/users/sharing", data={"who": "nonsense"})
    assert people.open_to_all(db.connect())


def test_going_back_to_connections_keeps_what_is_shared(ann, ben):
    ann.post("/users", data={"username": "cat", "display_name": "Cat", "password": PASSWORD})
    ann.post("/users/sharing", data={"who": "everyone"})
    bens, _ = new_collection(ben)
    ben.post(f"/collections/{bens}/shares", data={"person": "1", "permission": "edit"})
    ann.post("/users/sharing", data={"who": "connected"})
    assert pairs() == {(1, 2), (2, 1)}
    assert ann.get(f"/collections/{bens}").status_code == 200
    assert "Cat" not in ben.get("/people").text and "Disconnect from Ann" in ben.get("/people").text
