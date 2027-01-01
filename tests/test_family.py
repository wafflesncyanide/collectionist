"""Child accounts: joining, who they can share with, what their adults can do, and becoming a regular account.

Ann (an admin, 1) and Ben (2) are adults. `kid` makes children, numbered from 3.
"""
import random
import re

import pytest

from app import db, family, people
from app.routes.users import create
from conftest import PASSWORD, add, browser, new_collection, rows, sign_in
from test_sharing import connect


def invite(adult):
    return re.search(r'value="https://test(/join/[\w-]+)"', adult.post("/people/children").text)[1]


def details(name, **changes):
    return {"display_name": name.title(), "username": name, "password": PASSWORD, "again": PASSWORD, **changes}


def kid(adult, name):
    """Returns the child's browser and ID."""
    child = browser()
    assert child.post(invite(adult), data=details(name)).status_code == 303
    return child, rows("SELECT id FROM users WHERE username = ?", name)[0]["id"]


def grown_up(name):
    connection = db.connect()
    assert create(connection, name, name.title(), PASSWORD, "member") is None
    connection.commit()
    connection.close()
    return sign_in(name), rows("SELECT id FROM users WHERE username = ?", name)[0]["id"]


def tick(adult, person, on=True):
    return adult.post(f"/people/{person}/family", data={"family": "1" if on else "0"}).status_code


def try_share(owner, person, collection=None):
    collection = collection or new_collection(owner)[0]
    return owner.post(f"/collections/{collection}/shares", data={"person": person, "permission": "view"}).status_code == 303


# ---------- Joining ----------

def test_a_child_joins(ann, ben):
    path, visitor = invite(ben), browser()
    page = visitor.get(path)
    assert page.status_code == 200 and "Ben invited you" in page.text
    for bad in ({"again": "different password"}, {"password": "short", "again": "short"}, {"username": "ann"}, {"display_name": ""}):
        assert visitor.post(path, data=details("max", **bad)).status_code == 422
    reply = visitor.post(path, data=details("max"))
    assert reply.headers["location"] == "/" and visitor.get("/").status_code == 303
    assert rows("SELECT role FROM users WHERE username = 'max'") == [{"role": "child"}]
    assert rows("SELECT * FROM guardians") == [{"child_id": 3, "adult_id": 2}]
    assert visitor.get(path).status_code == browser().post(path, data=details("mia")).status_code == 410
    assert "<b>Max</b>" in ben.get("/people").text and "Max" not in ann.get("/people").text


def test_an_adult_can_set_it_up_for_them(ben):
    path = invite(ben)
    assert "signed in as Ben" in ben.get(path).text
    assert ben.post(path, data=details("max")).headers["location"] == "/people"
    assert "Change your password" in ben.get("/account").text and "signed in as ben" in ben.get("/account").text


def test_links_only_do_their_own_job(ann, ben):
    child = invite(ann)
    adult = re.search(r'value="https://test(/connect/[\w-]+)"', ann.post("/people").text)[1]
    assert ben.get(child.replace("join", "connect")).status_code == 410
    assert browser().post(adult.replace("connect", "join"), data=details("max")).status_code == 410
    assert len(rows("SELECT * FROM users")) == 2


def test_admins_can_turn_invites_off(ann, ben):
    path = invite(ben)
    assert ben.post("/users/invites").status_code == 403
    ann.post("/users/invites")
    assert browser().get(path).status_code == 410 and ben.post("/people/children").status_code == 403
    assert "Invite a child" not in ben.get("/people").text
    ann.post("/users/invites", data={"child_invites": "1"})
    assert "Invite a child" in ben.get("/people").text


# ---------- What a child can do ----------

def test_a_child_has_their_own_collections(ben):
    max_, _ = kid(ben, "max")
    collection, _ = new_collection(max_, "5-trading-cards")
    item = add(max_, collection, title="Rookie card")
    assert max_.get(f"/items/{item}").status_code == 200
    assert ben.get(f"/collections/{collection}").status_code == 404   # private, even from their adult
    assert try_share(max_, 2, collection) and ben.get(f"/collections/{collection}").status_code == 200


def test_what_a_child_cannot_do(ann, ben):
    max_, _ = kid(ben, "max")
    link = re.search(r'value="https://test(/connect/[\w-]+)"', ann.post("/people").text)[1]
    records, _ = new_collection(max_, "2-records")
    for path in ("/people", "/people/children", "/people/2/family", "/people/2/disconnect", link, "/account/discogs", "/account/discogs/remove",
                 f"/collections/{records}/wants-link", "/children/3/graduate", "/children/3/active", "/children/3/adults", "/children/3/password", "/children/3/leave",
                 "/users/3/graduate", "/users/sharing", "/users/invites"):
        assert max_.post(path, data={"family": "1", "name": "x"}).status_code == 403, path
    assert max_.get(f"/collections/{records}/wants").status_code == 403
    inks, _ = new_collection(max_, "4-inks")
    assert max_.get(f"/collections/{inks}/find-ink").status_code == 403 and max_.post(f"/collections/{inks}/find-ink/token").status_code == 403
    assert "find-ink" not in max_.get(f"/collections/{inks}").text + max_.get(f"/collections/{inks}/items/new").text
    for page in ("/account", "/people", f"/collections/{records}", f"/collections/{records}/settings"):
        text = max_.get(page).text
        assert "want list" not in text and "Mark as family" not in text and "Make a link" not in text and "Disconnect" not in text, page


# ---------- Who they can share with ----------

@pytest.mark.parametrize("everyone", [False, True])
def test_children_only_share_within_the_family(ann, ben, everyone):
    if everyone:
        ann.post("/users/sharing", data={"who": "everyone"})
    max_, max_id = kid(ben, "max")
    mia, mia_id = kid(ben, "mia")
    zoe, zoe_id = kid(ann, "zoe")
    connect(1, 2)
    assert try_share(max_, 2) and try_share(ben, max_id) and try_share(max_, mia_id)
    # Ann is connected to Ben, but isn't family.
    assert not try_share(max_, 1) and not try_share(ann, max_id) and not try_share(max_, zoe_id) and not try_share(zoe, max_id)
    for page in ("/people", f"/collections/{new_collection(ann)[0]}/settings"):
        assert "Max" not in ann.get(page).text
    assert "Ann" not in max_.get("/people").text and "Zoe" not in max_.get("/people").text

    assert tick(ben, 1) == 303
    assert try_share(max_, 1) and try_share(ann, max_id) and "Max" in ann.get("/people").text
    assert not try_share(max_, zoe_id)   # that takes both sets of adults
    assert tick(ann, max_id) == 303 and not try_share(zoe, max_id) and "Zoe" not in max_.get("/people").text
    assert tick(ben, zoe_id) == 404   # Ben can't tell that Zoe exists


def test_cousins_need_both_sides(ann, ben):
    connect(1, 2)
    max_, max_id = kid(ben, "max")
    zoe, zoe_id = kid(ann, "zoe")
    tick(ann, 2), tick(ben, 1)
    assert not try_share(max_, zoe_id)
    tick(ann, max_id)
    assert not try_share(zoe, max_id)
    tick(ben, zoe_id)
    assert try_share(max_, zoe_id) and try_share(zoe, max_id)
    tick(ben, zoe_id, on=False)
    assert rows("SELECT * FROM shares") == []


def test_unticking_ends_sharing_at_once(ann, ben):
    connect(1, 2)
    max_, max_id = kid(ben, "max")
    tick(ben, 1)
    bens, maxs = new_collection(ben)[0], new_collection(max_)[0]
    assert try_share(max_, 1, maxs) and try_share(ben, 1, bens)
    tick(ben, 1, on=False)
    assert ann.get(f"/collections/{maxs}").status_code == 404
    assert ann.get(f"/collections/{bens}").status_code == 200   # the adults' own sharing carries on


def test_disconnecting_ends_a_childs_sharing_too(ann, ben):
    connect(1, 2)
    max_, max_id = kid(ben, "max")
    tick(ben, 1)
    assert try_share(max_, 1) and try_share(ann, max_id)
    ann.post("/people/2/disconnect")
    assert rows("SELECT * FROM shares") == rows("SELECT * FROM family") == []


def test_a_second_adult_keeps_family_ticked(ann, ben):
    cat, cat_id = grown_up("cat")
    for pair in ((1, 2), (2, cat_id), (1, cat_id)):
        connect(*pair)
    max_, max_id = kid(ben, "max")
    assert cat.post(f"/children/{max_id}/password", data={"password": PASSWORD}).status_code == 404
    assert ben.post(f"/children/{max_id}/leave").status_code == 409   # a child always has an adult
    assert ben.post(f"/children/{max_id}/adults", data={"adult": cat_id}).status_code == 303
    tick(ben, 1), tick(cat, 1)
    assert try_share(max_, 1)
    tick(ben, 1, on=False)
    assert len(rows("SELECT * FROM shares")) == 1
    cat.post(f"/children/{max_id}/leave")
    assert rows("SELECT * FROM shares") == [] and rows("SELECT * FROM guardians") == [{"child_id": max_id, "adult_id": 2}]


def test_the_rules_hold_whatever_happens(ann, ben):
    """Makes hundreds of random changes, and checks after each that no child shares outside their family."""
    pick = random.Random(7)
    connection = db.connect()
    for n in range(8):
        create(connection, f"p{n}", f"P{n}", PASSWORD, "child" if n < 4 else "member")
    ids = [r["id"] for r in connection.execute("SELECT id FROM users")]
    for person in ids:
        connection.execute("INSERT INTO collections (owner_id, name) VALUES (?, 'Things')", (person,))
    for child in ids[2:6]:
        family.look_after(connection, pick.choice(ids[6:]), child)
    is_child = lambda i: connection.execute("SELECT role FROM users WHERE id = ?", (i,)).fetchone()["role"] == "child"
    shared = 0
    for _ in range(600):
        one, other = pick.sample(ids, 2)
        known = {p["id"] for p in people.known_to(connection, one)}
        assert (other in known) == (one in {p["id"] for p in people.known_to(connection, other)})   # always both ways
        do = pick.choice(["share"] * 5 + ["tick"] * 4 + ["untick", "connect", "connect", "disconnect", "mode", "graduate", "child", "adult", "leave"])
        if do == "share" and other in known:
            connection.execute("INSERT OR REPLACE INTO shares SELECT id, ?, 'view' FROM collections WHERE owner_id = ?", (other, one))
            shared += 1
        elif do in ("tick", "untick") and not is_child(one) and other in known:
            family.set_family(connection, one, other, do == "tick")
        elif do == "connect" and not is_child(one) and not is_child(other):
            people.connect(connection, one, other)
        elif do == "disconnect" and not is_child(one):
            people.disconnect(connection, one, other)
        elif do == "mode":
            people.set_open_to_all(connection, pick.random() < .5)
        elif do == "graduate" and is_child(one) and pick.random() < .4:
            family.graduate(connection, one, pick.random() < .5)
        elif do == "child" and not is_child(one) and not is_child(other) and not family.children_of(connection, one):
            family.make_child(connection, one, other)
        elif do == "adult" and is_child(one) and not is_child(other):
            family.look_after(connection, other, one)
        elif do == "leave" and is_child(one):
            for adult in family.adults_of(connection, one)[:1]:
                family.stop_looking_after(connection, adult["id"], one)
        for owner, person in connection.execute("SELECT owner_id, user_id FROM shares JOIN collections ON collections.id = collection_id"):
            for a, b in ((owner, person), (person, owner)):
                assert not is_child(a) or b in people.circle(connection, a), do
        assert not connection.execute("SELECT 1 FROM users WHERE (role = 'child') != (id IN (SELECT child_id FROM guardians))").fetchone(), do
    assert shared > 30   # it did test something


# ---------- What their adults can do ----------

def test_an_adult_manages_the_account(ann, ben):
    max_, max_id = kid(ben, "max")
    assert ben.post(f"/children/{max_id}/password", data={"password": "short"}).status_code == 422
    assert ben.post(f"/children/{max_id}/password", data={"password": "another long one"}).status_code == 200
    assert max_.get("/account").status_code == 303   # signed out
    assert browser().post("/login", data={"username": "max", "password": "another long one"}).status_code == 303
    ben.post(f"/children/{max_id}/active", data={"active": "0"})
    assert browser().post("/login", data={"username": "max", "password": "another long one"}).status_code == 401
    ben.post(f"/children/{max_id}/active", data={"active": "1"})
    assert rows("SELECT active FROM users WHERE id = ?", max_id) == [{"active": 1}]
    ann.post(f"/users/{max_id}/active", data={"active": "0"})
    assert ben.post(f"/children/{max_id}/active", data={"active": "1"}).status_code == 403
    for path in ("password", "active", "adults", "leave", "graduate"):
        assert ann.post(f"/children/{max_id}/{path}", data={"password": PASSWORD}).status_code == 404   # not Ann's child


# ---------- Becoming a regular account, and going back ----------

@pytest.mark.parametrize("by", ["adult", "admin"])
@pytest.mark.parametrize("keep", [True, False])
def test_graduating(ann, ben, by, keep):
    connect(1, 2)
    max_, max_id = kid(ben, "max")
    mia, mia_id = kid(ben, "mia")
    tick(ben, 1)
    collection, _ = new_collection(max_)
    for person in (1, 2, mia_id):
        assert try_share(max_, person, collection)
    path = f"/children/{max_id}/graduate" if by == "adult" else f"/users/{max_id}/graduate"
    assert (ben if by == "adult" else ann).post(path, data={"keep_family": "1"} if keep else {}).status_code == 303
    assert max_.get(f"/collections/{collection}").status_code == 200   # still signed in, with everything
    assert {r["user_id"] for r in rows("SELECT * FROM shares")} == ({1, 2, mia_id} if keep else {1, 2})
    assert max_.post("/people").status_code == 200 and max_.post("/people/children").status_code == 200
    assert ben.post(f"/children/{max_id}/password", data={"password": PASSWORD}).status_code == 404
    assert "Disconnect from Ben" in max_.get("/people").text


def test_an_admin_can_make_an_account_a_childs_again(ann, ben):
    connect(1, 2)
    max_, max_id = kid(ben, "max")
    ben.post(f"/children/{max_id}/graduate")
    connect(1, max_id)
    assert try_share(max_, 1) and try_share(max_, 2)
    assert ben.post(f"/users/{max_id}/child", data={"adult": 2}).status_code == 403
    for person, adult in ((max_id, max_id), (max_id, 99), (max_id, ""), (1, 2)):
        assert ann.post(f"/users/{person}/child", data={"adult": adult}).status_code == 422
    assert ann.post(f"/users/{max_id}/child", data={"adult": 2}).status_code == 303
    assert {r["user_id"] for r in rows("SELECT * FROM shares")} == {2}
    assert "looked after by Ben" in ann.get("/users").text
    assert ann.post("/users/2/child", data={"adult": 1}).status_code == 422   # Ben looks after a child
    ann.post(f"/users/{max_id}/child", data={"adult": 1})   # a different adult
    assert rows("SELECT * FROM guardians") == [{"child_id": max_id, "adult_id": 1}] and rows("SELECT * FROM shares") == []


def test_family_stays_when_sharing_needs_connections_again(ann, ben):
    ann.post("/users/sharing", data={"who": "everyone"})
    max_, max_id = kid(ben, "max")
    tick(ben, 1)
    assert try_share(max_, 1)
    ann.post("/users/sharing", data={"who": "connected"})
    assert len(rows("SELECT * FROM shares")) == 1 and "Ann" in ben.get("/people").text
