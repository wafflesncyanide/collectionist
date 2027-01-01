"""The groundwork for syncing: permanent IDs, change numbers and a record of deletions. Kept by triggers in 017_sync.sql."""
import io
import sqlite3

import pytest
from PIL import Image

from conftest import add, new_collection, rows
from app import config, db, manage

TABLES = {"collection": "collections", "field": "fields", "item": "items", "shelf": "shelves", "image": "images", "link": "item_links",
          "activity": "activity", "checklist": "checklists"}


def number():
    return rows("SELECT number FROM sync")[0]["number"]


def changes(since):
    """What changed after a number, as (kind, row ID). Deleted things have no row ID."""
    return {(r["kind"], r["row_id"]) for r in rows("SELECT * FROM synced WHERE changed > ?", since)}


def uid(kind, row_id):
    return rows("SELECT uid FROM synced WHERE kind = ? AND row_id = ?", kind, row_id)[0]["uid"]


def run(*statements):
    connection = db.connect()
    ids = [connection.execute(*s).lastrowid for s in statements]
    connection.commit()
    connection.close()
    return ids


def everything_is_listed():
    """Each row has exactly one record, and every record that isn't a deletion has its row."""
    for kind, table in TABLES.items():
        where = " WHERE owner_id IS NOT NULL" if kind == "checklist" else ""
        assert sorted(r["id"] for r in rows(f"SELECT id FROM {table}{where}")) == sorted(
            r["row_id"] for r in rows("SELECT row_id FROM synced WHERE kind = ? AND row_id IS NOT NULL", kind)), kind
    return True


def photo():
    file = io.BytesIO()
    Image.new("RGB", (50, 50), "green").save(file, "PNG")
    return {"photos": ("a.png", file.getvalue())}


def test_using_the_app_keeps_the_record(ann):
    collection, f = new_collection(ann)
    item, other = add(ann, collection, title="One"), add(ann, collection, title="Two")
    ann.post(f"/items/{item}/photos", files=photo())
    ann.post(f"/collections/{collection}/shelves", data={"name": "Mine"})
    shelf = rows("SELECT id FROM shelves")[0]["id"]
    assert everything_is_listed()
    assert {r["collection_uid"] for r in rows("SELECT * FROM synced")} == {uid("collection", collection)}

    before, permanent = number(), uid("item", item)
    ann.post(f"/items/{item}/shelves", data={"shelf": str(shelf)})
    assert changes(before) == {("shelf", shelf)}

    before = number()
    saved = ann.post(f"/items/{item}", data={"title": "Renamed", "quantity": "1", "tags": "blue"})
    assert saved.status_code == 303 and changes(before) == {("item", item)} and uid("item", item) == permanent

    before = number()
    ann.get(f"/items/{item}"), ann.get(f"/collections/{collection}")
    assert number() == before   # looking changes nothing

    ann.post(f"/items/{item}/delete")
    assert ("item", None) in changes(before) and ("image", None) in changes(before) and ("item", other) not in changes(before)
    assert rows("SELECT * FROM synced WHERE uid = ?", permanent)[0]["row_id"] is None
    newer = add(ann, collection, title="Three")
    assert uid("item", newer) != permanent and everything_is_listed()   # even if SQLite uses the old row ID again


def test_deleting_a_collection_leaves_one_record(ann):
    kept, _ = new_collection(ann)
    add(ann, kept, title="Safe")
    collection, _ = new_collection(ann)
    add(ann, collection, title="Gone", tags="x")
    gone, before = uid("collection", collection), number()
    run(("DELETE FROM collections WHERE id = ?", (collection,)))
    assert [(r["kind"], r["uid"]) for r in rows("SELECT * FROM synced WHERE changed > ?", before)] == [("collection", gone)]
    assert rows("SELECT kind FROM synced WHERE collection_uid = ?", gone) == [{"kind": "collection"}] and everything_is_listed()


CHANGE = {"collection": "name = 'New'", "field": "label = 'New'", "item": "title = 'New'", "shelf": "name = 'New'", "image": "position = 9",
          "link": "ended = '2026-02-01'", "activity": "before_status = '[]'", "checklist": "year = 1999"}


def filled():
    """One of everything, and returns the row IDs."""
    collection, = run(("INSERT INTO collections (owner_id, name) VALUES (1, 'C')",))
    field, item, ink, shelf, checklist = run(
        ("INSERT INTO fields (collection_id, label, type, position) VALUES (?, 'F', 'text', 1)", (collection,)),
        ("INSERT INTO items (collection_id, title) VALUES (?, 'I')", (collection,)),
        ("INSERT INTO items (collection_id, title) VALUES (?, 'J')", (collection,)),
        ("INSERT INTO shelves (collection_id, name, kind) VALUES (?, 'S', 'manual')", (collection,)),
        ("INSERT INTO checklists (owner_id, name) VALUES (1, 'L')",))
    image, link, activity, _ = run(
        ("INSERT INTO images (item_id, name, position) VALUES (?, 'p', 1)", (item,)),
        ("INSERT INTO item_links (uid, type, item_id, other_id, started) VALUES ('link-uid', 'inked', ?, ?, '2026-01-01')", (item, ink)),
        ("INSERT INTO activity (item_id, user_id, event) VALUES (?, 1, 'picked')", (item,)),
        ("INSERT INTO shelf_items VALUES (?, ?, 1)", (shelf, item)))
    return {"collection": collection, "field": field, "item": item, "shelf": shelf, "image": image, "link": link, "activity": activity, "checklist": checklist}


@pytest.mark.parametrize("kind", TABLES)
def test_every_kind_is_followed(kind):
    """Also catches a later migration that rebuilds a table, because that silently drops its triggers."""
    ids = filled()
    assert everything_is_listed()
    permanent, before = uid(kind, ids[kind]), number()
    run((f"UPDATE {TABLES[kind]} SET {CHANGE[kind]} WHERE id = ?", (ids[kind],)))
    also = {("item", ids["item"])} if kind in ("image", "link") else set()   # they're part of the item
    assert changes(before) == {(kind, ids[kind])} | also and uid(kind, ids[kind]) == permanent
    before = number()
    run((f"DELETE FROM {TABLES[kind]} WHERE id = ?", (ids[kind],)))
    record = rows("SELECT * FROM synced WHERE uid = ?", permanent)[0]
    assert record["row_id"] is None and record["changed"] > before and everything_is_listed()
    assert kind != "link" or permanent == "link-uid"


def test_shelves_and_tags_count_as_changes():
    ids = filled()
    run(("INSERT INTO tags (id, owner_id, name) VALUES (5, 1, 'blue')",))
    for statement, expected in (("UPDATE shelf_items SET position = 2", "shelf"), ("DELETE FROM shelf_items", "shelf"),
                                ("INSERT INTO shelf_items VALUES ({shelf}, {item}, 1)", "shelf"),
                                ("INSERT INTO item_tags VALUES ({item}, 5)", "item"), ("DELETE FROM item_tags", "item")):
        before = number()
        run((statement.format(**ids),))
        assert changes(before) == {(expected, ids[expected])}, statement


def test_secret_gifts_and_the_library_leave_no_trace():
    ids, before = filled(), number()
    run(("INSERT INTO gifts VALUES (?, 2)", (ids["item"],)), ("DELETE FROM gifts",))
    library, = run(("INSERT INTO checklists (name, game, source_id) VALUES ('Set', 'mtg', 'x')",))
    run(("UPDATE checklists SET size = 3 WHERE id = ?", (library,)), ("DELETE FROM checklists WHERE id = ?", (library,)))
    assert number() == before


def test_a_change_that_fails_is_not_counted():
    before = number()
    connection = db.connect()
    connection.execute("INSERT INTO collections (owner_id, name) VALUES (1, 'Undone')")
    connection.rollback()
    connection.close()
    assert number() == before and rows("SELECT * FROM synced") == []


def test_restoring_a_backup_starts_a_new_history(ann):
    collection, _ = new_collection(ann)
    item = add(ann, collection, title="Kept")
    permanent, history = uid("item", item), rows("SELECT history FROM sync")[0]["history"]
    file = manage.backup(keep=14)
    assert rows("SELECT history FROM sync")[0]["history"] == history
    manage.restore(file)
    assert rows("SELECT history FROM sync")[0]["history"] != history and uid("item", item) == permanent and everything_is_listed()


def test_upgrading_gives_everything_an_id(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "old.db")
    monkeypatch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:16])
    db.migrate()
    run(("INSERT INTO users (username, display_name, password_hash, role) VALUES ('a', 'A', 'x', 'admin')",))
    filled()
    run(("INSERT INTO checklists (name, game, source_id) VALUES ('Set', 'mtg', 'x')",))
    saved = {t: rows(f"SELECT * FROM {t}") for t in TABLES.values()}
    monkeypatch.undo()
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "old.db")
    db.migrate()
    assert everything_is_listed() and {t: rows(f"SELECT * FROM {t}") for t in TABLES.values()} == saved
    records = rows("SELECT * FROM synced")
    assert len({r["uid"] for r in records}) == len(records) == 9 and {r["changed"] for r in records} == {1}
    assert uid("link", 1) == "link-uid" and rows("PRAGMA foreign_key_check") == []
