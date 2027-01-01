"""Each collection's wishlist: things wanted but not owned yet, and who is getting them as a gift.

The owner must never learn that something has been marked as a gift. Nothing sent to them may depend on the gifts table.
"""
from datetime import date

from fastapi import APIRouter, HTTPException, Request

from app import fields, permissions, search
from app.auth import User
from app.db import DB
from app.pages import go, render
from app.routes.inkfinder import add_page

router = APIRouter()


def gifts_seen_by(db, user, collection):
    """{item ID: whether this person is the one getting it}. Always empty for the owner."""
    if collection["access"] == "owner":
        return {}
    return {row["item_id"]: row["user_id"] == user["id"] for row in db.execute(
        "SELECT gifts.* FROM gifts JOIN items ON items.id = item_id WHERE collection_id = ?", (collection["id"],))}


@router.get("/collections/{collection_id}/wishlist")
def wishlist(request: Request, db: DB, user: User, collection_id: int):
    collection = permissions.collection(db, user, collection_id, "wishlist")
    field_list = fields.load(db, collection_id)
    items = [search.as_item(row) for row in db.execute(
        f"SELECT items.*, {search.COVER} FROM items WHERE collection_id = ? AND wanted ORDER BY id DESC", (collection_id,))]
    return render(request, "wishlist.html", db, user, collection=collection, add_page=add_page(db, user, collection), items=items, gifts=gifts_seen_by(db, user, collection),
                  subtitle=fields.with_role(field_list, "subtitle"), color=fields.with_role(field_list, "color"))


def wanted_item(db, user, item_id, need):
    item = permissions.item(db, user, item_id, need)
    if not item["wanted"]:
        raise HTTPException(409, "That isn't on the wishlist any more.")
    return item


@router.post("/items/{item_id}/got")
def got(db: DB, user: User, item_id: int):
    """Moves it into the collection. Any gift mark stays, unseen, in case this is undone."""
    wanted_item(db, user, item_id, "edit")
    db.execute("UPDATE items SET wanted = 0, acquired = ? WHERE id = ?", (date.today().isoformat(), item_id))
    return go(f"/items/{item_id}?got=1")


@router.post("/items/{item_id}/want")
def not_got(db: DB, user: User, item_id: int):
    """Undo, for "Got it" pressed by mistake."""
    item = permissions.item(db, user, item_id, "edit")
    used = db.execute("""SELECT 1 FROM shelf_items WHERE item_id = :id UNION ALL SELECT 1 FROM activity WHERE item_id = :id
                         UNION ALL SELECT 1 FROM item_links WHERE item_id = :id OR other_id = :id""", {"id": item_id}).fetchone()
    if used:
        raise HTTPException(409, "This is on a shelf or has a history now, so it can't go back on the wishlist.")
    db.execute("UPDATE items SET wanted = 1, acquired = NULL WHERE id = ?", (item_id,))
    return go(f"/collections/{item['collection_id']}/wishlist")


def giver(db, user, item_id):
    item = wanted_item(db, user, item_id, "view")
    if permissions.collection(db, user, item["collection_id"], "wishlist")["access"] == "owner":
        raise HTTPException(403, "This is your own wishlist.")
    return item


@router.post("/items/{item_id}/gift")
def give(db: DB, user: User, item_id: int):
    """The first person to mark something keeps it. The page then shows everyone else that it's taken."""
    item = giver(db, user, item_id)
    db.execute("INSERT OR IGNORE INTO gifts (item_id, user_id) VALUES (?, ?)", (item_id, user["id"]))
    return go(f"/collections/{item['collection_id']}/wishlist#item-{item_id}")


@router.post("/items/{item_id}/gift/undo")
def stop_giving(db: DB, user: User, item_id: int):
    item = giver(db, user, item_id)
    db.execute("DELETE FROM gifts WHERE item_id = ? AND user_id = ?", (item_id, user["id"]))
    return go(f"/collections/{item['collection_id']}/wishlist#item-{item_id}")
