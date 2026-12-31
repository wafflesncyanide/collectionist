"""Which ink is in which pen, now and in the past."""
import json
import sqlite3
import uuid
from datetime import date

from app import permissions

KINDS = {"pens": "Fountain pens", "inks": "Fountain pen inks"}
OTHER = {"pens": "inks", "inks": "pens"}


class CannotInk(Exception):
    """Carries a message to show."""


def _part(item, role):
    """SQL for the value of whichever field has this role, such as the brand."""
    return f"""(SELECT json_extract({item}.custom, '$."' || fields.id || '"') FROM fields
                WHERE fields.collection_id = {item}.collection_id AND role = '{role}' AND NOT hidden)"""


def everything(db, user, kind, need="edit"):
    """All the pens, or all the inks, that someone has this much access to, by name. `free` is one that can be used now."""
    theirs = json.dumps([c["id"] for c in permissions.collections(db, user, need, holds=kind)])
    free = (f"coalesce({_part('items', 'amount')} > 0, 1)" if kind == "inks" else
            "items.id NOT IN (SELECT item_id FROM item_links WHERE ended IS NULL)")
    return db.execute(f"""SELECT items.id, items.title, {_part('items', 'subtitle')} AS brand, collection_id, owner_id,
                                 collections.name || iif(owner_id = ?, '', ', ' || users.display_name) AS collection,
                                 {free} AS free
                          FROM items JOIN collections ON collections.id = collection_id JOIN users ON users.id = owner_id
                          WHERE collection_id IN (SELECT value FROM json_each(?)) AND NOT wanted ORDER BY collection_id, fold(title), items.id""",
                      (user["id"], theirs)).fetchall()


def _links(db, user, where, values):
    """Pens and inks are shared separately, so each link says which of the two this person can open.

    The page never names a pen they can't see. It does name the ink in a pen they can.
    """
    access = {c["id"]: c["access"] for c in permissions.collections(db, user)}
    found = db.execute(f"""SELECT item_links.*, pen.collection_id AS pens, ink.collection_id AS inks, pen.title AS pen, {_part('pen', 'subtitle')} AS pen_brand,
                                  ink.title AS ink, {_part('ink', 'subtitle')} AS ink_brand, {_part('ink', 'color')} AS color
                           FROM item_links JOIN items pen ON pen.id = item_id JOIN items ink ON ink.id = other_id
                           WHERE {where} ORDER BY ended IS NOT NULL, started DESC, item_links.id DESC""", values)
    return [{**dict(link), "see_pen": link["pens"] in access, "see_ink": link["inks"] in access,
             "can_change": access.get(link["pens"]) in ("edit", "owner"), "days": (date.fromisoformat(link["ended"] or today()) - date.fromisoformat(link["started"])).days} for link in found]


def history(db, user, item_id):
    """Every pairing this pen or ink has had. Current ones first, then the newest."""
    return _links(db, user, "item_id = ? OR other_id = ?", (item_id, item_id))


def now(db, user, collections):
    """Everything inked at the moment in these collections, newest first."""
    ids = json.dumps([c["id"] for c in collections])
    return _links(db, user, "ended IS NULL AND pen.collection_id IN (SELECT value FROM json_each(?))", (ids,))


def today():
    return date.today().isoformat()


def _day(text):
    text = str(text or "").strip() or today()
    try:
        day = date.fromisoformat(text).isoformat()
    except ValueError:
        raise CannotInk("Enter a date.") from None
    if day > today():
        raise CannotInk("That date is in the future.")
    return day


def fill(db, user, pen_id, ink_id, day=""):
    """Records an ink going into a pen. Returns the new link's ID."""
    pen, ink = permissions.item(db, user, pen_id, "edit"), permissions.item(db, user, ink_id, "edit")
    for item, kind in ((pen, "pens"), (ink, "inks")):
        if permissions.collection(db, user, item["collection_id"], "edit")["holds"] != kind:
            raise CannotInk(f"{item['title']} isn't in a collection of {KINDS[kind].lower()}.")
        if item["wanted"]:
            raise CannotInk(f"{item['title']} is still on the wishlist.")
    day = _day(day)
    last = db.execute("SELECT max(ended) FROM item_links WHERE item_id = ?", (pen_id,)).fetchone()[0]
    if last and day < last:
        raise CannotInk("This pen still had its last ink in it then. Choose the day it was cleaned, or later.")
    try:
        return db.execute("INSERT INTO item_links (uid, type, item_id, other_id, started) VALUES (?, 'inked', ?, ?, ?)",
                          (str(uuid.uuid4()), pen_id, ink_id, day)).lastrowid
    except sqlite3.IntegrityError:
        raise CannotInk(f"{pen['title']} is already inked. Mark it as cleaned first.") from None


def clean(db, link, day=""):
    day = _day(day)
    if day < link["started"]:
        raise CannotInk("That's before the pen was inked.")
    db.execute("UPDATE item_links SET ended = ? WHERE id = ? AND ended IS NULL", (day, link["id"]))


def reopen(db, link):
    """For a pen marked as cleaned by mistake. Only its latest ink can go back in."""
    newer = db.execute("SELECT 1 FROM item_links WHERE item_id = ? AND id != ? AND (ended IS NULL OR started >= ?)",
                       (link["item_id"], link["id"], link["ended"] or link["started"])).fetchone()
    if newer:
        raise CannotInk("This pen has been inked again since then.")
    db.execute("UPDATE item_links SET ended = NULL WHERE id = ?", (link["id"],))
