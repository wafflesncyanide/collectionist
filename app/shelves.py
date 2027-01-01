"""What's on a shelf, and keeping saved filters right when fields change.

A smart shelf stores its filter just as it appears in the page address: "f12=Unread&sort=title".
"""
from urllib.parse import parse_qsl, urlencode

from starlette.datastructures import QueryParams

from app import fields, search

GONE = "deleted-field"   # stands in for a field that has since been deleted


def all_fields(db, collection):
    """Hidden ones too, so hiding a field doesn't change what a saved filter finds."""
    return fields.load(db, collection["id"]) + fields.load(db, collection["id"], hidden=True)


def load(db, collection_id, kind=None):
    return db.execute("SELECT * FROM shelves WHERE collection_id = ? AND (? IS NULL OR kind = ?) ORDER BY id",
                      (collection_id, kind, kind)).fetchall()


def clean(db, collection, query):
    """Keeps only the parts of a page address that filter or sort. Returns "" if nothing in it filters."""
    field_list = all_fields(db, collection)
    keys = {"q", "tag", "sort", "dir"}
    for column in search.columns(collection, field_list):
        keys |= {column["key"], f"{column['key']}_min", f"{column['key']}_max"}
    kept = urlencode([(k, v) for k, v in parse_qsl(query[:5000]) if k in keys])
    params = QueryParams(kept)
    _, _, active = search.conditions(collection, field_list, params)
    return kept if active or params.get("q", "").strip() else ""


def is_broken(shelf):
    return GONE in dict(parse_qsl(shelf["query"]))


def conditions(db, collection, shelf):
    """The WHERE part and its values for what's on this shelf."""
    if shelf["kind"] == "manual":
        return "items.id IN (SELECT item_id FROM shelf_items WHERE shelf_id = ?)", [shelf["id"]]
    if is_broken(shelf):   # showing nothing is better than quietly showing too much
        return "0", []
    # Worked out as the owner would see it, so a shelf that filters by price shows the same things to everyone.
    where, values, _ = search.conditions({**dict(collection), "can_edit": True}, all_fields(db, collection), QueryParams(shelf["query"]))
    return f"({where})", values


def usual_sort(shelf):
    """The sort a shelf opens with, as page address parts."""
    if shelf["kind"] == "manual":
        return {"sort": "shelf", "dir": "up"}
    return {k: v for k, v in parse_qsl(shelf["query"]) if k in ("sort", "dir")}


def _change(db, collection_id, change):
    for shelf in load(db, collection_id, "smart"):
        parts = parse_qsl(shelf["query"])
        changed = [change(k, v) for k, v in parts]
        if changed != parts:
            db.execute("UPDATE shelves SET query = ? WHERE id = ?", (urlencode(changed), shelf["id"]))


def rename_choices(db, collection_id, field_id, renames):
    _change(db, collection_id, lambda k, v: (k, renames.get(v, v) if k == f"f{field_id}" else v))


def forget_field(db, collection_id, field_id):
    """Field numbers can be used again, so a saved filter must not go on naming a deleted one."""
    key = f"f{field_id}"

    def change(k, v):
        if k == "sort" and v == key:
            return k, ""
        return (GONE, v) if k in (key, f"{key}_min", f"{key}_max") else (k, v)
    _change(db, collection_id, change)


def delete_field(db, field):
    """Deletes a field, its value in every item, and any use of it in a saved filter."""
    db.execute(f"UPDATE items SET custom = json_remove(custom, '$.\"{int(field['id'])}\"') WHERE collection_id = ?", (field["collection_id"],))
    db.execute("DELETE FROM fields WHERE id = ?", (field["id"],))
    forget_field(db, field["collection_id"], field["id"])


def tags_in_use(db, owner_id):
    """Tags that saved filters look for. They're kept even while no item has them."""
    rows = db.execute("""SELECT query FROM shelves JOIN collections ON collections.id = collection_id
                         WHERE owner_id = ? AND kind = 'smart'""", (owner_id,))
    return [int(v) for row in rows for k, v in parse_qsl(row["query"]) if k == "tag" and v.isdecimal() and len(v) < 16]


def put(db, shelf_id, item_id):
    """Adds an item to the end of a manual shelf, if it's from the same collection and not there already."""
    db.execute("""INSERT OR IGNORE INTO shelf_items (shelf_id, item_id, position)
                  SELECT shelves.id, items.id, (SELECT coalesce(max(position), 0) + 1 FROM shelf_items WHERE shelf_id = shelves.id)
                  FROM shelves JOIN items USING (collection_id) WHERE shelves.id = ? AND items.id = ? AND NOT wanted AND kind = 'manual'""",
               (shelf_id, item_id))
