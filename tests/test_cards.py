"""Checklists, who can use them, adding a stack of cards, and what's missing from a set. Ann is an admin (1), Ben isn't (2)."""
import io
import json

import pytest
from PIL import Image

from app import checklists, db
from conftest import add, browser, new_collection, rows
from test_family import grown_up, kid
from test_sharing import connect, share

HOOPS = "1 Ann Archer, Boston Celtics\n2 Bo Banks, Miami Heat RC\n3 Cy Cole, Miami Heat"


def paste(client, name="Hoops", year="1990", cards=HOOPS):
    reply = client.post("/checklists", data={"name": name, "year": year, "cards": cards, "save": "1"})
    assert reply.status_code == 303, reply.text
    return int(reply.headers["location"].split("/")[-1])


def stack(client, collection, number, checklist=None, **more):
    where = {"checklist": checklist} if checklist else {"set": "Hoops", "year": "1990"}
    return client.post(f"/collections/{collection}/stack", data={**where, "number": number, **more})


def saved(collection):
    """Each card as (number, player, team, rookie, quantity, wanted)."""
    ids = {r["label"]: str(r["id"]) for r in rows("SELECT * FROM fields WHERE collection_id = ?", collection)}
    return [tuple(json.loads(r["custom"]).get(ids[k]) if k in ids else r[k] for k in ("Card number", "title", "Team", "Rookie", "quantity", "wanted"))
            for r in rows("SELECT * FROM items WHERE collection_id = ? ORDER BY id", collection)]


# ---------- Reading what's pasted ----------

@pytest.mark.parametrize("line, number, player, team, rookie", [
    ("23 Michael Jordan, Chicago Bulls", "23", "Michael Jordan", "Chicago Bulls", False),
    ("23 Michael Jordan", "23", "Michael Jordan", "", False),
    ("#23 Michael Jordan - Chicago Bulls", "23", "Michael Jordan", "Chicago Bulls", False),
    ("23. Michael Jordan – Chicago Bulls (RC)", "23", "Michael Jordan", "Chicago Bulls", True),
    ("23 - Michael Jordan, Chicago Bulls RC", "23", "Michael Jordan", "Chicago Bulls", True),
    ("23 Michael Jordan RC, Chicago Bulls", "23", "Michael Jordan", "Chicago Bulls", True),
    ("23\tMichael Jordan\tChicago Bulls\tRC", "23", "Michael Jordan", "Chicago Bulls", True),
    ("23 | Michael Jordan | Chicago Bulls", "23", "Michael Jordan", "Chicago Bulls", False),
    ('23,"Michael Jordan",Chicago Bulls', "23", "Michael Jordan", "Chicago Bulls", False),
    ("RC-12 Kareem Abdul-Jabbar, Los Angeles Lakers", "RC-12", "Kareem Abdul-Jabbar", "Los Angeles Lakers", False),
    ("5 Tim Hardaway, Jr., New York Knicks", "5", "Tim Hardaway, Jr.", "New York Knicks", False),
    ("5 Tim Hardaway, Jr.", "5", "Tim Hardaway, Jr.", "", False),
    ("7 Marc Marcus", "7", "Marc Marcus", "", False),
    ("10a Checklist", "10a", "Checklist", "", False)])
def test_reading_a_line(line, number, player, team, rookie):
    card = checklists.read_line(line)
    assert (card["number"], card["player"], card["team"], card["rookie"]) == (number, player, team, rookie)
    assert checklists.read(checklists.as_text([card]))[0] == [card]   # changing a checklist doesn't alter it


def test_lines_that_are_not_cards_are_shown():
    cards, left_out = checklists.read("Base set\n\n1 Ann Archer\n#001 Somebody Else\n2\n" + "3 " + "x" * 300)
    assert [c["number"] for c in cards] == ["1"] and left_out[:3] == ["Base set", "#001 Somebody Else", "2"] and len(left_out) == 4


def test_nothing_is_saved_until_it_has_been_checked(ann):
    page = ann.post("/checklists", data={"name": "Hoops", "year": "1990", "cards": HOOPS + "\nnonsense"})
    assert "3 cards found" in page.text and "nonsense</li>" in page.text and rows("SELECT * FROM checklists") == []
    for bad in ({"name": ""}, {"year": "19"}, {"cards": "nonsense"}, {"cards": "1 x\n" * 76_000}):
        assert ann.post("/checklists", data={"name": "Hoops", "year": "1990", "cards": HOOPS, "save": "1", **bad}).status_code == 422
    assert rows("SELECT * FROM checklists") == []


# ---------- Who can use one ----------

def test_only_your_people_can_use_it_until_an_admin_approves(ann, ben):
    cat, cat_id = grown_up("cat")
    connect(2, cat_id)
    hoops = paste(ben)
    assert cat.get(f"/checklists/{hoops}").status_code == 200
    # An admin can't see it, or approve it, until it's suggested.
    assert ann.get(f"/checklists/{hoops}").status_code == ann.post(f"/checklists/{hoops}/approve", data={"revision": "1"}).status_code == 404
    connect(1, 2)
    assert ann.post(f"/checklists/{hoops}/approve", data={"revision": "1"}).status_code == 409
    ann.post("/people/2/disconnect")
    assert cat.post(f"/checklists/{hoops}/suggest", data={"suggest": "1"}).status_code == 403
    assert ben.post(f"/checklists/{hoops}/suggest", data={"suggest": "1"}).status_code == 303
    assert "Checklists to check (1)" in ann.get("/").text or "Checklists to check (1)" in ann.get("/account").text
    assert "Checklists to check" not in ben.get("/account").text
    cards, _ = new_collection(ann, "5-trading-cards")
    assert "3 cards" not in ann.get(f"/collections/{cards}/stack").text   # Ann can read it, but isn't offered it yet
    dee, _ = grown_up("dee")
    assert dee.get(f"/checklists/{hoops}").status_code == 404
    assert ben.post(f"/checklists/{hoops}/approve", data={"revision": "1"}).status_code == 403
    assert ann.post(f"/checklists/{hoops}/approve", data={"revision": "1"}).status_code == 303
    page = dee.get(f"/checklists/{hoops}").text + dee.get("/checklists").text
    assert "Ann Archer" in page and "Ben" not in page   # strangers aren't told who added it


def test_an_approved_checklist_cannot_be_swapped(ann, ben):
    hoops = paste(ben)
    ben.post(f"/checklists/{hoops}/suggest", data={"suggest": "1"})
    change = {"name": "Hoops", "year": "1990", "cards": "1 Something Rude", "save": "1"}
    ben.post(f"/checklists/{hoops}/edit", data=change)
    assert ann.post(f"/checklists/{hoops}/approve", data={"revision": "1"}).status_code == 409   # not what Ann read
    ann.post(f"/checklists/{hoops}/approve", data={"revision": "2"})
    for path, data in (("edit", change), ("delete", {}), ("suggest", {"suggest": "0"}), ("decline", {})):
        assert ben.post(f"/checklists/{hoops}/{path}", data=data).status_code == 403, path
    assert ann.post(f"/checklists/{hoops}/edit", data=change).status_code == 303
    ann.post(f"/checklists/{hoops}/decline")   # Ben has it back, and Ann no longer sees it
    assert ann.get(f"/checklists/{hoops}").status_code == 404 and ben.post(f"/checklists/{hoops}/delete").status_code == 303


def test_children_only_see_family_or_approved_ones(ann, ben):
    max_, max_id = kid(ben, "max")
    connect(1, 2)
    anns, bens = paste(ann, "Fleer"), paste(ben)
    assert max_.get(f"/checklists/{bens}").status_code == 200 and max_.get(f"/checklists/{anns}").status_code == 404
    assert "Fleer" not in max_.get("/checklists").text
    maxs = paste(max_, "Skybox")
    assert ben.get(f"/checklists/{maxs}").status_code == 200 and ann.get(f"/checklists/{maxs}").status_code == 404
    ann.post(f"/checklists/{anns}/approve", data={"revision": "1"})   # an admin's own needs no suggestion
    assert max_.get(f"/checklists/{anns}").status_code == 200


def test_signing_in_is_needed(ann):
    paste(ann)
    for path in ("/checklists", "/checklists/new", "/checklists/1", "/checklists/1/edit"):
        assert browser().get(path).status_code == 303


# ---------- Adding a stack ----------

def test_a_stack_with_a_checklist(ann):
    cards, _ = new_collection(ann, "5-trading-cards")
    hoops = paste(ann)
    for number in ("1", "#02"):
        assert stack(ann, cards, number, hoops).status_code == 303
    page = stack(ann, cards, "99", hoops)
    assert page.status_code == 422 and "isn&#39;t in this checklist" in page.text
    assert stack(ann, cards, "99", hoops, player="Zed Zane", team="Utah Jazz").status_code == 303
    assert stack(ann, cards, "", hoops).status_code == 422
    assert saved(cards) == [("1", "Ann Archer", "Boston Celtics", False, 1, 0), ("2", "Bo Banks", "Miami Heat", True, 1, 0), ("99", "Zed Zane", "Utah Jazz", False, 1, 0)]
    added = ann.get(stack(ann, cards, "3", hoops).headers["location"]).text
    assert "Added <b>Cy Cole</b>" in added and "Latest from this set" in added
    assert ann.get(f"/collections/{cards}?view=binder").status_code == 200


def test_a_stack_without_a_checklist(ann):
    cards, _ = new_collection(ann, "5-trading-cards")
    assert "Who&#39;s on card 7?" in stack(ann, cards, "7").text and saved(cards) == []
    stack(ann, cards, "7", player="Dee Dunn", rookie="1")
    assert saved(cards) == [("7", "Dee Dunn", None, True, 1, 0)]


def test_a_card_you_already_have(ann):
    cards, _ = new_collection(ann, "5-trading-cards")
    hoops = paste(ann)
    stack(ann, cards, "1", hoops)
    page = stack(ann, cards, "1", hoops)
    assert page.status_code == 409 and "You already have card 1" in page.text and len(saved(cards)) == 1
    assert "You now have 2" in ann.get(stack(ann, cards, "1", hoops, again="more").headers["location"]).text
    stack(ann, cards, "1", hoops, again="separate")
    assert [c[4] for c in saved(cards)] == [2, 1]
    assert stack(ann, cards, "1", hoops, parallel="Silver").status_code == 303   # a different card
    assert stack(ann, cards, "1", again="separate").status_code == 303   # no checklist and no player typed
    assert {c[1] for c in saved(cards)} == {"Ann Archer"}


def test_a_wanted_card_moves_into_the_collection(ann, ben):
    cards, _ = new_collection(ann, "5-trading-cards")
    hoops = paste(ann)
    want = lambda: ann.post(f"/collections/{cards}/sets/{hoops}/want", data={"number": "2"})
    assert want().status_code == want().status_code == 303
    assert saved(cards) == [("2", "Bo Banks", "Miami Heat", True, 1, 1)]   # once, however often it's pressed
    share(ann, cards, "view")
    ben.post("/items/1/gift")
    page = ann.get(stack(ann, cards, "2", hoops).headers["location"]).text
    assert "was on the wishlist" in page and "gift" not in page.casefold()
    assert saved(cards) == [("2", "Bo Banks", "Miami Heat", True, 1, 0)]


def test_front_and_back_photos(ann):
    cards, _ = new_collection(ann, "5-trading-cards")
    stack(ann, cards, "1", player="Ann Archer")
    picture = io.BytesIO()
    Image.new("RGB", (9, 9)).save(picture, "PNG")
    for kind in ("back", "front"):
        assert ann.post("/items/1/photos", data={"kind": kind}, files={"photos": ("a.png", picture.getvalue())}).status_code == 303
    assert [r["kind"] for r in rows("SELECT * FROM images ORDER BY position")] == ["front", "back"]   # the front shows, whichever came first
    assert "Front ✓" in ann.get(f"/collections/{cards}/stack?set=Hoops&year=1990").text


def test_other_required_fields_and_collections(ann, ben):
    books, _ = new_collection(ann)
    for path in ("stack", "sets"):
        assert ann.get(f"/collections/{books}/{path}").status_code == 409
    cards, f = new_collection(ann, "5-trading-cards")
    grade = f["Condition or grade"][1:]
    ann.post(f"/fields/{grade}", data={"label": "Grade", "required": "1"})
    page = stack(ann, cards, "1", player="Ann Archer")
    assert page.status_code == 422 and "Grade: This one is required." in page.text and saved(cards) == []
    # Renaming a field doesn't matter.
    ann.post(f"/fields/{grade}", data={"label": "Grade"})
    ann.post(f"/fields/{f['Card number'][1:]}", data={"label": "No."})
    assert stack(ann, cards, "1", player="Ann Archer").status_code == 303
    assert stack(ann, cards, "1", 99).status_code == 404


# ---------- What's missing ----------

def test_missing_cards(ann, ben):
    cards, f = new_collection(ann, "5-trading-cards")
    hoops = paste(ann)
    add(ann, cards, title="Ann A.", **{f["Brand and set"]: " hoops ", f["Year"]: "1990", f["Card number"]: "001"})   # typed in by hand
    stack(ann, cards, "1", hoops, parallel="Silver")
    stack(ann, cards, "1", player="Different year", year="1991")
    sets = ann.get(f"/collections/{cards}/sets").text
    assert "1 of 3" in sets and "1991 Hoops" in sets
    page = ann.get(f"/collections/{cards}/sets/{hoops}").text
    missing = page.split("Missing")[1].split("in the collection")[0]
    assert "Bo Banks" in missing and "Cy Cole" in missing and "Ann Archer" not in missing
    share(ann, cards, "view")
    assert "1 of 3" in ben.get(f"/collections/{cards}/sets").text and "/want" not in ben.get(f"/collections/{cards}/sets/{hoops}").text
    before = saved(cards)
    ann.post(f"/checklists/{hoops}/delete")
    assert saved(cards) == before and "1 card" in ann.get(f"/collections/{cards}/sets").text


def test_cards_from_before_checklists_are_recognised(ann):
    """The same update that runs on the live database."""
    cards, _ = new_collection(ann, "5-trading-cards")
    connection = db.connect()
    connection.execute("UPDATE fields SET lookup_key = NULL")
    update = next(f for f in db.MIGRATIONS if f.name.startswith("016")).read_text("utf-8")
    connection.execute(update[update.index("UPDATE fields"):])
    connection.commit()
    connection.close()
    assert ann.get(f"/collections/{cards}/stack").status_code == 200
    assert len(rows("SELECT * FROM fields WHERE lookup_key LIKE 'card_%'")) == 6
