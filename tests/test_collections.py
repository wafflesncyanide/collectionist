import json

from conftest import add, new_collection, rows, titles


def custom(item):
    return json.loads(rows("SELECT custom FROM items WHERE id = ?", item)[0]["custom"])


def test_every_starter_works(ann):
    from app.routes.collections import STARTERS
    assert len(STARTERS) == 7
    for starter in STARTERS:
        collection, _ = new_collection(ann, starter)
        add(ann, collection, title="Thing")
        for address in ("", "?view=list", "/settings", "/items/new"):
            assert ann.get(f"/collections/{collection}{address}").status_code == 200


def test_renaming_a_field_keeps_its_values(ann):
    collection, fields = new_collection(ann)
    item = add(ann, collection, title="Dune-ish", **{fields["Genre"]: "Sci-fi"})
    field = fields["Genre"][1:]
    assert ann.post(f"/fields/{field}", data={"label": "Kind of story"}).status_code == 303
    page = ann.get(f"/items/{item}").text
    assert "Kind of story" in page and "Sci-fi" in page and ">Genre<" not in page
    assert titles(ann, collection, f"f{field}=sci") == ["Dune-ish"]


def test_renaming_and_removing_choices(ann):
    collection, fields = new_collection(ann)
    field = fields["Format"][1:]
    old = json.loads(rows("SELECT options FROM fields WHERE id = ?", field)[0]["options"])
    a = add(ann, collection, title="A", **{fields["Format"]: old[0]})
    b = add(ann, collection, title="B", **{fields["Format"]: old[1]})
    c = add(ann, collection, title="C", **{fields["Format"]: old[2]})
    # Swap the first two names, clear the third, add one.
    ann.post(f"/fields/{field}", data={"label": "Format", "option": [old[1], old[0], "", *old[3:]], "more": "Scroll\n\nScroll"})
    assert (custom(a)[field], custom(b)[field], custom(c)[field]) == (old[1], old[0], old[2])
    assert json.loads(rows("SELECT options FROM fields WHERE id = ?", field)[0]["options"]) == [old[1], old[0], *old[3:], "Scroll"]
    # An item keeps a removed choice when it's edited.
    assert ann.post(f"/items/{c}", data={"title": "C2", fields["Format"]: old[2]}).status_code == 303
    assert custom(c)[field] == old[2]


def test_renaming_the_picked_choice_still_works(ann):
    collection, fields = new_collection(ann)
    field, options = fields["Read status"][1:], ["Unread", "Reading now", "Finished", "Gave up"]
    ann.post(f"/fields/{field}", data={"label": "Status", "option": options, "role": "status", "pick_value": "Reading"})
    item = add(ann, collection, title="A")
    ann.post(f"/items/{item}/pick")
    assert custom(item)[field] == "Reading now"


def test_hiding_keeps_values_and_deleting_needs_hiding_first(ann):
    collection, fields = new_collection(ann)
    field = fields["Series"][1:]
    item = add(ann, collection, title="A", **{fields["Series"]: "Tidewake"})
    assert ann.post(f"/fields/{field}/delete").status_code == 409
    ann.post(f"/fields/{field}/hidden", data={"hidden": "1"})
    assert "Tidewake" not in ann.get(f"/items/{item}").text
    assert titles(ann, collection, "q=tidewake") == []
    ann.post(f"/items/{item}", data={"title": "A, edited while hidden"})
    ann.post(f"/fields/{field}/hidden", data={"hidden": "0"})
    assert "Tidewake" in ann.get(f"/items/{item}").text
    ann.post(f"/fields/{field}/hidden", data={"hidden": "1"})
    assert ann.post(f"/fields/{field}/delete").status_code == 303
    assert field not in custom(item)


def test_adding_moving_and_role(ann):
    collection, fields = new_collection(ann)
    ann.post(f"/collections/{collection}/fields", data={"label": "Translator", "type": "text"})
    assert ann.post(f"/collections/{collection}/fields", data={"label": "Bad", "type": "dropdown"}).status_code == 422
    new = rows("SELECT * FROM fields WHERE label = 'Translator'")[0]
    ann.post(f"/fields/{new['id']}/move", data={"to": "up"})
    order = [r["label"] for r in rows("SELECT label FROM fields WHERE collection_id = ? ORDER BY position", collection)]
    assert order[-2:] == ["Translator", "ISBN"]
    ann.post(f"/fields/{new['id']}", data={"label": "Translator", "role": "subtitle"})
    assert [r["label"] for r in rows("SELECT label FROM fields WHERE role = 'subtitle'")] == ["Translator"]
    ann.post(f"/fields/{new['id']}", data={"label": "Translator", "role": "color"})   # wrong type for that role
    assert rows("SELECT label FROM fields WHERE role = 'color'") == []


def test_deleting_a_collection_needs_its_name(ann):
    collection, _ = new_collection(ann)
    add(ann, collection, title="A", tags="one")
    assert ann.post(f"/collections/{collection}/delete", data={"confirm": "books"}).status_code == 422
    assert ann.post(f"/collections/{collection}/delete", data={"confirm": "Books"}).status_code == 303
    assert rows("SELECT * FROM items") == rows("SELECT * FROM fields") == []
