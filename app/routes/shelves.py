"""Making and changing shelves. The page that shows one is `shelf` in collections.py."""
from fastapi import APIRouter, HTTPException, Request

from app import fields, permissions, search, shelves
from app.auth import User
from app.db import DB
from app.pages import Form, go, render

router = APIRouter()


def read_name(form):
    name = str(form.get("name", "")).strip()[:60]
    if not name:
        raise HTTPException(422, "Give the shelf a name.")
    return name


def read_query(db, collection, form):
    query = shelves.clean(db, collection, str(form["query"]))
    if not query:
        raise HTTPException(422, "Search or filter the collection first, then save that as a shelf.")
    return query


@router.get("/collections/{collection_id}/shelves")
def new_shelf(request: Request, db: DB, user: User, collection_id: int):
    return render(request, "shelf_new.html", db, user, collection=permissions.collection(db, user, collection_id, "edit"))


@router.post("/collections/{collection_id}/shelves")
def add_shelf(db: DB, user: User, collection_id: int, form: Form):
    """Sent with the page's filter, it makes a smart shelf. Without one, a manual shelf."""
    collection = permissions.collection(db, user, collection_id, "edit")
    name, smart = read_name(form), "query" in form
    query = read_query(db, collection, form) if smart else ""
    shelf_id = db.execute("INSERT INTO shelves (collection_id, name, kind, query) VALUES (?, ?, ?, ?)",
                          (collection_id, name, "smart" if smart else "manual", query)).lastrowid
    return go(f"/collections/{collection_id}?shelf={shelf_id}" if smart else f"/shelves/{shelf_id}")


@router.get("/shelves/{shelf_id}")
def edit_shelf(request: Request, db: DB, user: User, shelf_id: int):
    shelf = permissions.shelf(db, user, shelf_id, "edit")
    collection = permissions.collection(db, user, shelf["collection_id"], "edit")
    subtitle = fields.with_role(fields.load(db, collection["id"]), "subtitle")
    items = [search.as_item(row) for row in db.execute(
        """SELECT items.*, position FROM items LEFT JOIN shelf_items ON item_id = items.id AND shelf_id = ?
           WHERE collection_id = ? AND NOT wanted ORDER BY fold(title), items.id""", (shelf_id, collection["id"]))]
    for item in items:
        item["by"] = item["custom"].get(str(subtitle["id"]), "") if subtitle else ""
    on_it = sorted((i for i in items if i["position"] is not None), key=lambda i: i["position"])
    return render(request, "shelf_edit.html", db, user, shelf=shelf, collection=collection, items=items, on_it=on_it,
                  broken=shelves.is_broken(shelf))


@router.post("/shelves/{shelf_id}")
def save_shelf(db: DB, user: User, shelf_id: int, form: Form):
    shelf = permissions.shelf(db, user, shelf_id, "edit")
    query = shelf["query"]
    if shelf["kind"] == "smart" and "query" in form:
        query = read_query(db, permissions.collection(db, user, shelf["collection_id"], "edit"), form)
    db.execute("UPDATE shelves SET name = ?, query = ? WHERE id = ?", (read_name(form), query, shelf_id))
    return go(f"/collections/{shelf['collection_id']}?shelf={shelf_id}")


def manual_shelf(db, user, shelf_id):
    shelf = permissions.shelf(db, user, shelf_id, "edit")
    if shelf["kind"] != "manual":
        raise HTTPException(409, "This shelf fills itself.")
    return shelf


def read_ids(form, name):
    return [int(i) for i in form.getlist(name) if str(i).isdecimal() and len(i) < 16]


@router.post("/shelves/{shelf_id}/items")
def choose_items(db: DB, user: User, shelf_id: int, form: Form):
    """Items already there keep their places. New ones go at the end."""
    manual_shelf(db, user, shelf_id)
    chosen = read_ids(form, "item")
    there = {row["item_id"] for row in db.execute("SELECT item_id FROM shelf_items WHERE shelf_id = ?", (shelf_id,))}
    db.executemany("DELETE FROM shelf_items WHERE shelf_id = ? AND item_id = ?", [(shelf_id, i) for i in there - set(chosen)])
    for item_id in chosen:
        shelves.put(db, shelf_id, item_id)
    return go(f"/shelves/{shelf_id}#order")


@router.post("/shelves/{shelf_id}/order")
def save_order(db: DB, user: User, shelf_id: int, form: Form):
    """Called by static/order.js after each move."""
    manual_shelf(db, user, shelf_id)
    db.executemany("UPDATE shelf_items SET position = ? WHERE shelf_id = ? AND item_id = ?",
                   [(n, shelf_id, i) for n, i in enumerate(read_ids(form, "item"), start=1)])
    return {"saved": True}


@router.post("/shelves/{shelf_id}/delete")
def delete_shelf(db: DB, user: User, shelf_id: int):
    shelf = permissions.shelf(db, user, shelf_id, "edit")
    db.execute("DELETE FROM shelves WHERE id = ?", (shelf_id,))
    return go(f"/collections/{shelf['collection_id']}")


@router.post("/items/{item_id}/shelves")
def put_on_shelves(db: DB, user: User, item_id: int, form: Form):
    item = permissions.item(db, user, item_id, "edit")
    chosen = read_ids(form, "shelf")
    for shelf in shelves.load(db, item["collection_id"], "manual"):
        if shelf["id"] in chosen:
            shelves.put(db, shelf["id"], item_id)
        else:
            db.execute("DELETE FROM shelf_items WHERE shelf_id = ? AND item_id = ?", (shelf["id"], item_id))
    return go(f"/items/{item_id}#shelves")
