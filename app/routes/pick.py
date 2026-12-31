""""Pick for me". The shuffle itself is in static/shelf.js."""
import json
import random

from fastapi import APIRouter, HTTPException, Request

from app import fields, inking, permissions, search, shelves
from app.auth import User
from app.db import DB
from app.pages import templates

router = APIRouter()
REST_DAYS = 30       # how long something takes to get back to its full chance after being picked or used
LEAST_CHANCE = .1    # so nothing is ever ruled out


def choose(db, ids, skip):
    """Picks one at random. Something used today has a tenth of the usual chance, growing back over REST_DAYS."""
    ids = [i for i in ids if i != skip] or ids
    last_used = dict(db.execute("""
        SELECT id, min(days) FROM (
            SELECT item_id AS id, julianday('now') - julianday(created_at) AS days FROM activity
            UNION ALL SELECT item_id, julianday('now') - julianday(coalesce(ended, 'now')) FROM item_links
            UNION ALL SELECT other_id, julianday('now') - julianday(coalesce(ended, 'now')) FROM item_links)
        WHERE id IN (SELECT value FROM json_each(?)) GROUP BY id""", (json.dumps(ids),)).fetchall())
    chances = [max(LEAST_CHANCE, min(1, last_used.get(i, REST_DAYS) / REST_DAYS)) for i in ids]
    return random.choices(ids, chances)[0]


@router.get("/collections/{collection_id}/pick")
def pick(request: Request, db: DB, user: User, collection_id: int, skip: int = 0,
         skip_partner: int = 0, shelf: int = 0):
    """Chooses from whatever the shelf is showing. `skip` is the last pick, so it isn't offered twice running.

    Recent picks come up less often. Pens come with an ink to try, and inks with a pen.
    """
    collection = permissions.collection(db, user, collection_id, "view")
    field_list = fields.load(db, collection_id)
    where, values, _ = search.conditions(collection, field_list, request.query_params)
    if shelf:
        on_shelf, shelf_values = shelves.conditions(db, collection, permissions.shelf_in(db, user, collection, shelf))
        where, values = f"{where} AND {on_shelf}", values + shelf_values
    ids = [row["id"] for row in db.execute(f"SELECT items.id FROM items WHERE {where}", values)]
    if not ids:
        raise HTTPException(404)
    holds, partners = collection["holds"], []
    if holds:   # leave out inked pens and used-up inks, and suggest something to go with this one
        free = {thing["id"] for thing in inking.everything(db, user, holds, "view") if thing["free"]}
        ids = [i for i in ids if i in free]
        if not ids:
            return {"total": 0, "message": "Every pen showing is already inked." if holds == "pens" else "Every ink showing is used up."}
        # From the same person's things. An editor is only offered what they could go with.
        need = "edit" if collection["can_edit"] else "view"
        others = [thing for thing in inking.everything(db, user, inking.OTHER[holds], need) if thing["owner_id"] == collection["owner_id"]]
        partners = [thing["id"] for thing in others if thing["free"]]
        if others and not partners:
            return {"total": 0, "message": "Every ink you have is used up." if holds == "pens" else "Every pen you have is already inked."}
    chosen = choose(db, ids, skip)
    passing = random.sample(ids, min(len(ids), 12)) if len(ids) > 1 else []
    answer = {"total": len(ids), "pick": card(db, user, chosen), "passing": [card(db, user, i) for i in passing],
              "again": len(ids) > 1 or len(partners) > 1, "go": f"/items/{chosen}/pick"}
    if partners:
        partner = choose(db, partners, skip_partner)
        pen, ink = (chosen, partner) if holds == "pens" else (partner, chosen)
        answer |= {"partner": card(db, user, partner), "go": f"/items/{pen}/ink/{ink}"}
    return answer


def card(db, user, item_id):
    """What the picker shows for one item."""
    item = search.as_item(db.execute(f"SELECT items.*, {search.COVER} FROM items WHERE id = ?", (item_id,)).fetchone())
    collection = permissions.collection(db, user, item["collection_id"], "view")
    field_list = fields.load(db, collection["id"])
    subtitle, color = fields.with_role(field_list, "subtitle"), fields.with_role(field_list, "color")
    draw = templates.env.get_template("_cover.html").module.item_cover
    return {"id": item_id, "title": item["title"], "by": item["custom"].get(str(subtitle["id"]), "") if subtitle else "",
            "cover": str(draw(item, collection, subtitle, color))}


@router.post("/items/{item_id}/pick")
def accept(db: DB, user: User, item_id: int):
    """"Go with this": records it, and changes the status if the collection has one."""
    item = search.as_item(permissions.item(db, user, item_id, "edit"))
    collection = permissions.collection(db, user, item["collection_id"], "edit")
    if item["wanted"]:
        raise HTTPException(409, "That's still on the wishlist.")
    status = fields.with_role(fields.load(db, collection["id"]), "status")
    before, message = None, f"Noted: {item['title']}, {collection['pick_event']} today."
    if status and status["pick_value"]:
        key = str(status["id"])
        before = item["custom"].get(key)
        item["custom"][key] = status["pick_value"]
        db.execute("UPDATE items SET custom = ? WHERE id = ?", (json.dumps(item["custom"]), item_id))
        message = f"{item['title']} is now marked as {status['pick_value']}."
    activity_id = db.execute("INSERT INTO activity (item_id, user_id, event, before_status) VALUES (?, ?, ?, ?)",
                             (item_id, user["id"], collection["pick_event"], json.dumps([before]) if status else None)).lastrowid
    return {"message": message, "activity": activity_id, "undo": f"/activity/{activity_id}/undo"}


@router.post("/activity/{activity_id}/undo")
def undo(db: DB, user: User, activity_id: int):
    entry = permissions.activity(db, user, activity_id, "edit")
    latest = db.execute("SELECT max(id) FROM activity WHERE item_id = ?", (entry["item_id"],)).fetchone()[0]
    if latest != activity_id:
        raise HTTPException(409, "Something newer has happened to this item.")
    status = fields.with_role(fields.load(db, entry["collection_id"]), "status")
    if entry["before_status"] and status and status["pick_value"]:
        item, key = search.as_item(permissions.item(db, user, entry["item_id"], "edit")), str(status["id"])
        if item["custom"].get(key) == status["pick_value"]:   # leave it alone if it was edited since
            before = json.loads(entry["before_status"])[0]
            item["custom"].pop(key)
            if before is not None:
                item["custom"][key] = before
            db.execute("UPDATE items SET custom = ? WHERE id = ?", (json.dumps(item["custom"]), item["id"]))
    db.execute("DELETE FROM activity WHERE id = ?", (activity_id,))
    return {"message": "Undone."}
