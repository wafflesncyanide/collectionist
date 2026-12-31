"""Covers for books that were imported or typed in, found by their ISBN.

The page asks for one book at a time (static/covers.js), so there's nothing left running on the server when it's closed.
"""
import json

from fastapi import APIRouter, HTTPException

from app import fields, images, openlibrary, permissions
from app.auth import User
from app.db import DB
from app.facts import LookupFailed
from app.pages import Form

router = APIRouter()
ASK_ABOUT = 50   # ISBNs in one request to Open Library, which prefers that to many small ones


def waiting(db, collection, after=0):
    """Books with a valid ISBN, no picture, and no known page on Open Library, as (item ID, title, ISBN)."""
    field = next((f for f in fields.load(db, collection["id"]) if f["lookup_key"] == "isbn"), None)
    if collection["lookup"] != "openlibrary" or not field:
        return []
    found = db.execute("""SELECT id, title, custom FROM items WHERE collection_id = ? AND NOT wanted AND id > ? AND source_id IS NULL
                          AND id NOT IN (SELECT item_id FROM images) ORDER BY id""", (collection["id"], after)).fetchall()
    books = ((b["id"], b["title"], openlibrary.isbn13(str(json.loads(b["custom"]).get(str(field["id"]), "")))) for b in found)
    return [book for book in books if book[2]]


@router.post("/collections/{collection_id}/book-covers")
def next_cover(db: DB, user: User, collection_id: int, form: Form):
    """Handles the first waiting book after the one with ID `after`."""
    collection = permissions.collection(db, user, collection_id)
    after = str(form.get("after", "0"))
    if not (after.isascii() and after.isdecimal() and len(after) < 16):
        raise HTTPException(400, "That isn't an item.")
    books = waiting(db, collection, int(after))
    if not books:
        return {"finished": True}
    item_id, title, isbn = books[0]
    reply = {"item": item_id, "title": title, "left": len(books) - 1, "added": False}
    try:
        edition = openlibrary.editions([b[2] for b in books[:ASK_ABOUT]])[isbn]
        if not edition:
            return {**reply, "message": "Open Library doesn't have this ISBN."}
        data = openlibrary.picture(edition["cover"]) if edition["cover"] else None
    except LookupFailed as error:
        return {"problem": str(error)}   # nothing is saved, so the same book can be tried again
    # Remembering its page there means it isn't asked about again. Only one of two open pages gets past here.
    if not db.execute("UPDATE items SET source_id = ? WHERE id = ? AND source_id IS NULL", (edition["id"], item_id)).rowcount:
        return reply
    try:
        if data:
            images.add(db, item_id, data, "cover", source=openlibrary.NAME)
            return {**reply, "added": True}
    except images.BadImage:
        pass
    return {**reply, "message": "Open Library has no picture of your edition. Open the book and choose Look for a cover to try other editions."}
