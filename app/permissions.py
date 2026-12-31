"""The only place that decides who may see or change something.

Every route gets its collection, field, item, link, shelf, import, image or activity from here, and says what it
needs: "wishlist", "view", "edit" or "owner". Leaving that out means "owner", so a new page is private until someone decides
otherwise. Admins get no special access: they manage accounts, not other people's things.

Anything you can't see at all is reported as "not found", so nobody can tell it exists.
"""
from fastapi import HTTPException

LEVELS = {"wishlist": 1, "view": 2, "edit": 3, "owner": 4}
# Each collection comes with the person's "access" to it, one of LEVELS, and the owner's name.
MINE = """SELECT *, access IN ('edit', 'owner') AS can_edit FROM (
    SELECT collections.*, users.display_name AS owner_name,
           CASE WHEN owner_id = :user THEN 'owner'
                ELSE (SELECT permission FROM shares WHERE collection_id = collections.id AND user_id = :user) END AS access
    FROM collections JOIN users ON users.id = owner_id) WHERE access IS NOT NULL"""


def collection(db, user, collection_id, need="owner"):
    row = db.execute(f"{MINE} AND id = :id", {"user": user["id"], "id": collection_id}).fetchone()
    if not row:
        raise HTTPException(404)
    if LEVELS[row["access"]] < LEVELS[need]:
        raise HTTPException(403, f"Only {row['owner_name']} can do that, because it's their collection." if need == "owner" else
                            f"{row['owner_name']} shared only the wishlist with you." if row["access"] == "wishlist" else
                            f"{row['owner_name']} shared this with you to look at, not to change.")
    return row


def collections(db, user, need="view", holds=None):
    """Everything someone has this much access to, their own first. `holds` narrows it to "pens" or "inks"."""
    found = db.execute(f"{MINE} AND (:holds IS NULL OR holds = :holds) ORDER BY access != 'owner', id", {"user": user["id"], "holds": holds})
    return [row for row in found if LEVELS[row["access"]] >= LEVELS[need]]


def _child(db, user, need, sql, row_id):
    row = db.execute(sql, (row_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    if collection(db, user, row["collection_id"], "wishlist")["access"] == "wishlist":
        # They can see what's on the wishlist, and nothing else is admitted to exist.
        if need != "view" or "wanted" not in row.keys() or not row["wanted"]:
            raise HTTPException(404)
        return row
    collection(db, user, row["collection_id"], need)
    return row


def field(db, user, field_id, need="owner"):
    return _child(db, user, need, "SELECT * FROM fields WHERE id = ?", field_id)


def item(db, user, item_id, need="owner"):
    return _child(db, user, need, "SELECT * FROM items WHERE id = ?", item_id)


def link(db, user, link_id, need="owner"):
    """An ink's time in a pen. Whoever can see or change the pen can do the same with this."""
    return _child(db, user, need, """SELECT item_links.*, items.collection_id FROM item_links
                               JOIN items ON items.id = item_id WHERE item_links.id = ?""", link_id)


def shelf(db, user, shelf_id, need="owner"):
    return _child(db, user, need, "SELECT * FROM shelves WHERE id = ?", shelf_id)


def shelf_in(db, user, collection_row, shelf_id):
    """A shelf named in a collection's page address."""
    row = shelf(db, user, shelf_id, "view")
    if row["collection_id"] != collection_row["id"]:
        raise HTTPException(404)
    return row


def csv_import(db, user, import_id, need="owner"):
    return _child(db, user, need, "SELECT * FROM imports WHERE id = ?", import_id)


def image(db, user, image_id, need="owner"):
    return _child(db, user, need, """SELECT images.*, items.collection_id, items.wanted FROM images
                               JOIN items ON items.id = images.item_id WHERE images.id = ?""", image_id)


def activity(db, user, activity_id, need="owner"):
    return _child(db, user, need, """SELECT activity.*, items.collection_id FROM activity
                               JOIN items ON items.id = activity.item_id WHERE activity.id = ?""", activity_id)
