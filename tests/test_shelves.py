import json

from conftest import add, new_collection, rows, titles


def shelf(client, collection, name, **data):
    assert client.post(f"/collections/{collection}/shelves", data={"name": name, **data}).status_code == 303
    return rows("SELECT max(id) AS id FROM shelves")[0]["id"]


def books(client):
    collection, f = new_collection(client)
    status, genre = f["Read status"], f["Genre"]
    ids = [add(client, collection, title="Alpha", tags="lent", **{status: "Unread", genre: "Sci-fi"}),
           add(client, collection, title="Beta", **{status: "Finished", genre: "Sci-fi"}),
           add(client, collection, title="Gamma", **{status: "Unread", genre: "Food"})]
    return collection, f, ids


def test_a_shelf_you_fill_yourself(ann):
    collection, _, (a, b, c) = books(ann)
    mine = shelf(ann, collection, "Lend")
    see = lambda more="": titles(ann, collection, f"shelf={mine}{more}")
    assert see() == [] and "This shelf is empty" in ann.get(f"/collections/{collection}?shelf={mine}").text
    ann.post(f"/shelves/{mine}/items", data={"item": [c, a]})
    assert see() == ["Gamma", "Alpha"]                       # in the order added, not by name
    ann.post(f"/items/{b}/shelves", data={"shelf": mine})
    ann.post(f"/shelves/{mine}/order", data={"item": [b, a, c]})
    assert see() == ["Beta", "Alpha", "Gamma"] and see("&sort=title") == ["Alpha", "Beta", "Gamma"]
    assert see("&sort=shelf&dir=down") == ["Gamma", "Alpha", "Beta"] and see("&q=alph") == ["Alpha"]
    ann.post(f"/shelves/{mine}/items", data={"item": [a, c]})   # the rest keep their places
    assert see() == ["Alpha", "Gamma"]
    ann.post(f"/items/{a}/shelves")
    ann.post(f"/items/{c}/delete")
    assert see() == [] and rows("SELECT * FROM shelf_items") == [] and titles(ann, collection) == ["Alpha", "Beta"]


def test_items_from_elsewhere_are_ignored(ann, ben):
    collection, _, _ = books(ann)
    other, _, theirs = books(ben)
    mine = shelf(ann, collection, "Mine")
    ann.post(f"/shelves/{mine}/items", data={"item": [*theirs, "x", "9" * 30]})
    ann.post(f"/shelves/{mine}/order", data={"item": theirs})
    assert rows("SELECT * FROM shelf_items") == []
    assert ann.get(f"/collections/{new_collection(ann)[0]}?shelf={mine}").status_code == 404


def test_a_shelf_that_fills_itself(ann):
    collection, f, _ = books(ann)
    status, genre = f["Read status"], f["Genre"]
    query = f"view=list&page=2&{status}=Unread&sort=title&dir=down&nonsense=1"
    assert "Save as a shelf" in ann.get(f"/collections/{collection}?{query}").text
    unread = shelf(ann, collection, "To read", query=query)
    see = lambda more="": titles(ann, collection, f"shelf={unread}{more}")
    assert rows("SELECT query FROM shelves")[0]["query"] == f"{status}=Unread&sort=title&dir=down"
    assert see() == ["Gamma", "Alpha"] and see(f"&{genre}=food") == ["Gamma"] and see(f"&{status}=Finished") == []
    assert see("&sort=title") == ["Alpha", "Gamma"]
    add(ann, collection, title="Delta", **{status: "Unread"})
    assert see() == ["Gamma", "Delta", "Alpha"]
    for _ in range(8):
        picked = ann.get(f"/collections/{collection}/pick?shelf={unread}&{genre}=sci").json()
        assert picked["pick"]["title"] == "Alpha" and picked["total"] == 1

    # Change its filter. Things can't be put on it by hand.
    page = ann.get(f"/collections/{collection}?{status}=Finished&change={unread}").text
    assert "Save filter" in page and f'href="?change={unread}&amp;view=covers"' in page   # "Show all" keeps changing it
    ann.post(f"/shelves/{unread}", data={"name": "Done", "query": f"{status}=Finished&change={unread}"})
    assert see() == ["Beta"]
    ann.post(f"/shelves/{unread}", data={"name": "Renamed"})
    assert see() == ["Beta"] and rows("SELECT name FROM shelves")[0]["name"] == "Renamed"
    assert ann.post(f"/shelves/{unread}/items", data={"item": 1}).status_code == 409
    ann.post(f"/shelves/{unread}/delete")
    assert len(titles(ann, collection)) == 4


def test_names_and_filters_are_required(ann):
    collection, _, _ = books(ann)
    for data in ({"name": " "}, {"name": "A", "query": ""}, {"name": "A", "query": "sort=title&f999=x"}):
        assert ann.post(f"/collections/{collection}/shelves", data=data).status_code == 422
    assert rows("SELECT * FROM shelves") == [] and "Save as a shelf" not in ann.get(f"/collections/{collection}?sort=title").text


def test_changing_fields_never_makes_a_shelf_show_too_much(ann):
    collection, f, _ = books(ann)
    status, genre = f["Read status"], f["Genre"]
    unread = shelf(ann, collection, "To read", query=f"{status}=Unread")
    scifi = shelf(ann, collection, "Sci-fi", query=f"{genre}=sci&sort={genre}")
    see = lambda s: titles(ann, collection, f"shelf={s}")

    options = json.loads(rows("SELECT options FROM fields WHERE id = ?", status[1:])[0]["options"])
    ann.post(f"/fields/{status[1:]}", data={"label": "Status", "option": ["To read" if o == "Unread" else o for o in options]})
    assert see(unread) == ["Alpha", "Gamma"]                 # a renamed choice is followed

    ann.post(f"/fields/{genre[1:]}/hidden", data={"hidden": "1"})
    assert see(scifi) == ["Alpha", "Beta"]                   # hiding changes nothing
    ann.post(f"/fields/{genre[1:]}/delete")
    assert see(scifi) == [] and "has been deleted" in ann.get(f"/collections/{collection}?shelf={scifi}").text
    ann.post(f"/collections/{collection}/fields", data={"label": "New", "type": "text"})   # may reuse the old number
    assert see(scifi) == [] and "has been deleted" in ann.get(f"/shelves/{scifi}").text


def test_a_tag_a_shelf_looks_for_is_kept(ann):
    collection, _, (a, b, _) = books(ann)
    lent = shelf(ann, collection, "Lent", query=f"tag={rows('SELECT id FROM tags')[0]['id']}")
    ann.post(f"/items/{a}", data={"title": "Alpha"})          # nothing has the tag now
    ann.post(f"/items/{b}", data={"title": "Beta", "tags": "other, Lent"})
    assert titles(ann, collection, f"shelf={lent}") == ["Beta"]


def test_typed_html_in_a_name_is_shown_as_text(ann):
    collection, _, (a, *_) = books(ann)
    mine = shelf(ann, collection, "<script>alert(1)</script>")
    for address in (f"/collections/{collection}?shelf={mine}", f"/shelves/{mine}", f"/items/{a}"):
        assert "<script>alert" not in ann.get(address).text
