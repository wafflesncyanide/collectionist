import csv
import io
import json
import re

import pytest

from conftest import add, new_collection, rows, titles
from app import config, csvfile, db


def send(client, collection, text, name="list.csv"):
    """Uploads a file. Returns the address of its review page."""
    reply = client.post(f"/collections/{collection}/import", files={"file": (name, text)})
    assert reply.status_code == 303, reply.text
    return reply.headers["location"]


def chosen(page):
    """What the review page's form would send, as a browser would."""
    form = {"seen": re.search(r'name="seen" value="(\w+)"', page)[1]}
    for name, inside in re.findall(r'<select name="(.*?)">(.*?)</select>', page, re.DOTALL):
        options = re.findall(r"<option(.*?)>(.*?)</option>", inside)
        attributes, label = next((o for o in options if " selected" in o[0]), options[0])
        value = re.search(r'value="(.*?)"', attributes)
        form[name] = value[1] if value else label
    return form


def bring_in(client, collection, text, **changes):
    address = send(client, collection, text)
    form = chosen(client.get(address).text) | changes
    form |= {"seen": chosen(client.post(address, data=form).text)["seen"]}
    reply = client.post(address, data={**form, "do": "import"})
    assert reply.status_code == 303, reply.text
    return address


def saved(collection):
    """Items as {title: row}, with their own fields by label."""
    labels = {str(f["id"]): f["label"] for f in rows("SELECT * FROM fields WHERE collection_id = ?", collection)}
    return {i["title"]: {**i, **{labels[k]: v for k, v in json.loads(i["custom"]).items()}}
            for i in rows("SELECT * FROM items WHERE collection_id = ?", collection)}


def export(client, collection):
    reply = client.get(f"/collections/{collection}/export")
    assert reply.headers["content-disposition"].startswith("attachment") and "text/csv" in reply.headers["content-type"]
    return reply.content


def test_what_goes_out_comes_back_the_same(ann, ben):
    collection, f = new_collection(ann, "4-inks")
    add(ann, collection, title="Tide, \"deep\"", price="1012.50", quantity="2", acquired="2026-01-31", tags="wet, blue", notes="Line one\nLine two",
        **{f["Brand"]: "Éclat", f["Color"]: "#1f4e79", f["Percent left"]: "80.5", f["Shimmer"]: "1", f["Rating"]: "4", f["Bottle or sample"]: "Sample"})
    add(ann, collection, title="=1+1", notes="-dash", **{f["Brand"]: "'@x"})
    file = export(ann, collection)
    table = list(csv.reader(io.StringIO(file.decode("utf-8-sig"))))
    assert table[0] == ["Name", "Brand", "Color", "Bottle or sample", "Percent left", "Shimmer", "Sheen", "Rating",
                        "Date acquired", "Price", "Quantity", "Tags", "Notes"]
    assert table[1][0] == "'=1+1" and table[1][-1] == "'-dash"   # a spreadsheet won't run these

    other, _ = new_collection(ben, "4-inks")
    bring_in(ben, other, file)
    keep = lambda found: {t: {k: v for k, v in i.items() if k not in ("id", "collection_id", "custom", "created_at", "updated_at", "import_id")}
                          for t, i in found.items()}
    assert keep(saved(collection)) == keep(saved(other)) and len(saved(other)) == 2
    assert export(ben, other) == file


def test_nothing_is_saved_until_import(ann):
    collection, _ = new_collection(ann)
    address = send(ann, collection, "Title,Author\nOne,Amy\nTwo,Bo")
    page = ann.get(address).text
    assert "2 items will be added" in page and "Import 2 items" in page and titles(ann, collection) == []
    form = chosen(page)
    # Changing something and pressing Import shows the new preview first.
    reply = ann.post(address, data={**form, "c1": "", "do": "import"})
    assert reply.status_code == 200 and "nothing was imported yet" in reply.text and titles(ann, collection) == []
    for _ in range(2):   # a second click adds nothing more
        assert ann.post(address, data={**form, "do": "import"}).headers["location"] == f"/collections/{collection}/csv?done=1"
    assert titles(ann, collection) == ["One", "Two"]
    assert rows("SELECT content FROM imports") == [{"content": ""}]
    assert "2 items added from list.csv" in ann.get(f"/collections/{collection}/csv?done=1").text
    assert ann.get(address).status_code == 303


def test_a_goodreads_style_file(ann):
    collection, _ = new_collection(ann)
    text = ('Book Id,Title,Author,ISBN,ISBN13,My Rating,Binding,Date Added,Bookshelves,Exclusive Shelf,My Review\n'
            '1,Dune,Frank Herbert,"=""0441172717""","=""9780441172719""",5,Paperback,2025/12/01,"sci-fi, classics",read,Good\n'
            '2,Emma,Jane Austen,"=""""","=""""",0,Kindle Edition,2025/12/02,,to-read,\n')
    page = ann.get(send(ann, collection, text)).text
    assert "Values in Binding" in page and "Values in Exclusive Shelf" in page
    bring_in(ann, collection, text, **{"v6:Kindle Edition": "E-book"})
    found = saved(collection)
    assert (found["Dune"]["ISBN"], found["Dune"]["Rating"], found["Dune"]["Read status"], found["Dune"]["Format"]) == ("9780441172719", 5, "Finished", "Paperback")
    assert found["Dune"]["notes"] == "Good" and "Rating" not in found["Emma"] and "ISBN" not in found["Emma"]
    assert (found["Emma"]["Read status"], found["Emma"]["Format"]) == ("Unread", "E-book")
    assert [t["name"] for t in rows("SELECT name FROM tags ORDER BY name")] == ["classics", "sci-fi"]


def test_a_discogs_style_file(ann):
    collection, _ = new_collection(ann, "2-records")
    bring_in(ann, collection, "Catalog#,Artist,Title,Label,Released,Collection Media Condition\nA-1,Nina,Blue,Big,1959,Near Mint (NM or M-)\n"
                              "A-2,Ray,Red,Big,1960,Very Good Plus (VG+)")
    found = saved(collection)
    assert (found["Blue"]["Catalog number"], found["Blue"]["Pressing year"], found["Blue"]["Media condition"]) == ("A-1", 1959, "Near mint")
    assert found["Red"]["Media condition"] == "Very good plus"


def test_new_choices_and_fields_are_made(ann):
    collection, _ = new_collection(ann)
    text = "Title,Format,Shelf spot\nOne,Zine,Top\nTwo,Scroll,\nThree,hardcover,Low"
    bring_in(ann, collection, text, c2="new", **{"v1:Scroll": ""})
    found = saved(collection)
    assert found["One"]["Format"] == "Zine" and "Format" not in found["Two"] and found["Three"]["Format"] == "Hardcover"
    assert found["One"]["Shelf spot"] == "Top"
    options = json.loads(rows("SELECT options FROM fields WHERE label = 'Format'")[0]["options"])
    assert options[-1] == "Zine" and "Scroll" not in options


def test_what_you_have_is_skipped_and_never_changed(ann):
    collection, f = new_collection(ann)
    add(ann, collection, title="Home", notes="Mine", **{f["Author"]: "Toni", f["Rating"]: "5"})
    text = "Title,Author,Rating\nHOME,toni,1\nHome,Someone Else,2\nNew,Toni,3"
    page = ann.get(send(ann, collection, text)).text
    assert "2 items will be added" in page and "1 will be skipped" in page
    bring_in(ann, collection, text)
    kept = rows("SELECT * FROM items WHERE notes = 'Mine'")[0]
    assert json.loads(kept["custom"])[f["Rating"][1:]] == 5 and len(rows("SELECT * FROM items")) == 3
    bring_in(ann, collection, text, again="add")
    assert len(rows("SELECT * FROM items")) == 6


def test_values_it_cannot_read_are_listed(ann):
    collection, _ = new_collection(ann)
    text = "Title,Rating,Price,Date acquired,Quantity\n,5,,,\nOne,great,free,someday,many\nTwo,4,$3,2026-01-02,3"
    page = ann.get(send(ann, collection, text)).text
    assert "Row 2. Enter the title" in page and "One: Rating is “great”" in page and "5 things" in page
    bring_in(ann, collection, text)
    one, two = saved(collection)["One"], saved(collection)["Two"]
    assert (one["price_cents"], one["acquired"], one["quantity"], one.get("Rating")) == (None, None, 1, None)
    assert (two["price_cents"], two["acquired"], two["quantity"], two["Rating"]) == (300, "2026-01-02", 3, 4)


def test_dates_can_be_read_either_way(ann):
    collection, _ = new_collection(ann)
    bring_in(ann, collection, "Title,Date acquired\nA,3/4/2026")
    bring_in(ann, collection, "Title,Date acquired\nB,3/4/2026", dates="day")
    bring_in(ann, collection, "Title,Date acquired\nC,3/4/2026\nD,25/12/25")
    assert {t: i["acquired"] for t, i in saved(collection).items()} == {"A": "2026-03-04", "B": "2026-04-03", "C": "2026-04-03", "D": "2025-12-25"}


@pytest.mark.parametrize("kind, text, wanted", [
    ("price", "$1,012.50", "1,012.50"), ("price", "1.012,50 €", "1012.50"), ("price", "USD 12", "12"), ("price", "-5", "-5"), ("number", "80%", "80"),
    ("rating", "4 of 5", "4"), ("rating", "4/5", "4"), ("rating", "★★★☆☆", "3"), ("rating", "3.0", "3"), ("rating", "4.5", "4.5"), ("rating", "0", ""),
    ("checkbox", "No", ""), ("checkbox", "TRUE", "1"), ("checkbox", "maybe", "maybe"), ("color", "1F4E79", "#1f4e79"), ("quantity", "2.0", "2"),
    ("date", "2026/1/2", "2026-01-02"), ("date", "Jan 2, 2026", "2026-01-02"), ("date", "2026-01-02 10:30:00", "2026-01-02"), ("date", "13/13/2026", "13/13/2026")])
def test_tidying(kind, text, wanted):
    assert csvfile.tidy(kind, text) == wanted


def test_files_it_cannot_use(ann):
    collection, _ = new_collection(ann)
    for text in (b"", b"PK\x03\x04", b"Title\n", b"\n\n", b"Title\n\0", b"Title\n" + b"a\n" * 10_001, b"a" * (csvfile.MAX_BYTES + 1)):
        assert ann.post(f"/collections/{collection}/import", files={"file": ("a.csv", text)}).status_code == 422, text[:10]
    assert ann.post(f"/collections/{collection}/import").status_code == 422
    for text in ("Title;Author\nÉtude;Zoë".encode("cp1252"), "Title\tAuthor\nÉtude\tZoë".encode("utf-16")):
        page = ann.get(send(ann, collection, text)).text
        assert "Étude" in page and "Author: Zoë" in page
    assert len(rows("SELECT * FROM imports")) == 1   # a new file replaces the one waiting


def test_columns_must_make_sense(ann):
    collection, _ = new_collection(ann)
    address = send(ann, collection, "Thing,Author\nOne,Amy")
    page = ann.get(address).text
    assert "Choose which column holds the title" in page and "Import 1 item" not in page
    assert "More than one column" in ann.post(address, data={"c0": "title", "c1": "title", "do": "import"}).text
    many = "Title,Format\n" + "\n".join(f"T{n},Kind {n}" for n in range(60))
    assert "too many different values" in ann.get(send(ann, collection, many)).text
    assert titles(ann, collection) == []


def test_undo_deletes_only_what_it_added(ann):
    collection, _ = new_collection(ann)
    add(ann, collection, title="Mine", tags="keep")
    address = bring_in(ann, collection, "Title,Tags\nOne,gone\nTwo,keep")
    ann.post(f"{address}/undo")
    assert titles(ann, collection) == ["Mine"] and [t["name"] for t in rows("SELECT name FROM tags")] == ["keep"]
    assert ann.post(f"{address}/undo").status_code == 404
    waiting = send(ann, collection, "Title\nThree")
    assert ann.post(f"{waiting}/undo").status_code == 409


def test_typed_html_is_shown_as_text(ann):
    collection, _ = new_collection(ann)
    bad = "<script>alert(1)</script>"
    address = send(ann, collection, f"Title,Format,Rating,{bad}\n{bad},{bad},{bad},{bad}", name=bad + ".csv")
    assert "<script>alert" not in ann.get(address).text
    ann.post(address, data={**chosen(ann.get(address).text), "do": "import"})
    assert "<script>alert" not in ann.get(f"/collections/{collection}/csv?done=1").text and len(rows("SELECT * FROM items")) == 1


def test_updating_keeps_what_is_there(tmp_path):
    config.DB_FILE = tmp_path / "old.db"   # put back by the `fresh` fixture
    old = db.connect()
    old.executescript(";".join(m.read_text("utf-8") for m in db.MIGRATIONS[:5]) + """;
        INSERT INTO users (id, username, display_name, password_hash, role) VALUES (1, 'a', 'A', 'x', 'admin');
        INSERT INTO collections (id, owner_id, name) VALUES (1, 1, 'Books');
        INSERT INTO items (id, collection_id, title) VALUES (1, 1, 'Kept');
        PRAGMA user_version = 5;""")
    old.close()
    db.migrate()
    assert [(i["title"], i["import_id"]) for i in rows("SELECT * FROM items")] == [("Kept", None)]
